"""A run canceled before it started calls its task's terminal callback as a run that ends does."""
from __future__ import annotations

from types import SimpleNamespace


def test_canceling_a_queued_run_calls_its_terminal_callback_with_the_run(task_database, monkeypatch):
    import task_manager.scheduler.scheduler as scheduler_module
    from task_manager.scheduler import registry
    from task_manager.scheduler.db import TaskDefinition, TaskRun
    from task_manager.scheduler.operation_control import cancel_task_run
    from task_manager.scheduler.types import ResourceType, TaskStatus

    calls = []

    def callback(*, task_key, resource_type, resource_id, task_run_id, **_):
        calls.append((task_key, resource_type, resource_id, task_run_id))

    monkeypatch.setattr(registry, "get_task", lambda key: (SimpleNamespace(terminal_callback=callback), None))
    monkeypatch.setattr(scheduler_module, "cancel_pending_task_run_jobs", lambda run_ids: 0)
    monkeypatch.setattr(scheduler_module, "release_scheduled_work_pause", lambda owner_key: None)

    session = task_database()
    definition = TaskDefinition(key="queued_worker", title="Queued", allowed_resource_types=["collection"], default_max_retries=0)
    session.add(definition)
    session.flush()
    run = TaskRun(
        definition_id=definition.id, resource_type=ResourceType.COLLECTION, resource_id=7, status=TaskStatus.QUEUED,
        attempt_count=0, max_retries=0,
    )
    session.add(run)
    session.commit()
    run_id = run.id
    session.close()

    assert cancel_task_run(run_id, reason="Canceled by user")

    assert calls == [("queued_worker", "collection", 7, run_id)]
