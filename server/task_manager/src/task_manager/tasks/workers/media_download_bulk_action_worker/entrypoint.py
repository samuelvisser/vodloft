from __future__ import annotations

from backend.services.download_actions import (
    cancel_media_download_action,
    delete_media_download_action,
    delete_media_download_artifact_action,
    delete_unavailable_media_download_action,
)
from backend.services.download_ownership import FilesRefusedError
from task_manager.scheduler.registry import task
from task_manager.scheduler.results import TaskResult
from task_manager.scheduler.lanes import TaskLane


def _refused(action: str, media_download_id: int, exc: FilesRefusedError) -> TaskResult:
    """Trying again cannot help: VODLoft may not delete the files, and the download keeps them."""
    return TaskResult(
        summary=str(exc), outcome="failed", data={"action": action, "media_download_id": media_download_id},
    )


@task(
    key="media_download_bulk_action_worker",
    title="Bulk download action",
    description=(
        "Coordinates bulk cancel, artifact deletion, download deletion and unavailable-record deletion actions."
    ),
    allowed_resource_types=("media_download",),
    # Every action is safe to repeat, so a target that hit a locked database
    # tries again instead of silently dropping its download from the bulk action.
    default_max_retries=3,
    executor_alias=TaskLane.BULK,
    tracks_progress=True,
)
async def media_download_bulk_action_worker(
        *,
        resource_id: int | None = None,
        media_download_id: int | None = None,
        action: str,
        progress=None,
) -> TaskResult:
    """Execute one target of a bulk media-download action."""
    del resource_id  # Bulk targets coordinate work but do not own the MediaDownload row.
    if progress is not None:
        progress.raise_if_canceled()

    if media_download_id is None:
        raise ValueError(f"Bulk media download action '{action}' requires media_download_id")

    if action == "cancel":
        cancel_media_download_action(
            media_download_id,
            allow_inactive=True,
            missing_ok=True,
        )
        return TaskResult(
            summary=f"Canceled download {media_download_id}",
            data={"action": action, "media_download_id": media_download_id},
        )

    if action == "delete_artifact":
        try:
            deleted = delete_media_download_artifact_action(
                media_download_id,
                missing_ok=True,
            )
        except FilesRefusedError as exc:
            return _refused(action, media_download_id, exc)
        return TaskResult(
            summary=(
                f"Deleted artifact for download {media_download_id}"
                if deleted
                else f"Download {media_download_id} no longer exists"
            ),
            data={
                "action": action,
                "media_download_id": media_download_id,
                "files_deleted": 1 if deleted else 0,
            },
        )

    if action == "delete_unavailable":
        deleted = delete_unavailable_media_download_action(
            media_download_id,
            missing_ok=True,
        )
        return TaskResult(
            summary=(
                f"Deleted download record {media_download_id}"
                if deleted
                else f"Download {media_download_id} no longer exists"
            ),
            data={
                "action": action,
                "media_download_id": media_download_id,
                "downloads_deleted": 1 if deleted else 0,
            },
        )

    if action == "delete_out_of_scope":
        try:
            deleted = delete_media_download_action(
                media_download_id,
                missing_ok=True,
                reason="It was outside its Download Profile's filters.",
            )
        except FilesRefusedError as exc:
            return _refused(action, media_download_id, exc)
        return TaskResult(
            summary=(
                f"Deleted download {media_download_id}"
                if deleted
                else f"Download {media_download_id} no longer exists"
            ),
            data={
                "action": action,
                "media_download_id": media_download_id,
                "downloads_deleted": 1 if deleted else 0,
            },
        )

    raise ValueError(f"Unsupported bulk media download action: {action}")

