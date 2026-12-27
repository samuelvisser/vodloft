from __future__ import annotations

from task_manager.scheduler.registry import on_event, task
from task_manager.scheduler.results import TaskResult
from .service import run_update_outdated_files


@on_event(event_name="app.startup", resource_type="system")
@task(
    key="update_outdated_files",
    title="Update files with new info",
    description=(
        "Writes what a refresh found changed at a Site, such as a new title, picture or chapters, into the files "
        "that are already downloaded, as each file's Local Media Profile asks, without downloading them again."
    ),
    allowed_resource_types=("system",),
    default_max_retries=0,
    tracks_progress=False,
    findings=("updated", "failed"),
)
async def update_outdated_files(*, resource_id: int | None = None, progress=None) -> TaskResult:
    del resource_id, progress
    return run_update_outdated_files()
