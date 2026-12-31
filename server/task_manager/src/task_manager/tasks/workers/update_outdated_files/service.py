from __future__ import annotations

from backend.db.core import get_session
from backend.services.download_options import file_changes
from backend.services.metadata_rewrite import mark_files_up_to_date, plan_outdated_files
from task_manager.scheduler.results import TaskResult
from task_manager.tasks.helpers.metadata_files import write_planned_files
from task_manager.tasks.media_download_operations import media_downloads_with_an_operation


def run_update_outdated_files() -> TaskResult:
    """Plan from a read, then update each file outside any transaction. A video whose downloads an operation is
    working on stays marked, for the next run, which its next refresh or VODLoft's next start begins.

    Where VODLoft may not write into downloaded files, every video stays marked: choosing Modify files again starts this
    task (``download_ownership.file_changes_changed``)."""
    if not file_changes().rewrites:
        return TaskResult(summary="Update files with new info: VODLoft doesn't modify downloaded files, so they wait")
    session = get_session()
    try:
        plan, done = plan_outdated_files(session, busy=media_downloads_with_an_operation(session))
    finally:
        session.rollback()
        session.close()
    counts = write_planned_files(plan)
    failed = set(counts.failed_downloads)
    # A video one of whose files failed stays marked, and is tried again.
    mark_files_up_to_date([item_id for item_id, downloads in done.items() if failed.isdisjoint(downloads)])
    summary = counts.summary("Update files with new info")
    return TaskResult(summary=summary, data={"updated": counts.files_updated, "failed": len(failed)})
