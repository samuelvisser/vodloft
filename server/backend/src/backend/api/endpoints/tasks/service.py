from __future__ import annotations

from datetime import datetime, timezone
from hashlib import blake2b
from typing import Literal

from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session, joinedload

from backend.api.pagination import InvalidCursorError, KeysetField, decode_cursor, encode_cursor, keyset_after
from backend.api.models.tasks import TaskDefinitionRead, TaskLedgerEntryRead, TaskLedgerPageRead

from backend.db.core import get_session
from backend.services.media_download_collection import stored_sort_text
from task_manager.scheduler.db import TaskDefinition, TaskRun
from task_manager.scheduler.findings import finds_things, found_nothing
from task_manager.scheduler.types import ResourceType, TaskStatus

TaskLedgerOrder = Literal["workflow", "started_at", "finished_at", "created_at"]

_RUNNING_STATUSES = (TaskStatus.RUNNING,)
_WAITING_STATUSES = (TaskStatus.SCHEDULED, TaskStatus.QUEUED, TaskStatus.RETRY_SCHEDULED)
_NO_SORT_TIME = datetime(1970, 1, 1, tzinfo=timezone.utc)


def list_definitions() -> list[TaskDefinitionRead]:
    s = get_session()
    try:
        return [
            TaskDefinitionRead.model_validate(item)
            for item in s.scalars(select(TaskDefinition)).all()
        ]
    finally:
        s.close()


def _task_ledger_cursor_filter(
    order_column,
    *,
    value: str | None,
    run_id: int,
    descending: bool,
):
    """Rows after the cursor row, comparing timestamps as the text SQLite stores.

    ``value`` is the cursor row's own stored text. Comparing a bound datetime
    instead would put a row stored without microseconds after itself, so it
    would repeat at the top of the next page.
    """
    if value is None:
        return and_(
            order_column.is_(None),
            TaskRun.id < run_id if descending else TaskRun.id > run_id,
        )

    stored = stored_sort_text(order_column)
    value_comparison = stored < value if descending else stored > value
    id_comparison = TaskRun.id < run_id if descending else TaskRun.id > run_id
    return or_(
        value_comparison,
        and_(stored == value, id_comparison),
        order_column.is_(None),
    )


def _task_ledger_collection_revision(
    session: Session,
    *,
    filters: list,
    join_definition: bool,
    ordering,
) -> tuple[str, int]:
    """Fingerprint only the ordered task IDs matching these filters.

    Progress and other changes to a TaskRun do not invalidate a cursor unless
    they change its membership or its position in this particular collection.

    The database lists the ids as one text and counts them, so this reads one row.
    Read a row per task, a page waited for the interpreter lock once per task
    while task threads were busy: forty seconds with 57,000 tasks.
    """
    statement = select(
        func.aggregate_strings(cast(TaskRun.id, String), ",").aggregate_order_by(*ordering),
        func.count(),
    ).where(*filters)
    if join_definition:
        statement = statement.join(
            TaskDefinition,
            TaskDefinition.id == TaskRun.definition_id,
        )
    ordered_ids, total = session.execute(statement).one()
    return blake2b((ordered_ids or "").encode("ascii"), digest_size=16).hexdigest(), total


def _workflow_bucket():
    """Running tasks, then tasks waiting to run, then finished ones."""
    return case(
        (TaskRun.status.in_(_RUNNING_STATUSES), 0),
        (TaskRun.status.in_(_WAITING_STATUSES), 1),
        else_=2,
    )


def _workflow_active_at():
    """Running tasks by when they started, waiting tasks by when they were queued: oldest first."""
    return case(
        (TaskRun.status.in_(_RUNNING_STATUSES), func.coalesce(TaskRun.started_at, TaskRun.created_at)),
        (TaskRun.status.in_(_WAITING_STATUSES), TaskRun.created_at),
        else_=_NO_SORT_TIME,
    )


def _workflow_finished_at():
    """Finished tasks by when they ended: newest first."""
    return case(
        (
            TaskRun.status.not_in((*_RUNNING_STATUSES, *_WAITING_STATUSES)),
            func.coalesce(TaskRun.finished_at, TaskRun.started_at, TaskRun.created_at),
        ),
        else_=_NO_SORT_TIME,
    )


def _workflow_keyset(anchor) -> list[KeysetField]:
    """The workflow ordering as keyset fields, compared as SQLite stores the timestamps."""
    return [
        KeysetField(_workflow_bucket(), anchor[0]),
        KeysetField(stored_sort_text(_workflow_active_at()), anchor[1]),
        KeysetField(stored_sort_text(_workflow_finished_at()), anchor[2], descending=True),
        KeysetField(TaskRun.id, anchor[3], descending=True),
    ]


def query_ledger(
    s: Session,
    *,
    definition_key: str | None,
    resource_type: str | None = None,
    resource_ids: list[int] | None = None,
    include_unscoped: bool = False,
    statuses: list[str] | None = None,
    started_after: datetime | None = None,
    hide_empty: bool = False,
    order_by: TaskLedgerOrder = "started_at",
    order: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = 50,
) -> TaskLedgerPageRead:
    """Query cursor-paginated TaskRun history using a caller-owned database session."""
    filters = []
    if definition_key is not None:
        filters.append(TaskDefinition.key == definition_key)
    if resource_type is not None:
        filters.append(TaskRun.resource_type == ResourceType(resource_type))
    if resource_ids:
        scoped_ids = TaskRun.resource_id.in_(resource_ids)
        filters.append(
            or_(scoped_ids, TaskRun.resource_id.is_(None))
            if include_unscoped else scoped_ids
        )
    elif include_unscoped:
        filters.append(TaskRun.resource_id.is_(None))
    if statuses:
        filters.append(TaskRun.status.in_([TaskStatus(status) for status in statuses]))
    if started_after is not None:
        filters.append(TaskRun.started_at >= started_after)
    can_hide_empty = finds_things(definition_key)
    hide_empty = hide_empty and can_hide_empty
    if hide_empty:
        filters.append(~found_nothing(definition_key))
    # Filters on the task's key, or on which of its runs found nothing, read its definition.
    join_definition = definition_key is not None or hide_empty

    cursor_scope = {
        "definition_key": definition_key,
        "resource_type": resource_type,
        "resource_ids": sorted(resource_ids or []),
        "include_unscoped": include_unscoped,
        "statuses": sorted(statuses or []),
        "started_after": started_after.isoformat() if started_after is not None else None,
        "hide_empty": hide_empty,
    }

    workflow = order_by == "workflow"
    descending = order == "desc"
    if workflow:
        # Like the Downloads list: what runs now, then what waits, then history.
        order_column = None
        ordering = (
            _workflow_bucket().asc(),
            _workflow_active_at().asc(),
            _workflow_finished_at().desc(),
            TaskRun.id.desc(),
        )
    else:
        order_column = {
            "started_at": TaskRun.started_at,
            "finished_at": TaskRun.finished_at,
            "created_at": TaskRun.created_at,
        }[order_by]
        ordering = (
            order_column.desc().nulls_last() if descending else order_column.asc().nulls_last(),
            TaskRun.id.desc() if descending else TaskRun.id.asc(),
        )

    revision, total = _task_ledger_collection_revision(
        s,
        filters=filters,
        join_definition=join_definition,
        ordering=ordering,
    )

    if cursor:
        try:
            values = decode_cursor(cursor)
            if (
                values.get("kind") != "task-ledger"
                or values.get("order_by") != order_by
                or values.get("order") != order
                or values.get("scope") != cursor_scope
            ):
                raise InvalidCursorError("Cursor does not match this task ledger")
            cursor_id = values.get("id")
            if not isinstance(cursor_id, int) or isinstance(cursor_id, bool):
                raise InvalidCursorError("Invalid task ledger cursor id")
            if values.get("revision") == revision:
                # Resolve the cursor row's current sort key to avoid skips when its
                # timestamp moves without changing its relative rank.
                anchor_columns = (
                    (
                        _workflow_bucket(),
                        stored_sort_text(_workflow_active_at()),
                        stored_sort_text(_workflow_finished_at()),
                        TaskRun.id,
                    )
                    if workflow else (stored_sort_text(order_column),)
                )
                anchor_stmt = select(*anchor_columns).where(TaskRun.id == cursor_id, *filters)
                if join_definition:
                    anchor_stmt = anchor_stmt.join(
                        TaskDefinition,
                        TaskDefinition.id == TaskRun.definition_id,
                    )
                anchor = s.execute(anchor_stmt).first()
                if anchor is None:
                    raise InvalidCursorError("Invalid task ledger cursor id")
                filters.append(
                    keyset_after(_workflow_keyset(anchor))
                    if workflow
                    else _task_ledger_cursor_filter(
                        order_column,
                        value=anchor[0],
                        run_id=cursor_id,
                        descending=descending,
                    )
                )
            # Otherwise restart at the first page. The shared lazy collection
            # reconciles mismatched page revisions using the authoritative head.
        except (InvalidCursorError, ValueError) as exc:
            raise ValueError(str(exc)) from exc

    run_stmt = (
        select(TaskRun)
        .options(joinedload(TaskRun.definition))
        .where(*filters)
    )
    if join_definition:
        run_stmt = run_stmt.join(
            TaskDefinition,
            TaskDefinition.id == TaskRun.definition_id,
        )

    runs = list(s.scalars(
        run_stmt
        .order_by(*ordering)
        .limit(limit + 1)
    ).all())
    has_more = len(runs) > limit
    runs = runs[:limit]

    next_cursor = None
    if has_more and runs:
        last = runs[-1]
        next_cursor = encode_cursor({
            "kind": "task-ledger",
            "order_by": order_by,
            "order": order,
            "scope": cursor_scope,
            "revision": revision,
            "id": last.id,
        })

    items = [TaskLedgerEntryRead.model_validate(run) for run in runs]
    return TaskLedgerPageRead(
        items=items,
        total=total,
        limit=limit,
        next_cursor=next_cursor,
        revision=revision,
        can_hide_empty=can_hide_empty,
    )


def list_ledger(
    *,
    definition_key: str | None,
    resource_type: str | None = None,
    resource_ids: list[int] | None = None,
    include_unscoped: bool = False,
    statuses: list[str] | None = None,
    started_after: datetime | None = None,
    hide_empty: bool = False,
    order_by: TaskLedgerOrder = "started_at",
    order: Literal["asc", "desc"] = "desc",
    cursor: str | None = None,
    limit: int = 50,
) -> TaskLedgerPageRead:
    s = get_session()
    try:
        return query_ledger(
            s,
            definition_key=definition_key,
            resource_type=resource_type,
            resource_ids=resource_ids,
            include_unscoped=include_unscoped,
            statuses=statuses,
            started_after=started_after,
            hide_empty=hide_empty,
            order_by=order_by,
            order=order,
            cursor=cursor,
            limit=limit,
        )
    finally:
        s.close()

