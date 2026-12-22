from __future__ import annotations

import json
import logging
from collections.abc import Hashable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Lock

from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import exists, or_, select

from backend.db.core import get_session
from config import get_settings
from task_manager.scheduler.db import TaskDefinition, TaskOperation, TaskOperationDependency, TaskOperationRun, TaskRun
from task_manager.scheduler.db.TaskRun import (
    TASK_RUN_PROGRESS_META_KEY,
    TASK_RUN_WAIT_STATE_META_KEY,
)
from task_manager.scheduler.operation_control import cancel_operation, cancel_task_run, operation_cancel_requested
from task_manager.scheduler.registry import stall_patience
from task_manager.scheduler.types import OperationStatus, TaskStatus


logger = logging.getLogger(__name__)
WATCHDOG_JOB_ID = "vodloft-stalled-task-watchdog"
CRITICAL_WATCHDOG_JOB_ID = "vodloft-critical-work-watchdog"

# A queued operation may legitimately wait behind a constrained resource queue,
# while WAITING means a running worker is intentionally blocked on an external
# dependency such as Daily Wire request pacing. Neither state is runtime stall
# time, but their TaskRuns still belong to an active operation and must not be
# monitored independently as standalone work.
_WATCHED_OPERATION_STATUSES = {OperationStatus.RUNNING.value}
_OWNED_OPERATION_STATUSES = {
    OperationStatus.QUEUED.value,
    OperationStatus.RUNNING.value,
    OperationStatus.WAITING.value,
}
_ACTIVE_TASK_STATUSES = {TaskStatus.RUNNING}


@dataclass(frozen=True)
class WatchdogResult:
    operations_canceled: int = 0
    task_runs_canceled: int = 0


@dataclass(frozen=True)
class _ProgressObservation:
    progress: Hashable
    changed_at: datetime


_state_lock = Lock()
_operation_progress: dict[str, _ProgressObservation] = {}
# When the watchdog first saw that a stalled operation was asked to stop. One that still has not stopped a
# whole timeout later is stopped for good.
_cancel_seen: dict[str, datetime] = {}
_task_progress: dict[int, _ProgressObservation] = {}
_critical_progress: dict[int, _ProgressObservation] = {}


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _percent(value: int | None) -> int:
    return max(0, min(100, int(value or 0)))


def _activity(progress: int | None, message: str | None, meta: dict | None) -> Hashable:
    """What a run has reported so far. Any change counts as progress: a step that cannot say how far it is, such as
    listing a channel of unknown length, still tells what it found ("Found 150 new episodes") or counts it in its
    plan."""
    report = (meta or {}).get(TASK_RUN_PROGRESS_META_KEY)
    return _percent(progress), message, json.dumps(report, sort_keys=True, default=str) if report else None


def _stalled_ids(
        observations: dict,
        current: dict,
        *,
        now: datetime,
        timeout: timedelta,
        patience: dict | None = None,
) -> list:
    """The ids whose progress did not change for a whole ``timeout``, times their ``patience`` where it names them."""
    stalled: list = []
    current_ids = set(current)

    for resource_id, progress in current.items():
        previous = observations.get(resource_id)
        if previous is None or previous.progress != progress:
            observations[resource_id] = _ProgressObservation(
                progress=progress,
                changed_at=now,
            )
            continue
        if now - previous.changed_at >= timeout * (patience or {}).get(resource_id, 1):
            stalled.append(resource_id)

    for resource_id in set(observations) - current_ids:
        observations.pop(resource_id, None)

    return stalled


def reset_watchdog_state() -> None:
    """Forget progress observations, giving running work a fresh watchdog window."""
    with _state_lock:
        _operation_progress.clear()
        _cancel_seen.clear()
        _task_progress.clear()
        _critical_progress.clear()


def download_execution_stalled(snapshot: dict, *, now: float, timeout_seconds: float) -> bool:
    """Liveness, measured inactivity, and unmeasured work have separate limits."""
    heartbeat = snapshot.get("heartbeat_at")
    if not isinstance(heartbeat, (float, int)) or now - heartbeat >= timeout_seconds:
        return True
    for stage in snapshot.get("stages") or ():
        if stage.get("state") != "running":
            continue
        if stage.get("phase") == "finishing" and stage.get("fraction") is None:
            # A live FFmpeg process can legitimately keep the same percentage.
            # Its bounded local-work deadline still catches an indefinite hang.
            deadline = stage.get("deadline_at")
            if deadline is not None and now >= deadline:
                return True
        else:
            activity = stage.get("last_activity_at") or stage.get("started_at") or snapshot.get("started_at")
            if activity is not None and now - activity >= timeout_seconds:
                return True
    return False


def monitor_stalled_work(
        *,
        now: datetime | None = None,
        timeout_minutes: int | None = None,
) -> WatchdogResult:
    """Cancel stalled work using its own reporting semantics.

    APScheduler controls when jobs may start and how many may run concurrently,
    but it has no progress-aware runtime timeout. VODLoft samples RUNNING work
    once per minute. Structured download/batch activity is authoritative; other
    workers stall when nothing they report changes: neither their percentage nor
    their message or progress details, such as how many videos a listing found.
    A task with ``stall_patience`` gets that many timeouts. Work that is merely
    queued, scheduled, waiting on an external dependency, or waiting for a
    retry is intentionally excluded.

    Parent operations are not watched: their progress comes solely from their
    children, which are watched themselves.

    Runs attached to active TaskOperations are excluded from standalone watchdog
    accounting even when the operation itself is currently WAITING. This preserves
    shared-run semantics without turning an intentional external wait into a stall.
    """
    current_time = _as_utc(now or datetime.now(timezone.utc))
    configured_timeout = (
        int(timeout_minutes)
        if timeout_minutes is not None
        else int(get_settings().scheduler.stalled_task_timeout_minutes)
    )
    timeout = timedelta(minutes=configured_timeout)
    reason = f"Canceled after {configured_timeout} minutes without progress or a processing deadline expired"

    session = get_session()
    try:
        watched_operations = (
            select(TaskOperation.id).where(
                TaskOperation.status.in_(_WATCHED_OPERATION_STATUSES),
                # A parent has no progress of its own; the watchdog watches its children.
                ~exists().where(TaskOperationDependency.parent_operation_id == TaskOperation.id),
            )
        )
        # An operation progresses when its percentage moves or one of its running runs reports something new.
        run_activity: dict[str, list] = {}
        operation_patience: dict[str, int] = {}
        for operation_id, progress, message, meta, key in session.execute(
            select(TaskOperationRun.operation_id, TaskRun.progress, TaskRun.message, TaskRun.meta, TaskDefinition.key)
            .join(TaskRun, TaskRun.id == TaskOperationRun.task_run_id)
            .join(TaskDefinition, TaskDefinition.id == TaskRun.definition_id)
            .where(TaskOperationRun.operation_id.in_(watched_operations), TaskRun.status.in_(_ACTIVE_TASK_STATUSES))
        ):
            run_activity.setdefault(operation_id, []).append(_activity(progress, message, meta))
            operation_patience[operation_id] = max(operation_patience.get(operation_id, 1), stall_patience(key))
        current_operations = {
            operation_id: (_percent(progress), tuple(sorted(run_activity.get(operation_id, ()), key=repr)))
            for operation_id, progress in session.execute(
                select(TaskOperation.id, TaskOperation.progress).where(TaskOperation.id.in_(watched_operations))
            )
        }
        active_operation_run_ids = set(
            session.scalars(
                select(TaskOperationRun.task_run_id)
                .join(TaskOperation, TaskOperation.id == TaskOperationRun.operation_id)
                .where(TaskOperation.status.in_(_OWNED_OPERATION_STATUSES))
            )
        )
        wait_reason = (
            TaskRun.meta[TASK_RUN_WAIT_STATE_META_KEY]["reason"].as_string()
        )
        download_heartbeat = (
            TaskRun.meta[TASK_RUN_PROGRESS_META_KEY]["download"]["heartbeat_at"].as_float()
        )
        batch_heartbeat = (
            TaskRun.meta[TASK_RUN_PROGRESS_META_KEY]["batch"]["heartbeat_at"].as_float()
        )
        structured_progress = or_(
            download_heartbeat.is_not(None),
            batch_heartbeat.is_not(None),
        )
        task_patience: dict[int, int] = {}
        current_tasks: dict[int, Hashable] = {}
        for run_id, progress, message, meta, key in session.execute(
                select(TaskRun.id, TaskRun.progress, TaskRun.message, TaskRun.meta, TaskDefinition.key)
                .join(TaskDefinition, TaskDefinition.id == TaskRun.definition_id)
                .where(
                    TaskRun.status.in_(_ACTIVE_TASK_STATUSES),
                    TaskRun.id.not_in(active_operation_run_ids),
                    wait_reason.is_(None),
                    ~structured_progress,
                )
        ):
            current_tasks[int(run_id)] = _activity(progress, message, meta)
            task_patience[int(run_id)] = stall_patience(key)
        # Structured download/batch runs are selected by their persisted report
        # shape instead of loading every RUNNING TaskRun and discarding generic
        # workers in Python.
        structured_stalled = set()
        structured_runs = set()
        for run in session.scalars(
            select(TaskRun).where(
                TaskRun.status == TaskStatus.RUNNING,
                wait_reason.is_(None),
                structured_progress,
            )
        ):
            report = run.progress_metadata or {}
            download = report.get("download")
            batch = report.get("batch")
            if isinstance(download, dict):
                structured_runs.add(run.id)
                if download_execution_stalled(download, now=current_time.timestamp(), timeout_seconds=timeout.total_seconds()):
                    structured_stalled.add(run.id)
            elif isinstance(batch, dict):
                structured_runs.add(run.id)
                # Children have their own activity/deadline watchdogs. A batch
                # coordinator being alive must not synthesize child progress.
                heartbeat = batch.get("heartbeat_at") or 0
                if current_time.timestamp() - heartbeat >= timeout.total_seconds():
                    structured_stalled.add(run.id)
        structured_operation_ids = set()
        stalled_operation_ids = set()
        for operation_id, run_id in session.execute(
            select(TaskOperationRun.operation_id, TaskOperationRun.task_run_id)
            .join(TaskOperation, TaskOperation.id == TaskOperationRun.operation_id)
            .where(
                TaskOperationRun.task_run_id.in_(structured_runs),
                TaskOperation.status == OperationStatus.RUNNING.value,
                ~exists().where(TaskOperationDependency.parent_operation_id == TaskOperation.id),
            )
        ):
            structured_operation_ids.add(operation_id)
            if run_id in structured_stalled:
                stalled_operation_ids.add(operation_id)
        for operation_id in structured_operation_ids:
            current_operations.pop(operation_id, None)
        for run_id in structured_runs:
            current_tasks.pop(run_id, None)
        standalone_stalled = structured_stalled - active_operation_run_ids
    finally:
        session.close()

    with _state_lock:
        operation_ids = _stalled_ids(
            _operation_progress,
            current_operations,
            now=current_time,
            timeout=timeout,
            patience=operation_patience,
        )
        task_run_ids = _stalled_ids(
            _task_progress,
            current_tasks,
            now=current_time,
            timeout=timeout,
            patience=task_patience,
        )

    operation_ids = list(set(operation_ids) | stalled_operation_ids)
    task_run_ids = list(set(task_run_ids) | standalone_stalled)

    from task_manager.scheduler.operations import get_operation

    operations_canceled = 0
    stopping: set[str] = set()
    for operation_id in operation_ids:
        try:
            operation = get_operation(operation_id)
            if operation is not None and operation_cancel_requested(operation):
                # Asked to stop already, by the watchdog or by hand: asking again changes nothing.
                stopping.add(operation_id)
                with _state_lock:
                    seen = _cancel_seen.setdefault(operation_id, current_time)
                if current_time - seen >= timeout and _stop_for_good(operation_id, configured_timeout):
                    operations_canceled += 1
                continue
            if operation is not None and operation.kind == "media.download":
                from task_manager.tasks.media_download_operations import (
                    cancel_media_download_operation,
                )
                canceled = cancel_media_download_operation(
                    operation_id,
                    reason=reason,
                    acknowledge=False,
                )
            else:
                canceled = cancel_operation(
                    operation_id,
                    reason=reason,
                    acknowledge=False,
                    force=True,
                )
            if canceled is not None:
                operations_canceled += 1
                stopping.add(operation_id)
                with _state_lock:
                    _cancel_seen[operation_id] = current_time
        except ValueError:
            continue
    with _state_lock:
        for operation_id in set(_cancel_seen) - stopping:
            _cancel_seen.pop(operation_id, None)

    task_runs_canceled = 0
    for run_id in task_run_ids:
        if cancel_task_run(run_id, reason=reason):
            task_runs_canceled += 1

    if operations_canceled or task_runs_canceled:
        logger.warning(
            "Stalled-work watchdog canceled %s operation(s) and %s task run(s) "
            "after %s minute(s) without progress",
            operations_canceled,
            task_runs_canceled,
            configured_timeout,
        )

    return WatchdogResult(
        operations_canceled=operations_canceled,
        task_runs_canceled=task_runs_canceled,
    )


def watch_critical_work(*, now: datetime | None = None, timeout_minutes: int | None = None) -> list[str]:
    """Tell the user when work that pauses all other scheduled work, such as background migrations, stops making
    progress. Returns the titles of the runs that did.

    Such work is not canceled: a worker thread cannot be stopped, and other work resuming while it may still change
    things is worse than waiting. While it shows no progress, Home says so and that a restart ends it.
    """
    from backend.db.core import write_when_changed
    from backend.services.attention import open_state, resolve_others
    from backend.types.happenings import Happening
    from task_manager.scheduler.registry import all_definitions

    current_time = _as_utc(now or datetime.now(timezone.utc))
    minutes = int(timeout_minutes if timeout_minutes is not None else get_settings().scheduler.stalled_task_timeout_minutes)
    critical = [meta.key for meta in all_definitions() if meta.pauses_scheduled_work]
    session = get_session()
    try:
        running = {
            int(run_id): (_activity(progress, message, meta), title)
            for run_id, progress, message, meta, title in session.execute(
                select(TaskRun.id, TaskRun.progress, TaskRun.message, TaskRun.meta, TaskDefinition.title)
                .join(TaskDefinition, TaskDefinition.id == TaskRun.definition_id)
                .where(TaskRun.status == TaskStatus.RUNNING, TaskDefinition.key.in_(critical))
            )
        }
    finally:
        session.close()
    with _state_lock:
        stuck = _stalled_ids(
            _critical_progress, {run_id: progress for run_id, (progress, _title) in running.items()},
            now=current_time, timeout=timedelta(minutes=minutes),
        )

    def record(s) -> None:
        for run_id in stuck:
            title = running[run_id][1]
            open_state(
                s, Happening.TASK_STUCK, f"run:{run_id}", title=f"No progress for {minutes} minutes: {title}",
                body=(
                    "Downloads, scans and other scheduled work wait until it finishes. "
                    "If it stays like this, restart VODLoft."
                ),
                url="/tasks", now=current_time,
            )
        resolve_others(s, Happening.TASK_STUCK, {f"run:{run_id}" for run_id in stuck}, now=current_time)

    write_when_changed(record)
    if stuck:
        logger.warning(
            "%s made no progress for %s minute(s); scheduled work waits for it",
            ", ".join(running[run_id][1] for run_id in stuck), minutes,
        )
    return [running[run_id][1] for run_id in stuck]


def _stop_for_good(operation_id: str, timeout_minutes: int) -> bool:
    """Stop the runs of an operation that was asked to stop a whole timeout ago and still runs.

    Its worker never reached a point where it stops, such as one stuck on a disk that no longer answers, and may never
    return. Its runs end now, so its download slot is free again and the work waiting for it goes on.
    """
    with get_session() as session:
        run_ids = list(session.scalars(
            select(TaskRun.id)
            .join(TaskOperationRun, TaskOperationRun.task_run_id == TaskRun.id)
            .where(TaskOperationRun.operation_id == operation_id, TaskRun.status.in_(_ACTIVE_TASK_STATUSES))
        ))
    reason = f"Stopped: still running {timeout_minutes} minutes after it was asked to stop"
    stopped = [run_id for run_id in run_ids if cancel_task_run(run_id, reason=reason, worker_gone=True)]
    if stopped:
        logger.error(
            "Stalled-work watchdog stopped run(s) %s of operation %s, which did not stop when canceled; "
            "its worker may still be stuck until VODLoft restarts",
            stopped, operation_id,
        )
    with _state_lock:
        _cancel_seen.pop(operation_id, None)
    return bool(stopped)


def install_stalled_work_watchdog() -> None:
    """Install the lightweight scheduler housekeeping job once per process."""
    from task_manager.scheduler.scheduler import WATCHDOG_EXECUTOR_ALIAS, critical_scheduler, start_scheduler

    reset_watchdog_state()
    scheduler = start_scheduler()
    scheduler.add_job(
        monitor_stalled_work,
        trigger=IntervalTrigger(minutes=1),
        id=WATCHDOG_JOB_ID,
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=None,
        executor=WATCHDOG_EXECUTOR_ALIAS,
    )
    # The watchdog above pauses with all other scheduled work; this one keeps watching the work that paused it.
    critical_scheduler().add_job(
        watch_critical_work,
        trigger=IntervalTrigger(minutes=1),
        id=CRITICAL_WATCHDOG_JOB_ID,
        replace_existing=True,
        max_instances=1,
        executor=WATCHDOG_EXECUTOR_ALIAS,
    )
