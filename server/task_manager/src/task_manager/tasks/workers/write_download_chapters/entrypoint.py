from __future__ import annotations

from task_manager.scheduler.registry import on_event, task
from task_manager.scheduler.results import TaskResult
from .service import run_write_download_chapters


@on_event(event_name="app.startup", resource_type="system")
@task(
    key="write_download_chapters",
    title="Write new chapters into files",
    description=(
        "Gives downloaded files the chapters their video has at its Site now, when the Site added or changed them "
        "after the download, without downloading the files again."
    ),
    allowed_resource_types=("system",),
    default_max_retries=0,
    tracks_progress=False,
    findings=("written", "failed"),
)
async def write_download_chapters(*, resource_id: int | None = None, progress=None) -> TaskResult:
    del resource_id, progress
    return run_write_download_chapters()
