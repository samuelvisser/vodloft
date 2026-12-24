from __future__ import annotations

from contextlib import contextmanager
import os

from sqlalchemy.orm import Session

from backend.db import get_session
from backend.db.core import run_write_transaction
from backend.db.models import Episode
from backend.db.models.media_download import EpisodeMediaDownload, MediaDownloadBase
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.episode_types import EpisodePublishStatus
from backend.types.media_download_history_types import MediaDownloadHistoryAction
from backend.services.download_options import file_changes
from backend.services.download_ownership import FilesRefusedError
from backend.services.episode_download_delay import (
    episode_download_delay_passed,
    episode_download_delay_ready_at,
)
from backend.services.media_download_history import record_media_download_history
from backend.services.notifications.emitters import episode_deleted
from task_manager.scheduler.types import OperationSource
from task_manager.tasks.media_download_operations import (
    cancel_media_download_operation,
    create_media_download_operation,
    dispatch_queued_media_download_operations,
    get_active_media_download_operation,
    ArtifactRemoval,
    artifact_removal,
    delete_download_files,
    delete_media_download_artifact,
    is_media_download_publication_delay_wait,
    prepare_media_download_artifact,
)
from task_manager.tasks.workers.download_attempt import serialize_download_attempt
from task_manager.tasks.workers.file_watcher.service import resolve_media_download_file


class DownloadActionError(ValueError):
    def __init__(self, kind: str, detail: str):
        self.kind = kind
        super().__init__(detail)


@contextmanager
def db_session():
    session = get_session()
    try:
        yield session
    finally:
        session.close()


def retry_media_download(session: Session, media_download_id: int) -> MediaDownloadBase:
    download = session.get(MediaDownloadBase, media_download_id)
    if download is None:
        raise DownloadActionError("missing", "Media download not found")
    if get_active_media_download_operation(session, media_download_id) is not None:
        raise DownloadActionError("conflict", "This download already has an active operation")
    prepare_media_download_artifact(session, download)
    session.flush()
    return download


def retry_media_download_action(
        media_download_id: int,
        *,
        source: str = OperationSource.UI,
        reuse_matching_active: bool = False,
        redownload_when_delay_passed: bool = False,
        schedule_for_delay: bool = False,
) -> str:
    """Replace one download attempt and return the new media.download operation ID."""
    def record_retry(s: Session) -> tuple[str | None, str | None, bool]:
        """The operation to reuse, the active one to replace, and whether this downloads again."""
        download = s.get(MediaDownloadBase, media_download_id)
        if download is None:
            raise DownloadActionError("missing", "Media download not found")

        active = get_active_media_download_operation(s, media_download_id)
        if schedule_for_delay and is_media_download_publication_delay_wait(active):
            return str(active.id), None, False

        if isinstance(download, EpisodeMediaDownload):
            episode = s.get(Episode, download.media_item_id)
            download.redownload_when_delay_passed = bool(
                redownload_when_delay_passed
                and not schedule_for_delay
                and episode is not None
                and episode.publish_status == EpisodePublishStatus.PUBLISHED_FINAL
                and not episode_download_delay_passed(episode)
            )

        record_media_download_history(
            s,
            media_download_id,
            MediaDownloadHistoryAction.RETRY_REQUESTED,
            metadata={"source": source},
        )
        s.flush()
        active = get_active_media_download_operation(s, media_download_id)
        if active is not None and reuse_matching_active and active.source == source:
            return str(active.id), None, False
        is_redownload = (
            download.downloaded_at is not None
            or download.artifact_status in {"available", "missing", "corrupted"}
        )
        return None, None if active is None else str(active.id), is_redownload

    reused_operation_id, active_operation_id, is_redownload = run_write_transaction(record_retry)
    if reused_operation_id is not None:
        return reused_operation_id

    if active_operation_id is not None:
        cancel_media_download_operation(
            active_operation_id,
            reason="Replaced by retry",
            acknowledge=True,
        )

    def queue_retry(s: Session) -> str:
        download = s.get(MediaDownloadBase, media_download_id)
        if download is None:
            raise DownloadActionError("missing", "Media download not found")
        scheduled_ready_at = None
        operation_source = source
        if schedule_for_delay and isinstance(download, EpisodeMediaDownload):
            episode = s.get(Episode, download.media_item_id)
            if episode is not None:
                scheduled_ready_at = episode_download_delay_ready_at(episode)
            operation_source = OperationSource.SYSTEM.value

        operation = create_media_download_operation(
            s,
            download,
            source=operation_source,
            is_redownload=is_redownload,
            prepare_existing_artifact=True,
            not_before=scheduled_ready_at,
        )
        dispatch_queued_media_download_operations(s)
        return str(operation.id)

    return run_write_transaction(queue_retry)


def cancel_media_download_action(
        media_download_id: int,
        *,
        allow_inactive: bool = False,
        missing_ok: bool = False,
) -> MediaDownloadBase | None:
    """Cancel one download and durably suppress automatic replacement work."""
    operation_id: str | None = None
    with db_session() as s:
        download = s.get(MediaDownloadBase, media_download_id)
        if download is None:
            if missing_ok:
                return None
            raise DownloadActionError("missing", "Media download not found")
        operation = get_active_media_download_operation(s, media_download_id)
        if operation is None:
            if not allow_inactive:
                raise DownloadActionError("conflict", "This download is not currently in progress")
        else:
            operation_id = str(operation.id)

    if operation_id is not None:
        try:
            cancel_media_download_operation(operation_id, reason="Canceled by user", acknowledge=True)
        except ValueError as exc:
            if not allow_inactive:
                raise DownloadActionError("conflict", "This download is not currently in progress") from exc

    def suppress(s: Session) -> MediaDownloadBase | None:
        download = s.get(MediaDownloadBase, media_download_id)
        if download is None:
            if missing_ok:
                return None
            raise DownloadActionError("missing", "Media download not found")

        # Persist the user's intent even when an earlier bulk attempt already
        # canceled the active worker but crashed before recording suppression.
        download.automatic_retry_suppressed = (
            download.artifact_status != MediaDownloadArtifactStatus.AVAILABLE.value
        )
        if isinstance(download, EpisodeMediaDownload):
            download.redownload_when_final = False
            download.redownload_when_delay_passed = False
        s.flush()
        s.refresh(download)
        _ = download.assets
        s.expunge(download)
        return download

    payload = run_write_transaction(suppress)
    if payload is None:
        return None

    # Close the cancellation/requeue race without canceling a newer explicit retry.
    with db_session() as s:
        replacement = get_active_media_download_operation(s, media_download_id)
        replacement_id = (
            replacement.id
            if replacement is not None and replacement.source == OperationSource.SYSTEM.value
            else None
        )

    if replacement_id is not None:
        try:
            cancel_media_download_operation(replacement_id, reason="Canceled by user", acknowledge=True)
        except ValueError:
            pass

    return payload


_DELETABLE_MEDIA_DOWNLOAD_ARTIFACT_STATUSES = {
    MediaDownloadArtifactStatus.ABSENT.value,
    MediaDownloadArtifactStatus.MISSING.value,
}


def delete_unavailable_media_download(
        session: Session,
        media_download_id: int,
) -> None:
    """Delete a MediaDownload row only when no managed artifact is available."""
    download = session.get(MediaDownloadBase, media_download_id)
    if download is None:
        raise DownloadActionError("missing", "Media download not found")
    if get_active_media_download_operation(session, media_download_id) is not None:
        raise DownloadActionError("conflict", "This download already has an active operation")
    if download.artifact_status not in _DELETABLE_MEDIA_DOWNLOAD_ARTIFACT_STATUSES:
        raise DownloadActionError(
            "conflict",
            "Only downloads without an available artifact can be deleted",
        )

    # Refuse destructive changes when the filesystem cannot be checked. This is
    # especially important for container mounts: an unavailable mount must not
    # make an existing artifact look safely deletable.
    try:
        os.stat(download.file_path)
    except FileNotFoundError:
        recorded_path_exists = False
    except OSError as exc:
        raise DownloadActionError(
            "conflict",
            f"Could not verify that the download artifact is absent: {exc}",
        ) from exc
    else:
        recorded_path_exists = True

    if download.artifact_status == MediaDownloadArtifactStatus.MISSING.value:
        # Reconcile immediately before deleting so a restored file or a
        # same-directory rename wins over stale Missing state from the page.
        current_path = resolve_media_download_file(session, download)
        if (
            recorded_path_exists
            or current_path is not None
            or download.artifact_status not in _DELETABLE_MEDIA_DOWNLOAD_ARTIFACT_STATUSES
        ):
            raise DownloadActionError(
                "conflict",
                "The download has an available artifact and cannot be deleted",
            )
    elif recorded_path_exists:
        # ABSENT rows are intentionally outside the FileWatcher reconciliation
        # set. A physical file at the planned output path still makes the record
        # non-deletable even if the database says Not downloaded.
        raise DownloadActionError(
            "conflict",
            "The download has an available artifact and cannot be deleted",
        )

    if isinstance(download, EpisodeMediaDownload) and download.media is not None:
        # Deleting a record is explicit user intent. Without this marker the
        # next Download Profile run would recreate the record and download the
        # episode again, so a failing download could never be removed.
        download.media.set_download_dismissed(download.local_media_profile_id, True)
    session.delete(download)
    session.flush()


def delete_unavailable_media_download_action(
        media_download_id: int,
        *,
        missing_ok: bool = False,
) -> bool:
    """Delete one confirmed-unavailable MediaDownload row as a serialized user action."""
    def delete(s: Session) -> bool | DownloadActionError:
        if s.get(MediaDownloadBase, media_download_id) is None:
            if missing_ok:
                return False
            raise DownloadActionError("missing", "Media download not found")
        try:
            delete_unavailable_media_download(s, media_download_id)
        except DownloadActionError as refused:
            # A Missing-row recheck may have restored the artifact state or
            # discovered a same-directory rename. Persist that reconciliation
            # even though the destructive action itself is rejected.
            return refused
        return True

    with serialize_download_attempt(media_download_id):
        result = run_write_transaction(delete)
    if isinstance(result, DownloadActionError):
        raise result
    return result


def delete_media_download_action(
        media_download_id: int,
        *,
        missing_ok: bool = False,
        reason: str = "It was deleted by hand.",
) -> bool:
    """Remove one download and all of its owned files after stopping active work.

    The files go first, and the download only once they are all gone: a download whose files could not all be
    removed stays, so it can be deleted again, instead of leaving files on disk that nothing knows of.
    The reason goes into the Episode deleted notification.
    """
    cancel_media_download_action(
        media_download_id,
        allow_inactive=True,
        missing_ok=missing_ok,
    )

    def refuse_while_active(s: Session) -> None:
        if get_active_media_download_operation(s, media_download_id) is not None:
            raise DownloadActionError(
                "conflict",
                "This download still has an active operation; try again after it stops",
            )

    def find_files(s: Session) -> tuple[ArtifactRemoval | None, bool] | bool:
        download = s.get(MediaDownloadBase, media_download_id)
        if download is None:
            if missing_ok:
                return False
            raise DownloadActionError("missing", "Media download not found")
        refuse_while_active(s)

        # An ABSENT record has not claimed an output file yet. Do not remove
        # some other file that happens to occupy its planned destination.
        if download.artifact_status == MediaDownloadArtifactStatus.ABSENT.value:
            try:
                os.stat(download.file_path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise DownloadActionError(
                    "conflict",
                    f"Could not verify the download destination: {exc}",
                ) from exc
            else:
                raise DownloadActionError(
                    "conflict",
                    "A file exists at this not-downloaded item's destination",
                )

        # Resolve tracked renames to find the media, temporary output and sidecars. Reconciling a rename
        # writes, so this is a write transaction, but it does not change the download otherwise.
        had_file = download.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value
        return artifact_removal(s, download), had_file

    def forget(s: Session, had_file: bool) -> None:
        download = s.get(MediaDownloadBase, media_download_id)
        if download is None:
            return
        refuse_while_active(s)
        if had_file and isinstance(download.media, Episode):
            episode_deleted(s, download.media, path=download.file_path, reason=reason)
        # Unlike Delete unavailable, the episode is not dismissed: a Download
        # Profile that still covers it may download it again, which can be
        # the reason for deleting it. Its history and assets go with it.
        s.delete(download)

    with serialize_download_attempt(media_download_id):
        found = run_write_transaction(find_files)
        if found is False:
            return False
        removal, had_file = found
        # Where VODLoft may not delete files (Download only), it forgets the download and its files stay.
        if removal is not None and file_changes().deletes:
            # Outside the transaction, so the writer is not held while the files go.
            try:
                delete_download_files(media_download_id, removal)
            except FilesRefusedError:
                raise
            except OSError as exc:
                raise DownloadActionError(
                    "conflict",
                    f"Not all of the download's files could be removed, so it was kept: {exc}",
                ) from exc
        run_write_transaction(lambda s: forget(s, had_file))
    return True


def delete_media_download_artifact_action(
        media_download_id: int,
        *,
        missing_ok: bool = False,
) -> bool:
    """Cancel active work and remove one managed artifact without deleting its MediaDownload row."""
    cancel_media_download_action(
        media_download_id,
        allow_inactive=True,
        missing_ok=missing_ok,
    )

    with serialize_download_attempt(media_download_id):
        try:
            # A profile-wide delete is explicit user intent. Keep automatic
            # reconciliation from immediately replacing this artifact even if a
            # stale worker or profile sweep observes the row before its parent
            # Download Profile disable becomes visible.
            deleted = delete_media_download_artifact(media_download_id, suppress_automatic_retry=True)
        except FilesRefusedError:
            raise
        except OSError as exc:
            raise DownloadActionError(
                "conflict", f"Not all of the download's files could be removed, so it was kept: {exc}",
            ) from exc
    if not deleted and not missing_ok:
        raise DownloadActionError("missing", "Media download not found")
    return deleted
