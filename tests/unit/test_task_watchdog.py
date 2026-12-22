from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace


def _definition(session, key: str = "watchdog_worker"):
    from task_manager.scheduler.db import TaskDefinition

    definition = TaskDefinition(
        key=key,
        title="Watchdog worker",
        description=None,
        allowed_resource_types=["collection"],
        default_max_retries=0,
    )
    session.add(definition)
    session.flush()
    return definition


def _running_task(session, definition, *, progress: int = 30):
    from task_manager.scheduler.db import TaskRun
    from task_manager.scheduler.types import ResourceType, TaskStatus

    run = TaskRun(
        schedule_id=None,
        definition_id=definition.id,
        resource_type=ResourceType.COLLECTION,
        resource_id=7,
        status=TaskStatus.RUNNING,
        progress=progress,
        message="Working",
        meta=None,
        result=None,
        attempt_count=1,
        max_retries=0,
        last_error=None,
        next_retry_at=None,
        started_at=datetime.now(timezone.utc),
        finished_at=None,
        runtime_ms=None,
    )
    session.add(run)
    session.flush()
    return run


def _running_operation(session, *, progress: int = 30):
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.types import OperationSource, OperationStatus

    operation = TaskOperation(
        id="watchdog-operation",
        kind="collection.sync",
        source=OperationSource.UI.value,
        resource_type="collection",
        resource_id=7,
        title="Watchdog Show",
        status=OperationStatus.RUNNING.value,
        progress=progress,
        message="Working",
        result=None,
        context={},
        error=None,
        started_at=datetime.now(timezone.utc),
        finished_at=None,
    )
    session.add(operation)
    session.flush()
    return operation


def test_watchdog_uses_reserved_executor(monkeypatch):
    import task_manager.scheduler.scheduler as scheduler_module
    from task_manager.scheduler.watchdog import install_stalled_work_watchdog

    settings = SimpleNamespace(
        timezone="UTC",
        scheduler=SimpleNamespace(
            enabled=False,
            max_workers=3,
        ),
        download_settings=SimpleNamespace(max_concurrent_downloads=2),
    )
    monkeypatch.setattr(scheduler_module, "get_settings", lambda: settings)

    scheduler = scheduler_module._new_scheduler()
    assert scheduler._executors["default"]._pool._max_workers == 3
    watchdog_executor = scheduler._executors[scheduler_module.WATCHDOG_EXECUTOR_ALIAS]
    assert watchdog_executor._pool._max_workers == 1

    captured: dict = {}

    class FakeScheduler:
        def __init__(self, name):
            self.name = name

        def add_job(self, *args, **kwargs):
            captured[self.name] = kwargs

    monkeypatch.setattr(scheduler_module, "start_scheduler", lambda: FakeScheduler("normal"))
    monkeypatch.setattr(scheduler_module, "critical_scheduler", lambda: FakeScheduler("critical"))
    install_stalled_work_watchdog()

    for jobs in ("normal", "critical"):
        assert captured[jobs]["executor"] == scheduler_module.WATCHDOG_EXECUTOR_ALIAS
        assert captured[jobs]["max_instances"] == 1
    # The work that pauses all other scheduled work is watched on the scheduler that does not pause.
    critical = scheduler_module._new_critical_scheduler()
    assert critical._executors[scheduler_module.WATCHDOG_EXECUTOR_ALIAS]._pool._max_workers == 1


def test_watchdog_cancels_only_after_progress_stays_unchanged(task_database, monkeypatch):
    import task_manager.scheduler.scheduler as scheduler_module
    from task_manager.scheduler.db import TaskOperation, TaskRun
    from task_manager.scheduler.operation_control import RUN_CANCEL_REASON_META_KEY
    from task_manager.scheduler.types import OperationStatus, TaskStatus
    from task_manager.scheduler.watchdog import monitor_stalled_work, reset_watchdog_state

    monkeypatch.setattr(scheduler_module, "cancel_pending_operation_jobs", lambda **kwargs: 0)
    monkeypatch.setattr(scheduler_module, "cancel_pending_task_run_jobs", lambda run_ids: 0)
    reset_watchdog_state()

    session = task_database()
    definition = _definition(session)
    task = _running_task(session, definition)
    operation = _running_operation(session)
    task_id = task.id
    operation_id = operation.id
    session.commit()
    session.close()

    started = datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc)
    first = monitor_stalled_work(now=started, timeout_minutes=20)
    assert first.operations_canceled == 0
    assert first.task_runs_canceled == 0

    almost = monitor_stalled_work(now=started + timedelta(minutes=19), timeout_minutes=20)
    assert almost.operations_canceled == 0
    assert almost.task_runs_canceled == 0

    # A percentage change resets the timeout independently for both layers.
    session = task_database()
    session.get(TaskRun, task_id).progress = 31
    session.get(TaskOperation, operation_id).progress = 31
    session.commit()
    session.close()

    changed_at = started + timedelta(minutes=19)
    changed = monitor_stalled_work(now=changed_at, timeout_minutes=20)
    assert changed.operations_canceled == 0
    assert changed.task_runs_canceled == 0

    stalled = monitor_stalled_work(
        now=changed_at + timedelta(minutes=20),
        timeout_minutes=20,
    )
    assert stalled.operations_canceled == 1
    assert stalled.task_runs_canceled == 1

    session = task_database()
    try:
        stored_operation = session.get(TaskOperation, operation_id)
        stored_task = session.get(TaskRun, task_id)
        assert stored_operation.status == OperationStatus.CANCELED.value
        assert "20 minutes without progress" in stored_operation.message
        assert stored_task.status == TaskStatus.CANCELED
        assert stored_task.meta is not None
        assert "20 minutes without progress" in stored_task.meta[RUN_CANCEL_REASON_META_KEY]
    finally:
        session.close()


def test_watchdog_ignores_queue_time_and_starts_timeout_only_when_running(task_database, monkeypatch):
    import task_manager.scheduler.scheduler as scheduler_module
    from task_manager.scheduler.db import TaskOperation, TaskRun
    from task_manager.scheduler.types import OperationStatus, TaskStatus
    from task_manager.scheduler.watchdog import monitor_stalled_work, reset_watchdog_state

    monkeypatch.setattr(scheduler_module, "cancel_pending_operation_jobs", lambda **kwargs: 0)
    monkeypatch.setattr(scheduler_module, "cancel_pending_task_run_jobs", lambda run_ids: 0)
    reset_watchdog_state()

    session = task_database()
    definition = _definition(session, "watchdog_waiting_worker")
    queued_task = _running_task(session, definition, progress=10)
    queued_task.status = TaskStatus.QUEUED
    scheduled_task = _running_task(session, definition, progress=20)
    scheduled_task.resource_id = 8
    scheduled_task.status = TaskStatus.SCHEDULED
    operation = _running_operation(session, progress=15)
    operation.status = OperationStatus.QUEUED.value
    queued_task_id = queued_task.id
    scheduled_task_id = scheduled_task.id
    operation_id = operation.id
    session.commit()
    session.close()

    waiting_since = datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc)
    monitor_stalled_work(now=waiting_since, timeout_minutes=20)
    still_waiting = monitor_stalled_work(
        now=waiting_since + timedelta(minutes=40),
        timeout_minutes=20,
    )
    assert still_waiting.operations_canceled == 0
    assert still_waiting.task_runs_canceled == 0

    session = task_database()
    assert session.get(TaskRun, queued_task_id).status == TaskStatus.QUEUED
    assert session.get(TaskRun, scheduled_task_id).status == TaskStatus.SCHEDULED
    assert session.get(TaskOperation, operation_id).status == OperationStatus.QUEUED.value
    session.get(TaskRun, queued_task_id).status = TaskStatus.RUNNING
    session.get(TaskRun, scheduled_task_id).status = TaskStatus.RUNNING
    session.get(TaskOperation, operation_id).status = OperationStatus.RUNNING.value
    session.commit()
    session.close()

    started = waiting_since + timedelta(minutes=40)
    first_running_observation = monitor_stalled_work(now=started, timeout_minutes=20)
    assert first_running_observation.operations_canceled == 0
    assert first_running_observation.task_runs_canceled == 0

    almost = monitor_stalled_work(now=started + timedelta(minutes=19), timeout_minutes=20)
    assert almost.operations_canceled == 0
    assert almost.task_runs_canceled == 0

    stalled = monitor_stalled_work(now=started + timedelta(minutes=20), timeout_minutes=20)
    assert stalled.operations_canceled == 1
    assert stalled.task_runs_canceled == 2


def test_watchdog_does_not_treat_retry_backoff_as_stalled_execution(task_database, monkeypatch):
    import task_manager.scheduler.scheduler as scheduler_module
    from task_manager.scheduler.db import TaskRun
    from task_manager.scheduler.types import ResourceType, TaskStatus
    from task_manager.scheduler.watchdog import monitor_stalled_work, reset_watchdog_state

    monkeypatch.setattr(scheduler_module, "cancel_pending_task_run_jobs", lambda run_ids: 0)
    reset_watchdog_state()

    session = task_database()
    definition = _definition(session, "watchdog_retry_worker")
    run = TaskRun(
        schedule_id=None,
        definition_id=definition.id,
        resource_type=ResourceType.COLLECTION,
        resource_id=8,
        status=TaskStatus.RETRY_SCHEDULED,
        progress=40,
        message="Retry scheduled",
        meta=None,
        result=None,
        attempt_count=1,
        max_retries=3,
        last_error="temporary",
        next_retry_at=datetime(2026, 9, 4, 13, 0, tzinfo=timezone.utc),
        started_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
        finished_at=None,
        runtime_ms=None,
    )
    session.add(run)
    session.commit()
    run_id = run.id
    session.close()

    monitor_stalled_work(
        now=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
        timeout_minutes=20,
    )
    result = monitor_stalled_work(
        now=datetime(2026, 9, 4, 12, 40, tzinfo=timezone.utc),
        timeout_minutes=20,
    )
    assert result.task_runs_canceled == 0

    session = task_database()
    try:
        assert session.get(TaskRun, run_id).status == TaskStatus.RETRY_SCHEDULED
    finally:
        session.close()


def test_active_operation_owns_watchdog_for_its_task_run(task_database, monkeypatch):
    import task_manager.scheduler.scheduler as scheduler_module
    from task_manager.scheduler.db import TaskOperation, TaskRun
    from task_manager.scheduler.operations import (
        OperationTargetSpec,
        create_operation,
        link_run_to_operations,
        refresh_operations_for_run,
    )
    from task_manager.scheduler.types import OperationStatus, TaskStatus
    from task_manager.scheduler.watchdog import monitor_stalled_work, reset_watchdog_state

    monkeypatch.setattr(scheduler_module, "cancel_pending_operation_jobs", lambda **kwargs: 0)
    monkeypatch.setattr(scheduler_module, "cancel_pending_task_run_jobs", lambda run_ids: 0)
    reset_watchdog_state()

    session = task_database()
    definition = _definition(session, "watchdog_operation_owned_worker")
    operation = create_operation(
        session,
        kind="collection.sync",
        resource_type="collection",
        resource_id=7,
        title="Watchdog Show",
        targets=[
            OperationTargetSpec(
                task_key=definition.key,
                resource_type="collection",
                resource_id=7,
            )
        ],
    )
    run = _running_task(session, definition, progress=30)
    link_run_to_operations(
        session,
        run=run,
        task_key=definition.key,
        operation_ids=(operation.id,),
    )
    refresh_operations_for_run(session, run.id)
    operation_id = operation.id
    run_id = run.id
    session.commit()
    session.close()

    started = datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc)
    monitor_stalled_work(now=started, timeout_minutes=20)

    # The operation itself makes progress at 19 minutes. The linked TaskRun's
    # own percentage remains unchanged, but it must not be killed independently:
    # the active operation owns the timeout semantics for shared/coalesced work.
    session = task_database()
    session.get(TaskOperation, operation_id).progress = 31
    session.commit()
    session.close()

    changed_at = started + timedelta(minutes=19)
    monitor_stalled_work(now=changed_at, timeout_minutes=20)
    result = monitor_stalled_work(
        now=started + timedelta(minutes=21),
        timeout_minutes=20,
    )
    assert result.operations_canceled == 0
    assert result.task_runs_canceled == 0

    session = task_database()
    try:
        assert session.get(TaskOperation, operation_id).status == OperationStatus.RUNNING.value
        assert session.get(TaskRun, run_id).status == TaskStatus.RUNNING
    finally:
        session.close()


def test_work_that_pauses_all_other_work_is_reported_not_canceled_when_it_stops_making_progress(task_database, monkeypatch):
    import task_manager.scheduler.registry as registry_module
    from backend.db.models import AttentionState
    from backend.types.happenings import Happening
    from task_manager.scheduler.db import TaskRun
    from task_manager.scheduler.types import TaskStatus
    from task_manager.scheduler.watchdog import reset_watchdog_state, watch_critical_work

    monkeypatch.setattr(registry_module, "all_definitions", lambda: [
        SimpleNamespace(key="watchdog_worker", pauses_scheduled_work=True),
    ])
    reset_watchdog_state()
    session = task_database()
    run_id = _running_task(session, _definition(session)).id
    session.commit()
    session.close()

    started = datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc)
    assert watch_critical_work(now=started, timeout_minutes=20) == []
    assert watch_critical_work(now=started + timedelta(minutes=20), timeout_minutes=20) == ["Watchdog worker"]

    session = task_database()
    try:
        state = session.query(AttentionState).one()
        assert state.kind == Happening.TASK_STUCK.value and state.resolved_at is None
        assert state.title == "No progress for 20 minutes: Watchdog worker"
        assert session.get(TaskRun, run_id).status == TaskStatus.RUNNING
        session.get(TaskRun, run_id).progress = 40
        session.commit()
    finally:
        session.close()

    # Progress again closes it.
    assert watch_critical_work(now=started + timedelta(minutes=21), timeout_minutes=20) == []
    session = task_database()
    try:
        assert session.query(AttentionState).one().resolved_at is not None
    finally:
        session.close()


def test_work_that_does_not_stop_when_canceled_is_stopped_for_good_a_timeout_later(task_database, monkeypatch):
    import task_manager.scheduler.operation_control as operation_control
    import task_manager.scheduler.scheduler as scheduler_module
    from task_manager.scheduler.db import TaskOperation, TaskRun
    from task_manager.scheduler.operation_control import OPERATION_CANCEL_REQUESTED_CONTEXT_KEY
    from task_manager.scheduler.operations import (
        OperationTargetSpec,
        create_operation,
        link_run_to_operations,
        refresh_operations_for_run,
    )
    from task_manager.scheduler.types import OperationStatus, TaskStatus
    from task_manager.scheduler.watchdog import monitor_stalled_work, reset_watchdog_state

    monkeypatch.setattr(scheduler_module, "cancel_pending_operation_jobs", lambda **kwargs: 0)
    monkeypatch.setattr(scheduler_module, "cancel_pending_task_run_jobs", lambda run_ids: 0)
    released = []
    monkeypatch.setattr(scheduler_module, "release_scheduled_work_pause", lambda owner_key: released.append(owner_key))
    callbacks = []
    monkeypatch.setattr(operation_control, "_run_terminal_callbacks", lambda found: callbacks.append(found))
    reset_watchdog_state()

    session = task_database()
    definition = _definition(session, "watchdog_stuck_worker")
    operation = create_operation(
        session, kind="collection.sync", resource_type="collection", resource_id=7, title="Watchdog Show",
        targets=[OperationTargetSpec(task_key=definition.key, resource_type="collection", resource_id=7)],
    )
    run = _running_task(session, definition, progress=30)
    link_run_to_operations(session, run=run, task_key=definition.key, operation_ids=(operation.id,))
    refresh_operations_for_run(session, run.id)
    # Asked to stop, but its worker never reaches a point where it does.
    operation.status = OperationStatus.RUNNING.value
    operation.context = {**(operation.context or {}), OPERATION_CANCEL_REQUESTED_CONTEXT_KEY: True}
    operation_id, run_id = operation.id, run.id
    session.commit()
    session.close()

    started = datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc)
    monitor_stalled_work(now=started, timeout_minutes=20)
    # Stalled, and asked to stop already: it is not canceled again every minute.
    for minutes in (20, 21, 39):
        result = monitor_stalled_work(now=started + timedelta(minutes=minutes), timeout_minutes=20)
        assert result.operations_canceled == 0
    session = task_database()
    assert session.get(TaskRun, run_id).status == TaskStatus.RUNNING
    session.close()

    stopped = monitor_stalled_work(now=started + timedelta(minutes=40), timeout_minutes=20)

    assert stopped.operations_canceled == 1
    session = task_database()
    try:
        assert session.get(TaskRun, run_id).status == TaskStatus.CANCELED
        assert session.get(TaskOperation, operation_id).status == OperationStatus.CANCELED.value
    finally:
        session.close()
    # What the run held is freed now, not once its worker returns.
    assert released == [f"task-run:{run_id}"] and len(callbacks) == 1


def test_watchdog_counts_what_a_run_reports_as_progress_without_a_percentage(task_database, monkeypatch):
    """A first index lists a channel of unknown length: its percentage stays put while its plan counts the videos it
    found. That is progress; only when nothing it reports changes for a whole timeout is it stalled."""
    import task_manager.scheduler.scheduler as scheduler_module
    from task_manager.scheduler.db import TaskOperation, TaskOperationRun, TaskOperationTarget, TaskRun
    from task_manager.scheduler.db.TaskRun import TASK_RUN_PROGRESS_META_KEY
    from task_manager.scheduler.types import OperationStatus
    from task_manager.scheduler.watchdog import monitor_stalled_work, reset_watchdog_state

    monkeypatch.setattr(scheduler_module, "cancel_pending_operation_jobs", lambda **kwargs: 0)
    monkeypatch.setattr(scheduler_module, "cancel_pending_task_run_jobs", lambda run_ids: 0)
    reset_watchdog_state()

    session = task_database()
    definition = _definition(session, "watchdog_listing_worker")
    owned = _running_task(session, definition, progress=10)
    standalone = _running_task(session, definition, progress=10)
    standalone.resource_id = 8
    operation = _running_operation(session, progress=10)
    operation.kind = "collection.index"
    target = TaskOperationTarget(
        operation_id=operation.id, task_key=definition.key, resource_type="collection", resource_id=7, slot_key="slot",
    )
    session.add(target)
    session.flush()
    session.add(TaskOperationRun(operation_id=operation.id, task_run_id=owned.id, target_id=target.id))
    owned_id, standalone_id, operation_id = owned.id, standalone.id, operation.id
    session.commit()
    session.close()

    def report(found: int) -> None:
        session = task_database()
        session.get(TaskRun, owned_id).meta = {TASK_RUN_PROGRESS_META_KEY: {"plan": {"stages": [{"id": "videos", "done": found}]}}}
        session.get(TaskRun, standalone_id).message = f"Found {found} new episodes"
        session.commit()
        session.close()

    started = datetime(2026, 12, 22, 13, 53, tzinfo=timezone.utc)
    monitor_stalled_work(now=started, timeout_minutes=20)
    for minute, found in ((15, 40), (30, 90), (45, 150)):
        report(found)
        result = monitor_stalled_work(now=started + timedelta(minutes=minute), timeout_minutes=20)
        assert result.operations_canceled == 0
        assert result.task_runs_canceled == 0

    stalled = monitor_stalled_work(now=started + timedelta(minutes=65), timeout_minutes=20)
    assert stalled.operations_canceled == 1
    assert stalled.task_runs_canceled == 1
    session = task_database()
    try:
        assert session.get(TaskOperation, operation_id).status == OperationStatus.CANCELED.value
    finally:
        session.close()


def test_watchdog_gives_a_patient_task_more_than_one_timeout(task_database, monkeypatch):
    """Listing a whole channel waits on its Site, so its tasks get several timeouts before they count as stalled."""
    import task_manager.scheduler.scheduler as scheduler_module
    import task_manager.scheduler.watchdog as watchdog
    from task_manager.scheduler.watchdog import monitor_stalled_work, reset_watchdog_state

    monkeypatch.setattr(scheduler_module, "cancel_pending_operation_jobs", lambda **kwargs: 0)
    monkeypatch.setattr(scheduler_module, "cancel_pending_task_run_jobs", lambda run_ids: 0)
    monkeypatch.setattr(watchdog, "stall_patience", lambda key: 3 if key == "watchdog_patient_worker" else 1)
    reset_watchdog_state()

    session = task_database()
    patient = _running_task(session, _definition(session, "watchdog_patient_worker"))
    other = _running_task(session, _definition(session, "watchdog_other_worker"))
    other.resource_id = 8
    session.commit()
    session.close()

    started = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    monitor_stalled_work(now=started, timeout_minutes=20)
    assert monitor_stalled_work(now=started + timedelta(minutes=20), timeout_minutes=20).task_runs_canceled == 1
    assert monitor_stalled_work(now=started + timedelta(minutes=59), timeout_minutes=20).task_runs_canceled == 0
    assert monitor_stalled_work(now=started + timedelta(minutes=60), timeout_minutes=20).task_runs_canceled == 1


def test_listing_tasks_are_patient():
    from task_manager.scheduler.registry import stall_patience
    from task_manager.tasks import load_all_tasks

    load_all_tasks()
    for key in ("fetch_new_episodes", "rescan_quick_checked_collections", "quick_check_new_videos"):
        assert stall_patience(key) == 3
