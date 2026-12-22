from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from backend.db.core import run_write_transaction
from backend.services.download_ownership import FilesRefusedError
from backend.utils.episode_download_scope import EpisodeDownloadScope
from downloader import DownloadCanceled
from task_manager.tasks.helpers.download_profiles import (
    disable_download_profiles_for_episode_scope,
)
from task_manager.tasks.helpers.downloads.collection_episode_downloads import (
    cancel_active_download_attempts,
)
from task_manager.tasks.helpers.progress import update_progress
from task_manager.tasks.media_download_operations import delete_media_download_artifact

logger = logging.getLogger(__name__)


def run_delete_collection_downloads_worker(
        s: Session,
        *,
        collection_id: int,
        local_media_profile_id: int | None = None,
        download_profiles_disabled: int = 0,
        selected_media_download_ids: list[int] | None = None,
        progress=None,
) -> dict[str, Any]:
    """Delete existing collection artifacts; a full delete first disables the affected profiles."""
    scope = EpisodeDownloadScope.resolve(
        s,
        collection_id=collection_id,
        local_media_profile_id=local_media_profile_id,
    )
    if selected_media_download_ids is not None:
        scope = scope.select(media_download_ids=selected_media_download_ids)
    base_result = scope.result_data()
    downloads = list(scope.downloads)

    # For a full delete the API disables profiles before this worker can be
    # dispatched. Keep this idempotent guard for recovered/manual task execution
    # and commit it before cancellation helpers roll back their read transaction.
    # A partial delete (selected downloads) leaves the profiles on.
    disabled_during_worker = (
        run_write_transaction(lambda w: disable_download_profiles_for_episode_scope(w, scope))
        if selected_media_download_ids is None else 0
    )
    disabled_profile_count = max(download_profiles_disabled, disabled_during_worker)

    if not downloads:
        update_progress(progress, 100, "No downloaded episodes match this request")
        return {
            **base_result,
            "episode_files": 0,
            "files_kept": 0,
            "files_refused": 0,
            "files_refused_adopted": 0,
            "download_profiles_disabled": disabled_profile_count,
        }

    total = len(downloads)
    update_progress(progress, None, f"Preparing to delete {total} episode download(s)")

    # Any automatic work that won the profile lock before the disable is now
    # fully committed and no later profile reconciliation can create more work.
    # Cancel those existing attempts for the whole scope before removing files.
    cancel_active_download_attempts(
        s,
        downloads,
        reason="Deleted by collection download cleanup",
    )

    kept = refused = refused_adopted = 0
    for index, download in enumerate(downloads, start=1):
        if progress is not None and callable(progress) and progress():
            raise DownloadCanceled("Collection download deletion was canceled")

        # Also protect against a retry started after the operation began, by the
        # user or, for a partial delete, by a Download Profile that is still on.
        cancel_active_download_attempts(
            s,
            [download],
            reason="Deleted by collection download cleanup",
        )
        # Make each destructive step durable independently. A user may cancel a
        # long-running collection cleanup without rolling already removed files back
        # into database state that claims they still exist.
        download_id = download.id
        s.rollback()
        try:
            delete_media_download_artifact(download_id)
        except OSError as exc:
            # It stays in VODLoft, so it can be deleted again; the others go.
            logger.warning("Could not delete the files of download %s: %s", download_id, exc)
            kept += 1
            if isinstance(exc, FilesRefusedError):
                refused += 1
                refused_adopted += bool(exc.adopted)

        percentage = min(99, max(1, int(index * 100 / total)))
        update_progress(
            progress,
            percentage,
            f"Deleted {index - kept}/{total} episode file(s)",
        )

    update_progress(progress, 100, f"Deleted {total - kept} episode file(s)")
    return {
        **base_result,
        "episode_files": total - kept,
        "files_kept": kept,
        "files_refused": refused,
        "files_refused_adopted": refused_adopted,
        "download_profiles_disabled": disabled_profile_count,
    }
