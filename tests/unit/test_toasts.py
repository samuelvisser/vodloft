"""Toasts: how an action someone started ended is an event of theirs, shown once."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def _operation(session, *, source: str = "UI", kind: str = "collection.sync", requester: int | None = 7, context=None):
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.types import OperationStatus

    operation = TaskOperation(
        id=f"op-{source}-{kind}", kind=kind, source=source, resource_type="collection", resource_id=3,
        title="Test Show", status=OperationStatus.RUNNING.value, progress=10, message="Working", result=None,
        context=context or {}, error=None, started_at=datetime.now(timezone.utc), finished_at=None,
        requested_by_user_id=requester,
    )
    session.add(operation)
    session.flush()
    return operation


def _events(session):
    from sqlalchemy import select

    from backend.db.models import NotificationEvent

    return list(session.scalars(select(NotificationEvent).order_by(NotificationEvent.id)))


def test_an_action_started_from_vodloft_tells_whoever_started_it_how_it_ended(task_database):
    from task_manager.scheduler.operations import complete_operation

    session = task_database()
    _operation(session)
    complete_operation(session, "op-UI-collection.sync", summary="Synced")
    [event] = _events(session)
    assert (event.event, event.severity, event.user_id) == ("operation_finished", "news", 7)
    assert event.title == "Sync finished for Test Show: 0 new episodes found"
    assert event.data == {"operationId": "op-UI-collection.sync", "kind": "collection.sync", "outcome": "succeeded"}
    assert event.toast_seen_at is None


def test_work_vodloft_or_the_api_started_tells_nobody(task_database):
    from task_manager.scheduler.operations import complete_operation

    session = task_database()
    _operation(session, source="SYSTEM")
    complete_operation(session, "op-SYSTEM-collection.sync", summary="Synced")
    assert _events(session) == []


def test_a_canceled_action_tells_only_when_someone_else_canceled_it(task_database):
    from task_manager.scheduler.operation_control import cancel_operation

    session = task_database()
    _operation(session)
    _operation(session, kind="collection.index")
    session.commit()
    cancel_operation("op-UI-collection.sync")
    cancel_operation("op-UI-collection.index", reason="Canceled after 20 minutes without progress", acknowledge=False)
    session.expire_all()
    [event] = _events(session)
    assert event.event == "operation_finished"
    assert event.data["outcome"] == "canceled"
    assert event.data["operationId"] == "op-UI-collection.index"


def test_a_failed_action_is_a_problem_of_whoever_started_it(task_database):
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.operations import tell_finished
    from task_manager.scheduler.types import OperationStatus

    session = task_database()
    operation = _operation(session)
    operation.status, operation.error = OperationStatus.FAILED.value, "The site refused"
    tell_finished(session, session.get(TaskOperation, operation.id), OperationStatus.RUNNING.value)
    [event] = _events(session)
    assert (event.event, event.severity, event.user_id) == ("operation_failed", "problem", 7)
    assert "The site refused" in event.body or "The site refused" in event.title


def test_quick_downloads_tell_their_owner_themselves(task_database):
    from backend.services.operation_toasts import WORDS

    assert WORDS["quick.download"].tell_success is False


def test_a_person_sees_only_their_own_unseen_recent_toasts(task_database):
    from backend.db.models import NotificationEvent
    from backend.security.access import Access
    from backend.services.notifications import emit
    from backend.services.toasts import mark_toasts_seen, unseen_toasts
    from backend.types.happenings import Happening

    session = task_database()
    long_ago = datetime.now(timezone.utc) - timedelta(days=8)
    mine = emit(session, Happening.OPERATION_FINISHED, title="Mine", user_id=None)
    emit(session, Happening.OPERATION_FINISHED, title="Old", user_id=None, occurred_at=long_ago)
    emit(session, Happening.EPISODE_DOWNLOADED, title="Not a toast", user_id=None)
    everyone = Access.full()
    assert [toast.title for toast in unseen_toasts(session, everyone)] == ["Mine"]
    mark_toasts_seen(session, everyone, [mine.id])
    session.expire_all()
    assert session.get(NotificationEvent, mine.id).toast_seen_at is not None
    assert unseen_toasts(session, everyone) == []


def test_a_file_rename_says_which_files_kept_their_old_name(task_database):
    from task_manager.scheduler.operations import complete_operation

    session = task_database()
    _operation(session, kind="collection.rename_files", context={"collection_title": "Cursed Controls"})
    complete_operation(session, "op-UI-collection.rename_files", summary="Renamed 0 file(s)", data={
        "files_considered": 2, "files_renamed": 0, "files_unchanged": 0, "files_skipped_existing": 2,
    })
    [event] = _events(session)
    assert event.title == (
        "File Rename finished for Cursed Controls: 0 files renamed; 2 files kept their old name, as another file has the "
        "new one"
    )


def test_a_file_rename_that_found_every_name_right_says_so(task_database):
    from backend.services.operation_toasts import outcome_words

    session = task_database()
    operation = _operation(session, kind="collection.rename_files", context={"collection_title": "Cursed Controls"})
    operation.status = "SUCCEEDED"
    operation.result = {"summary": "Files already have the expected names", "data": {"files_considered": 3, "files_unchanged": 3}}
    assert outcome_words(operation) == "The files of Cursed Controls already had the right names"
