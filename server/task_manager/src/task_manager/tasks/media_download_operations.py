from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Optional

from sqlalchemy import case, event, exists, func, select
from sqlalchemy.orm import Session, selectinload

from backend.db.core import get_session, run_write_transaction, take_write_turn
from backend.db.core import write_when_changed
from backend.db.models import Episode, Movie, MovieExtra, Site
from backend.db.models.media_download import EpisodeMediaDownload, MediaDownloadBase
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.episode_types import EpisodePublishStatus
from backend.types.media_download_history_types import MediaDownloadHistoryAction
from backend.types.media_types import MediaType
from backend.services.download_options import changes_downloaded_files
from backend.services.download_ownership import left_to_delete, refused_change
from backend.services.episode_download_delay import episode_download_delay_ready_at
from backend.services.health import DiskSpace, disk_almost_full, disk_space
from backend.services.media_access import media_site_key
from backend.services.site_settings import site_setting
from backend.services.throttle_guard import last_throttled, site_paused
from config.settings.site_settings import SiteSetting
from backend.services.media_download_history import (
    record_media_download_history,
    record_media_download_operation_history_once,
)
from downloader.storage.artifacts import remove_download_artifacts
from config import get_settings
from task_manager.scheduler.db import (
    TaskDefinition,
    TaskOperation,
    TaskOperationDependency,
    TaskOperationRun,
    TaskOperationTarget,
    TaskRun,
)
from task_manager.scheduler.operation_control import (
    cancel_operation as cancel_task_operation,
    operation_cancel_requested,
    restart_operation as restart_task_operation,
)
from task_manager.scheduler.operations import (
    OperationDependencySpec,
    OperationTargetSpec,
    add_operation_dependencies,
    OPERATION_ADMISSION_WAIT_CONTEXT_KEY,
    clear_operation_admission_wait,
    create_operation,
    link_run_to_operations,
    operation_admission_wait_state,
    operation_target_needs_dispatch,
    refresh_operation,
    refresh_operations,
    set_operation_admission_wait,
)
from task_manager.after_commit import call_after_commit
from task_manager.scheduler.transactional import queue_task_after_commit
from task_manager.scheduler.types import (
    OperationDependencyCancelPolicy,
    OperationSource,
    OperationStatus,
    ResourceType,
    TaskStatus,
)
from task_manager.tasks.workers.file_watcher.service import resolve_media_download_file


logger = logging.getLogger(__name__)
MEDIA_DOWNLOAD_OPERATION_KIND = "media.download"
MEDIA_DOWNLOAD_PUBLICATION_DELAY_REASON = "publication_delay"
MEDIA_DOWNLOAD_PUBLICATION_DELAY_MESSAGE = "Waiting for the post-publication download delay"
MEDIA_DOWNLOAD_COUNTDOWN_WAIT_REASON = "publication_countdown"
MEDIA_DOWNLOAD_COUNTDOWN_WAIT_MESSAGE = "Waiting for the episode countdown to finish"
MEDIA_DOWNLOAD_SITE_THROTTLED_REASON = "site_throttled"
MEDIA_DOWNLOAD_DAILY_LIMIT_REASON = "site_daily_limit"
MEDIA_DOWNLOAD_DISK_SPACE_REASON = "disk_space"
_DISK_SPACE_CHECK_JOB_ID = "media-download-disk-space"
_DISK_SPACE_CHECK_EVERY = timedelta(minutes=1)
_DAILY_LIMIT_WINDOW = timedelta(hours=24)
_PUBLICATION_DELAY_BYPASSED_CONTEXT_KEY = "publication_delay_bypassed"
_DOWNLOAD_TASK_KEYS = ("download_episode", "download_movie")
# Quick downloads share the transfer slots without being media downloads.
_TRANSFER_TASK_KEYS = (*_DOWNLOAD_TASK_KEYS, "quick_download")
_DELAY_DISPATCH_JOB_PREFIX = "media-download-delay"
# How many queued downloads the dispatcher reads at a time.
_QUEUE_BATCH = 200
# Says that dispatch_queued_media_download_operations reads the disk itself.
_READ_THE_DISK = object()
_ACTIVE_OPERATION_STATUSES = (
    OperationStatus.QUEUED.value,
    OperationStatus.RUNNING.value,
    OperationStatus.WAITING.value,
)
_ACTIVE_RUN_STATUSES = (
    TaskStatus.SCHEDULED,
    TaskStatus.QUEUED,
    TaskStatus.RUNNING,
    TaskStatus.RETRY_SCHEDULED,
)

# The queue budget and its durable TaskRun reservations must be one serialized
# transaction. Without this guard, two dispatcher sessions can both observe five
# free slots and each reserve five before either transaction commits.
_DOWNLOAD_DISPATCH_LOCK = threading.Lock()
_DOWNLOAD_DISPATCH_TRANSACTION_KEY = "vodloft.media_download_dispatch_transaction"


def is_media_download_publication_delay_wait(
        operation: TaskOperation | None,
) -> bool:
    """Whether an active media download is waiting only for publication delay."""
    if operation is None or operation.status != OperationStatus.WAITING.value:
        return False
    wait_state = operation_admission_wait_state(operation)
    return (
        wait_state is not None
        and wait_state.get("reason") == MEDIA_DOWNLOAD_PUBLICATION_DELAY_REASON
    )


def _hold_download_dispatch_lock_until_transaction_end(session: Session) -> None:
    """Serialize queue budget calculation through the reservation commit."""
    current_transaction = session.get_transaction()
    held_transaction = session.info.get(_DOWNLOAD_DISPATCH_TRANSACTION_KEY)
    if held_transaction is current_transaction and held_transaction is not None:
        return
    if held_transaction is not None:
        raise RuntimeError("Download dispatch lock is already held by another transaction")

    if current_transaction is None:
        session.begin()
        current_transaction = session.get_transaction()
    assert current_transaction is not None

    # This lock is held until the transaction ends, so take the turn to write first, as every other
    # transaction holding it did.
    take_write_turn(session)
    _DOWNLOAD_DISPATCH_LOCK.acquire()
    session.info[_DOWNLOAD_DISPATCH_TRANSACTION_KEY] = current_transaction


@event.listens_for(Session, "after_transaction_end")
def _release_download_dispatch_lock(session: Session, transaction) -> None:
    if session.info.get(_DOWNLOAD_DISPATCH_TRANSACTION_KEY) is not transaction:
        return
    session.info.pop(_DOWNLOAD_DISPATCH_TRANSACTION_KEY, None)
    _DOWNLOAD_DISPATCH_LOCK.release()


@dataclass(frozen=True)
class ArtifactRemoval:
    """The files of a download to remove, outside any transaction."""
    file_path: str
    sidecar_paths: tuple[str, ...] = ()
    # Only an attempt's temporary files: the download does not own the media file at its path.
    keep_media_file: bool = False

    @property
    def paths(self) -> tuple[Path, ...]:
        return Path(self.file_path), *(Path(path) for path in self.sidecar_paths)

    def remove(self, *, raise_on_error: bool = False) -> None:
        remove_download_artifacts(
            self.file_path,
            sidecar_paths=self.sidecar_paths,
            keep_media_file=self.keep_media_file,
            raise_on_error=raise_on_error,
        )


def prepare_media_download_artifact(session: Session, download: MediaDownloadBase) -> None:
    """Prepare domain state for an attempt without encoding any execution state.

    The download's files go once the transaction commits, not while it holds the writer. Where VODLoft does not change
    downloaded files, a download whose files are still there is refused, with the steps that delete them: the user
    deletes them and downloads it again. What an earlier attempt left then stays where it is."""
    previous_status = download.artifact_status
    removal = artifact_removal(session, download)
    if removal is not None and not changes_downloaded_files():
        if not removal.keep_media_file and (refusal := left_to_delete(
            [(download.id, path) for path in removal.paths], then="Then download it again.", tell_home=False,
        )) is not None:
            raise refusal
        removal = None
    _forget_media_download_artifact(session, download, removal, previous_status=previous_status)
    if removal is not None:
        call_after_commit(session, removal.remove)


def delete_media_download_artifact(media_download_id: int, *, suppress_automatic_retry: bool = False) -> bool:
    """Delete a download's files and record that it has none any more. Returns False when the download is gone.

    The files go first, outside any transaction: when one cannot be deleted this raises the ``OSError``, and the
    download keeps its file in VODLoft too. Its active work must have been stopped."""
    def find(session: Session) -> tuple[ArtifactRemoval | None, str] | None:
        download = session.get(MediaDownloadBase, media_download_id)
        if download is None:
            return None
        previous_status = download.artifact_status
        return artifact_removal(session, download), previous_status

    found = run_write_transaction(find)
    if found is None:
        return False
    removal, previous_status = found
    if removal is not None:
        delete_download_files(media_download_id, removal)

    def forget(session: Session) -> bool:
        download = session.get(MediaDownloadBase, media_download_id)
        if download is None:
            return False
        _forget_media_download_artifact(session, download, removal, previous_status=previous_status)
        download.automatic_retry_suppressed = suppress_automatic_retry
        return True

    return run_write_transaction(forget)


def delete_download_files(media_download_id: int, removal: ArtifactRemoval) -> None:
    """Remove the files of a download that is still recorded. When one cannot be removed, the
    ``OSError`` goes to the caller, which keeps the download; a ``FilesRefusedError`` when VODLoft may not remove it. Runs outside any transaction.

    Where VODLoft does not change downloaded files, it never tries: while the files are still there, it refuses with
    the steps that delete them, and Home lists them. Once the user deleted them, the download goes as any other."""
    if not changes_downloaded_files():
        if not removal.keep_media_file and (refusal := left_to_delete(
            [(media_download_id, path) for path in removal.paths],
        )) is not None:
            raise refusal
        return
    try:
        removal.remove(raise_on_error=True)
    except OSError as exc:
        refusal = refused_change({media_download_id: removal.paths}, exc, action="delete")
        if refusal is not None:
            raise refusal from exc
        raise


def _forget_media_download_artifact(
    session: Session, download: MediaDownloadBase, removal: ArtifactRemoval | None, *, previous_status: str,
) -> None:
    """Record that the download has no file any more."""
    if removal is not None and not removal.keep_media_file:
        record_media_download_history(
            session,
            download.id,
            MediaDownloadHistoryAction.ARTIFACT_REMOVED,
            metadata={"file_path": removal.file_path, "previous_artifact_status": previous_status},
        )

    download.artifact_status = MediaDownloadArtifactStatus.ABSENT.value
    download.artifact_error = None
    download.artifact_stat_dev = None
    download.artifact_stat_ino = None
    download.artifact_size_bytes = None
    download.artifact_fingerprint = None
    download.automatic_retry_suppressed = False
    download.downloaded_bytes = None
    download.format_downloaded = None
    download.downloaded_at = None
    download.assets.clear()
    if isinstance(download, EpisodeMediaDownload):
        download.downloaded_publish_status = None


def artifact_removal(session: Session, download: MediaDownloadBase) -> ArtifactRemoval | None:
    """The files of a download, found through any rename since, that go when it gives up its file: its own
    media file and sidecars, or only what an earlier attempt left behind when it has no file of its own."""
    resolved_path = None
    if download.artifact_status != MediaDownloadArtifactStatus.ABSENT.value:
        resolved_path = resolve_media_download_file(session, download)
    if resolved_path is None:
        return attempt_leftovers(session, download)
    return ArtifactRemoval(str(resolved_path), tuple(asset.path for asset in download.assets))


def files_still_there(session: Session, download: MediaDownloadBase) -> bool:
    """Whether files of the download's own are still on disk, which downloading it again would replace."""
    removal = artifact_removal(session, download)
    return removal is not None and not removal.keep_media_file and any(path.exists() for path in removal.paths)


def remove_attempt_leftovers(session: Session, download: MediaDownloadBase) -> None:
    """Remove what an earlier attempt of a download without a file of its own left behind, once the
    transaction commits. Where VODLoft does not change downloaded files, that stays where it is."""
    removal = attempt_leftovers(session, download)
    if removal is not None and changes_downloaded_files():
        call_after_commit(session, removal.remove)


def attempt_leftovers(session: Session, download: MediaDownloadBase) -> ArtifactRemoval | None:
    """What an earlier attempt of a download without a file of its own left behind.

    Such a download (absent, or missing its file) still records the path it last had, but no longer owns
    what is there: another download that rendered the same name may have taken it since. So its media file
    is never deleted, only the temporary files of an attempt, and nothing at all while another download
    records the same path.
    """
    if not download.file_path or _path_recorded_by_another_download(session, download):
        return None
    return ArtifactRemoval(
        download.file_path,
        tuple(asset.path for asset in download.assets),
        keep_media_file=True,
    )


def _path_recorded_by_another_download(session: Session, download: MediaDownloadBase) -> bool:
    return session.scalar(
        select(exists().where(
            MediaDownloadBase.file_path == download.file_path,
            MediaDownloadBase.id != download.id,
        ))
    )


def _task_key(download: MediaDownloadBase) -> str:
    if download.type in {MediaType.MOVIE.value, MediaType.MOVIE_EXTRA.value, MediaType.VIDEO.value}:
        return "download_movie"
    return "download_episode"


def _operation_context(
    download: MediaDownloadBase,
    *,
    is_redownload: bool,
    prepare_existing_artifact: bool,
) -> dict:
    media = download.media
    episode = media if isinstance(media, Episode) else None
    movie_extra = media if isinstance(media, MovieExtra) else None
    movie = media if isinstance(media, Movie) else (movie_extra.movie if movie_extra else None)
    collection = episode.collection if episode else None
    profile = download.local_media_profile

    return {
        "media_download_id": download.id,
        "media_type": download.type,
        "media_item_id": download.media_item_id,
        "source_key": media.source_key,
        "media_slug": getattr(media, "slug", None),
        "media_title": getattr(media, "title", None),
        "local_media_profile_id": download.local_media_profile_id,
        "local_media_profile_name": profile.name,
        "preferred_format": profile.preferred_format,
        "file_path": download.file_path,
        "thumbnail_path": download.thumbnail_path,
        "nfo_path": download.nfo_path,
        "episode_slug": episode.slug if episode else None,
        "episode_title": episode.title if episode else None,
        "episode_identifier": episode.episode_identifier if episode else None,
        "episode_publish_status": episode.publish_status if episode else None,
        "collection_slug": collection.slug if collection else None,
        "collection_title": collection.title if collection else None,
        "movie_slug": movie.slug if movie else None,
        "movie_title": movie.title if movie else None,
        "movie_extra_type": movie_extra.movie_extra_type if movie_extra else None,
        "is_redownload": bool(is_redownload),
        "prepare_existing_artifact": bool(prepare_existing_artifact),
    }


def get_active_media_download_operation(
    session: Session,
    media_download_id: int,
) -> Optional[TaskOperation]:
    return session.scalar(
        select(TaskOperation)
        .where(
            TaskOperation.kind == MEDIA_DOWNLOAD_OPERATION_KIND,
            TaskOperation.resource_type == "media_download",
            TaskOperation.resource_id == media_download_id,
            TaskOperation.status.in_(_ACTIVE_OPERATION_STATUSES),
            func.coalesce(TaskOperation.context["cancel_requested"].as_boolean(), False).is_(False),
        )
        .order_by(TaskOperation.created_at.desc())
        .limit(1)
    )


def media_downloads_with_an_operation(session: Session) -> set[int]:
    """Every download an operation is queued, running or waiting for, in one read.

    A canceled operation that has not ended yet counts too, so this never leaves out a
    download that ``get_active_media_download_operation`` finds an operation for.
    """
    return set(session.scalars(
        select(TaskOperation.resource_id).where(
            TaskOperation.kind == MEDIA_DOWNLOAD_OPERATION_KIND,
            TaskOperation.resource_type == "media_download",
            TaskOperation.status.in_(_ACTIVE_OPERATION_STATUSES),
        )
    ))


def _prioritize_queued_operation(
    session: Session,
    operation: TaskOperation,
) -> TaskOperation:
    """Record queue priority for an operation that has not claimed a slot yet."""
    if not operation.targets:
        raise ValueError("This queued download has no executable target")
    target = operation.targets[0]
    if not operation_target_needs_dispatch(session, operation.id, target.slot_key):
        # It can still be presented as QUEUED while its SCHEDULED TaskRun is
        # waiting for a worker thread. At that point the download already owns a
        # slot, so there is no remaining queue position to change.
        return operation

    operation.prioritized_at = datetime.now(timezone.utc)
    if operation.resource_id is not None:
        record_media_download_history(
            session,
            int(operation.resource_id),
            MediaDownloadHistoryAction.PRIORITIZED,
            metadata={"operation_id": operation.id},
            occurred_at=operation.prioritized_at,
        )
    session.flush()
    return operation


def prioritize_media_download_operation(
    session: Session,
    media_download_id: int,
) -> TaskOperation:
    """Move one queued media download ahead of the ordinary FIFO queue.

    Prioritized downloads are handled newest-first: each click records a fresh
    UTC timestamp, moving the download to the front of the prioritized group,
    including when a previously prioritized download is prioritized again.
    """
    operation = get_active_media_download_operation(session, media_download_id)
    if operation is None or operation.status != OperationStatus.QUEUED.value:
        raise ValueError("This download is not queued")

    return _prioritize_queued_operation(session, operation)


def create_media_download_operation(
    session: Session,
    download: MediaDownloadBase,
    *,
    source: str = OperationSource.SYSTEM,
    is_redownload: bool = False,
    prepare_existing_artifact: bool | None = None,
    not_before: datetime | None = None,
) -> TaskOperation:
    """Create the canonical execution operation for one MediaDownload attempt.

    UI-sourced operations represent an explicit download-button click and are
    automatically prioritized over background/profile work. If automatic work
    already queued the same MediaDownload, the user click promotes that existing
    operation rather than creating a duplicate attempt.
    """
    existing = get_active_media_download_operation(session, download.id)
    if existing is not None:
        # Explicit requests bypass an automatic post-publication admission wait.
        # They still reuse the same operation so one artifact cannot gain two
        # concurrent attempts merely because the user clicked Download.
        if source != OperationSource.SYSTEM:
            existing.context = {
                **(existing.context or {}),
                _PUBLICATION_DELAY_BYPASSED_CONTEXT_KEY: True,
            }
            clear_operation_admission_wait(existing)
            refresh_operation(session, existing.id)
            if existing.status == OperationStatus.QUEUED.value:
                _prioritize_queued_operation(session, existing)
        elif (
            not (
                isinstance(existing.context, dict)
                and existing.context.get(_PUBLICATION_DELAY_BYPASSED_CONTEXT_KEY) is True
            )
            and existing.targets
            and operation_target_needs_dispatch(
                session,
                existing.id,
                existing.targets[0].slot_key,
            )
        ):
            if not_before is not None and not_before > datetime.now(timezone.utc):
                set_operation_admission_wait(
                    existing,
                    reason=MEDIA_DOWNLOAD_PUBLICATION_DELAY_REASON,
                    message=MEDIA_DOWNLOAD_PUBLICATION_DELAY_MESSAGE,
                    until=not_before,
                )
            else:
                clear_operation_admission_wait(existing)
            refresh_operation(session, existing.id)
        return existing

    should_prepare_existing = (
        bool(is_redownload)
        if prepare_existing_artifact is None
        else bool(prepare_existing_artifact)
    )
    target = OperationTargetSpec(
        task_key=_task_key(download),
        resource_type="media_download",
        resource_id=download.id,
        task_kwargs={
            "is_redownload": bool(is_redownload),
            "prepare_existing_artifact": should_prepare_existing,
        },
        slot_key=f"media-download:{download.id}",
        # This target belongs to a constrained operation queue. Generic recovery
        # restores it to QUEUED but does not bypass maxConcurrentDownloads by
        # dispatching every interrupted/queued target at once. The task's
        # recovery_dispatcher fills available slots after recovery instead.
        recover_on_restart=False,
    )
    operation = create_operation(
        session,
        kind=MEDIA_DOWNLOAD_OPERATION_KIND,
        source=source,
        resource_type="media_download",
        resource_id=download.id,
        title=getattr(download.media, "title", None) or f"Media download {download.id}",
        targets=[target],
        context=_operation_context(
            download,
            is_redownload=is_redownload,
            prepare_existing_artifact=should_prepare_existing,
        ),
    )
    if (
        source == OperationSource.SYSTEM.value
        and not_before is not None
        and not_before > datetime.now(timezone.utc)
    ):
        set_operation_admission_wait(
            operation,
            reason=MEDIA_DOWNLOAD_PUBLICATION_DELAY_REASON,
            message=MEDIA_DOWNLOAD_PUBLICATION_DELAY_MESSAGE,
            until=not_before,
        )
        refresh_operation(session, operation.id)
    record_media_download_history(
        session,
        download.id,
        MediaDownloadHistoryAction.QUEUED,
        metadata={
            "operation_id": operation.id,
            "source": source,
            "is_redownload": bool(is_redownload),
            **(
                {"publication_delay_not_before": not_before.isoformat()}
                if not_before is not None
                else {}
            ),
        },
    )
    if (
        source == OperationSource.UI.value
        and operation.status == OperationStatus.QUEUED.value
    ):
        _prioritize_queued_operation(session, operation)
    session.flush()
    return operation


def set_media_download_operation_not_before(
    session: Session,
    media_download_id: int,
    not_before: datetime | None,
) -> TaskOperation | None:
    """Synchronize an automatic operation's pre-execution publication wait.

    Only SYSTEM operations without a TaskRun reservation are mutable here.
    Explicit UI/API work bypasses the automatic delay, and an operation that has
    already claimed a download slot must never be moved back behind admission.
    """
    operation = get_active_media_download_operation(session, media_download_id)
    if operation is None or operation.source != OperationSource.SYSTEM.value:
        return operation
    if (
        isinstance(operation.context, dict)
        and operation.context.get(_PUBLICATION_DELAY_BYPASSED_CONTEXT_KEY) is True
    ):
        return operation
    delayed = not_before is not None and not_before > datetime.now(timezone.utc)
    if not delayed and OPERATION_ADMISSION_WAIT_CONTEXT_KEY not in (operation.context or {}):
        # Nothing to set and nothing to clear. The download profile worker asks this
        # of every queued download on each pass, so it must not touch the operation.
        return operation
    # A Download Profile may also target this artifact while a manual bulk action
    # awaits final publication. Do not let a countdown-enabled profile clear that
    # explicit wait until the episode has actually reached its final version.
    wait_state = operation_admission_wait_state(operation)
    if wait_state is not None and wait_state.get("reason") == MEDIA_DOWNLOAD_COUNTDOWN_WAIT_REASON:
        download = session.get(EpisodeMediaDownload, media_download_id)
        episode = session.get(Episode, download.media_item_id) if download is not None else None
        if episode is None or episode.publish_status != EpisodePublishStatus.PUBLISHED_FINAL:
            return operation
    if not operation.targets:
        return operation

    target = operation.targets[0]
    if not operation_target_needs_dispatch(session, operation.id, target.slot_key):
        return operation

    if delayed:
        set_operation_admission_wait(
            operation,
            reason=MEDIA_DOWNLOAD_PUBLICATION_DELAY_REASON,
            message=MEDIA_DOWNLOAD_PUBLICATION_DELAY_MESSAGE,
            until=not_before,
        )
    else:
        clear_operation_admission_wait(operation)

    refresh_operation(session, operation.id)
    session.flush()
    return operation


def _set_media_download_countdown_wait(
        session: Session,
        operation: TaskOperation,
) -> None:
    """Block unstarted automatic downloads until Daily Wire publishes final media."""
    if (
        isinstance(operation.context, dict)
        and operation.context.get(_PUBLICATION_DELAY_BYPASSED_CONTEXT_KEY) is True
    ):
        return
    if not operation.targets:
        return
    if not operation_target_needs_dispatch(session, operation.id, operation.targets[0].slot_key):
        return
    set_operation_admission_wait(
        operation,
        reason=MEDIA_DOWNLOAD_COUNTDOWN_WAIT_REASON,
        message=MEDIA_DOWNLOAD_COUNTDOWN_WAIT_MESSAGE,
    )
    refresh_operation(session, operation.id)


def attach_redownload_dependencies(
        session: Session,
        parent_operation: TaskOperation,
        downloads: list[MediaDownloadBase] | tuple[MediaDownloadBase, ...],
        *,
        source: str = OperationSource.SYSTEM.value,
        respect_episode_publication: bool = False,
) -> tuple[TaskOperation, ...]:
    """Attach one independently visible media.download operation per artifact.

    Captured byte weights are frozen before any child begins destructive
    preparation. Existing active downloads are observed without ownership;
    newly created children may be canceled with the parent while exclusive.
    """
    unique_downloads = list({download.id: download for download in downloads}.values())
    if not unique_downloads:
        return ()

    sizes = {
        download.id: next(
            (
                int(size)
                for size in (download.downloaded_bytes, download.artifact_size_bytes)
                if size is not None and size > 0
            ),
            None,
        )
        for download in unique_downloads
    }
    known_sizes = [size for size in sizes.values() if size is not None]
    fallback_size = max(1, sum(known_sizes) // len(known_sizes)) if known_sizes else 1

    children: list[TaskOperation] = []
    dependency_specs: list[OperationDependencySpec] = []
    for download in unique_downloads:
        episode = session.get(Episode, download.media_item_id) if (
            respect_episode_publication and isinstance(download, EpisodeMediaDownload)
        ) else None
        waiting_for_countdown = (
            episode is not None
            and episode.publish_status == EpisodePublishStatus.PUBLISHED_PRELIMINARY
        )
        ready_at = (
            episode_download_delay_ready_at(episode)
            if episode is not None and not waiting_for_countdown
            else None
        )

        active = get_active_media_download_operation(session, download.id)
        if active is not None:
            child = active
            cancel_policy = OperationDependencyCancelPolicy.DETACH.value
            if waiting_for_countdown and child.source == OperationSource.SYSTEM.value:
                _set_media_download_countdown_wait(session, child)
            elif (
                episode is not None
                and child.source == OperationSource.SYSTEM.value
            ):
                set_media_download_operation_not_before(session, download.id, ready_at)
        else:
            is_redownload = (
                download.downloaded_at is not None
                or download.artifact_status in {
                    MediaDownloadArtifactStatus.AVAILABLE.value,
                    MediaDownloadArtifactStatus.MISSING.value,
                    MediaDownloadArtifactStatus.CORRUPTED.value,
                }
            )
            record_media_download_history(
                session,
                download.id,
                MediaDownloadHistoryAction.RETRY_REQUESTED,
                metadata={
                    "source": source,
                    "parent_operation_id": parent_operation.id,
                },
            )
            child = create_media_download_operation(
                session,
                download,
                source=source,
                is_redownload=is_redownload,
                prepare_existing_artifact=(is_redownload if respect_episode_publication else True),
                not_before=ready_at,
            )
            if waiting_for_countdown:
                _set_media_download_countdown_wait(session, child)
            cancel_policy = OperationDependencyCancelPolicy.CANCEL_IF_EXCLUSIVE.value

        weight = sizes.get(download.id) or fallback_size
        dependency_specs.append(OperationDependencySpec(
            child_operation_id=child.id,
            slot_key=f"media_download:{download.id}",
            weight=float(weight),
            required=True,
            cancel_policy=cancel_policy,
            context={
                "media_download_id": download.id,
                "captured_size_bytes": int(weight),
            },
        ))
        children.append(child)

    add_operation_dependencies(
        session,
        parent_operation.id,
        dependency_specs,
    )
    dispatch_queued_media_download_operations(session)
    return tuple(children)


ATTACH_REDOWNLOAD_BATCH_SIZE = 50


def attach_redownload_batches(
        parent_operation_id: str,
        media_download_ids: Sequence[int],
        *,
        before_batch: Callable[[], None] | None = None,
        after_batch: Callable[[int, int], None] | None = None,
) -> int:
    """Attach re-downloads to a running parent operation, a small batch at a time.

    Each batch is its own short write transaction, so a large selection never
    holds the database for long. The batch first reads the parent's cancel
    marker inside that transaction: once a cancel has committed, nothing more
    is attached, and everything attached before it was there for the cancel to
    stop. Downloads the parent already depends on are skipped, so a run that is
    recovered after a restart continues where it stopped instead of starting
    finished re-downloads again. Returns how many downloads were handled.
    """
    ids = list(dict.fromkeys(int(value) for value in media_download_ids))
    handled = 0
    for start in range(0, len(ids), ATTACH_REDOWNLOAD_BATCH_SIZE):
        if before_batch is not None:
            before_batch()
        batch = ids[start:start + ATTACH_REDOWNLOAD_BATCH_SIZE]

        def attach(session) -> bool:
            parent = session.get(TaskOperation, parent_operation_id)
            if (
                parent is None
                or parent.status not in _ACTIVE_OPERATION_STATUSES
                or operation_cancel_requested(parent)
            ):
                return False
            attached_slots = set(session.scalars(
                select(TaskOperationDependency.slot_key).where(
                    TaskOperationDependency.parent_operation_id == parent_operation_id,
                    TaskOperationDependency.slot_key.in_(
                        [f"media_download:{download_id}" for download_id in batch]
                    ),
                )
            ))
            downloads = [
                download
                for download in session.scalars(
                    select(MediaDownloadBase)
                    .where(MediaDownloadBase.id.in_(batch))
                    .order_by(MediaDownloadBase.id)
                )
                if f"media_download:{download.id}" not in attached_slots
            ]
            if downloads:
                attach_redownload_dependencies(session, parent, downloads)
            return True

        if not run_write_transaction(attach):
            return handled
        handled += len(batch)
        if after_batch is not None:
            after_batch(handled, len(ids))
    return handled


def _get_media_download_operation(
    session: Session,
    operation_id: str,
) -> TaskOperation | None:
    operation = session.get(TaskOperation, operation_id)
    if operation is None:
        return None
    if (
        operation.kind != MEDIA_DOWNLOAD_OPERATION_KIND
        or operation.resource_type != "media_download"
        or operation.resource_id is None
    ):
        raise ValueError("Operation is not a media download")
    return operation


def _history_metadata_for_operation(
    session: Session,
    operation: TaskOperation,
) -> dict:
    context = operation.context if isinstance(operation.context, dict) else {}
    task_run_id = session.scalar(
        select(func.max(TaskOperationRun.task_run_id))
        .where(TaskOperationRun.operation_id == operation.id)
    )
    metadata = {
        "operation_id": operation.id,
        "source": operation.source,
        "is_redownload": bool(context.get("is_redownload")),
    }
    if task_run_id is not None:
        metadata["task_run_id"] = int(task_run_id)
    return metadata


def cancel_media_download_operation(
    operation_id: str,
    *,
    reason: str = "Canceled by user",
    acknowledge: bool = True,
):
    """Cancel any media.download operation and durably mirror that action to history.

    The request is recorded only after the cancel itself is saved: a cancel that
    fails, for example on a locked database, must not leave history saying it
    was requested while the download still runs later.
    """
    session = get_session()
    try:
        operation = _get_media_download_operation(session, operation_id)
        if operation is None:
            return None
        media_download_id = int(operation.resource_id)
        metadata = {
            **_history_metadata_for_operation(session, operation),
            "reason": reason,
        }
    finally:
        session.close()

    snapshot = cancel_task_operation(
        operation_id,
        reason=reason,
        acknowledge=acknowledge,
    )
    if snapshot is None:
        return snapshot

    def work(session):
        record_media_download_operation_history_once(
            session,
            media_download_id,
            MediaDownloadHistoryAction.CANCEL_REQUESTED,
            operation_ids=(operation_id,),
            metadata=metadata,
            # Never later than the Canceled entry that follows it.
            occurred_at=snapshot.finished_at,
        )

    run_write_transaction(work)
    if snapshot.status != OperationStatus.CANCELED.value:
        return snapshot

    def work(session):
        canceled = {
            **metadata,
            "operation_id": snapshot.id,
            "source": snapshot.source,
            "is_redownload": bool(
                snapshot.context.get("is_redownload")
                if isinstance(snapshot.context, dict)
                else False
            ),
            "reason": reason,
        }
        if snapshot.started_at is not None and snapshot.finished_at is not None:
            canceled["duration_ms"] = max(
                0,
                int((snapshot.finished_at - snapshot.started_at).total_seconds() * 1000),
            )
        record_media_download_operation_history_once(
            session,
            media_download_id,
            MediaDownloadHistoryAction.CANCELED,
            operation_ids=(snapshot.id,),
            metadata=canceled,
            occurred_at=snapshot.finished_at,
        )

    run_write_transaction(work)
    return snapshot


def restart_media_download_operation(operation_id: str):
    """Restart a media.download operation while retaining the restart in domain history."""
    def prepare(session):
        operation = _get_media_download_operation(session, operation_id)
        if operation is None:
            return None
        was_active = operation.status in _ACTIVE_OPERATION_STATUSES
        metadata = _history_metadata_for_operation(session, operation)
        if operation_admission_wait_state(operation) is not None:
            operation.context = {
                **(operation.context or {}),
                _PUBLICATION_DELAY_BYPASSED_CONTEXT_KEY: True,
            }
            clear_operation_admission_wait(operation)
        return int(operation.resource_id), was_active, metadata

    prepared = write_when_changed(prepare)
    if prepared is None:
        return None
    media_download_id, was_active, metadata = prepared

    snapshot = restart_task_operation(operation_id)
    if snapshot is None:
        return None

    def work(session):
        if was_active:
            reason = "Replaced by restarted operation"
            cancel_metadata = {**metadata, "reason": reason}
            record_media_download_operation_history_once(
                session,
                media_download_id,
                MediaDownloadHistoryAction.CANCEL_REQUESTED,
                operation_ids=(operation_id,),
                metadata=cancel_metadata,
            )
            record_media_download_operation_history_once(
                session,
                media_download_id,
                MediaDownloadHistoryAction.CANCELED,
                operation_ids=(operation_id,),
                metadata=cancel_metadata,
            )

        record_media_download_history(
            session,
            media_download_id,
            MediaDownloadHistoryAction.RESTARTED,
            metadata={
                "operation_id": snapshot.id,
                "source": snapshot.source,
                "is_redownload": bool(
                    snapshot.context.get("is_redownload")
                    if isinstance(snapshot.context, dict)
                    else False
                ),
            },
            occurred_at=snapshot.updated_at,
        )

    run_write_transaction(work)
    return snapshot


def record_interrupted_media_download_run_history(
    session: Session,
    interrupted_runs: list[TaskRun],
    *,
    occurred_at: datetime,
) -> int:
    """Record download attempts that were still running when VODLoft stopped."""
    download_definition_ids = set(
        session.scalars(
            select(TaskDefinition.id).where(TaskDefinition.key.in_(_DOWNLOAD_TASK_KEYS))
        )
    )
    if not download_definition_ids:
        return 0

    running_runs = [
        run
        for run in interrupted_runs
        if (
            run.status == TaskStatus.RUNNING
            and run.definition_id in download_definition_ids
            and run.resource_type == ResourceType.MEDIA_DOWNLOAD
            and run.resource_id is not None
        )
    ]
    if not running_runs:
        return 0

    operation_ids_by_run: dict[int, list[str]] = {}
    running_run_ids = [run.id for run in running_runs]
    for task_run_id, operation_id in session.execute(
        select(TaskOperationRun.task_run_id, TaskOperationRun.operation_id)
        .join(TaskOperation, TaskOperation.id == TaskOperationRun.operation_id)
        .where(
            TaskOperationRun.task_run_id.in_(running_run_ids),
            TaskOperation.kind == MEDIA_DOWNLOAD_OPERATION_KIND,
        )
    ):
        operation_ids_by_run.setdefault(int(task_run_id), []).append(str(operation_id))

    recorded = 0
    for run in running_runs:
        resource_id = run.resource_id
        if not isinstance(resource_id, int):
            continue
        inputs = run.meta.get("inputs") if isinstance(run.meta, dict) else None
        metadata = {
            "task_run_id": int(run.id),
            "is_redownload": bool(
                inputs.get("is_redownload")
                if isinstance(inputs, dict)
                else False
            ),
            "reason": "Canceled due to premature shutdown",
        }
        if run.started_at is not None:
            metadata["duration_ms"] = max(
                0,
                int((occurred_at - run.started_at).total_seconds() * 1000),
            )

        if record_media_download_operation_history_once(
            session,
            resource_id,
            MediaDownloadHistoryAction.INTERRUPTED,
            operation_ids=tuple(operation_ids_by_run.get(run.id, ())),
            metadata=metadata,
            occurred_at=occurred_at,
        ) is not None:
            recorded += 1

    return recorded


def remaining_media_download_budget(session: Session) -> int:
    """Return free slots in the single download execution lane, shared with quick downloads.

    SCHEDULED TaskRuns count as reservations. The dispatcher creates those rows
    transactionally before APScheduler receives the jobs, so committed dispatches
    cannot be mistaken for free capacity merely because a worker has not started.
    """
    max_concurrent = get_settings().download_settings.max_concurrent_downloads
    primary_transfer_complete = (
        TaskRun.meta["_progress_meta"]["download"]["primary_transfer_complete"].as_boolean()
    )
    in_flight = session.scalar(
        select(func.count(TaskRun.id))
        .join(TaskDefinition, TaskDefinition.id == TaskRun.definition_id)
        .where(
            TaskDefinition.key.in_(_TRANSFER_TASK_KEYS),
            TaskRun.status.in_(_ACTIVE_RUN_STATUSES),
            func.coalesce(primary_transfer_complete, False).is_(False),
        )
    ) or 0
    return max(0, int(max_concurrent) - int(in_flight))


def _has_active_media_download_run(
    session: Session,
    media_download_id: int,
) -> bool:
    return session.scalar(
        select(TaskRun.id)
        .where(
            TaskRun.resource_type == ResourceType.MEDIA_DOWNLOAD,
            TaskRun.resource_id == media_download_id,
            TaskRun.status.in_(_ACTIVE_RUN_STATUSES),
        )
        .limit(1)
    ) is not None


def queue_episode_redownload_if_ready(
    session: Session,
    media_download_id: int,
) -> bool:
    """Consume pending episode replacement intent after the prior attempt is terminal."""
    download = session.get(EpisodeMediaDownload, media_download_id)
    if download is None or not (
        download.redownload_when_final
        or download.redownload_when_delay_passed
    ):
        return False

    episode = session.get(Episode, download.media_item_id)
    if episode is None or episode.publish_status != EpisodePublishStatus.PUBLISHED_FINAL.value:
        return False

    if (
        download.redownload_when_final
        and download.downloaded_publish_status == EpisodePublishStatus.PUBLISHED_FINAL
        and download.artifact_status == MediaDownloadArtifactStatus.AVAILABLE
    ):
        # This may already be the final version if a bulk request waited through
        # countdown while an automatic profile had armed a final re-download.
        # Keep a separate post-publication-delay intent if one was requested.
        download.redownload_when_final = False
        if not download.redownload_when_delay_passed:
            session.flush()
            return False

    active_operation = get_active_media_download_operation(session, download.id)
    if active_operation is not None:
        if (
            download.redownload_when_final
            and isinstance(active_operation.context, dict)
            and active_operation.context.get("episode_publish_status")
            == EpisodePublishStatus.PUBLISHED_FINAL.value
        ):
            # The countdown replacement is already the active final download.
            # A separate safety-delay replacement, if requested, must remain
            # armed until that manual attempt is actually terminal.
            download.redownload_when_final = False
            session.flush()
        return False

    if _has_active_media_download_run(session, download.id):
        return False

    ready_at = episode_download_delay_ready_at(episode)
    download.redownload_when_final = False
    download.redownload_when_delay_passed = False
    create_media_download_operation(
        session,
        download,
        source=OperationSource.SYSTEM.value,
        is_redownload=True,
        prepare_existing_artifact=True,
        not_before=ready_at,
    )
    session.flush()
    return True



def _reserve_target_dispatch(
    session: Session,
    operation: TaskOperation,
) -> bool:
    """Reserve and transactionally dispatch one media.download target.

    Generic TaskOperations normally create TaskRuns when APScheduler starts a
    job. The constrained download lane needs a durable reservation slightly
    earlier so its concurrency accounting remains correct while jobs wait for a
    scheduler thread. The reservation is still an ordinary TaskRun and becomes
    the exact run executed by the generic executor after commit.
    """
    if not operation.targets:
        return False
    target = operation.targets[0]
    if not operation_target_needs_dispatch(session, operation.id, target.slot_key):
        return False

    target_resource_id = target.resource_id
    if not isinstance(target_resource_id, int):
        return False
    if _has_active_media_download_run(session, target_resource_id):
        return False

    definition_id = session.scalar(
        select(TaskDefinition.id).where(TaskDefinition.key == target.task_key)
    )
    if definition_id is None:
        raise RuntimeError(f"Task definition '{target.task_key}' is not registered")

    task_kwargs = dict(target.task_kwargs or {})
    run = TaskRun(
        schedule_id=None,
        definition_id=definition_id,
        resource_type=ResourceType.MEDIA_DOWNLOAD,
        resource_id=target_resource_id,
        status=TaskStatus.SCHEDULED,
        progress=0,
        result=None,
        attempt_count=0,
        max_retries=0,
        meta={"inputs": task_kwargs} if task_kwargs else None,
    )
    session.add(run)
    session.flush()
    link_run_to_operations(
        session,
        run=run,
        task_key=target.task_key,
        operation_ids=(operation.id,),
        operation_slot=target.slot_key,
    )

    queue_task_after_commit(
        session,
        def_key=target.task_key,
        resource_type=target.resource_type,
        resource_id=target_resource_id,
        operation_ids=(operation.id,),
        operation_slot=target.slot_key,
        run_id=run.id,
        **task_kwargs,
    )
    # Priority is consumed once the operation has claimed a download slot. This
    # prevents an old click from affecting a later recovery of the same operation.
    operation.prioritized_at = None
    return True


def _ordered_queued_media_download_operations(
    session: Session,
    *,
    limit: int | None = None,
) -> list[TaskOperation]:
    """Return only dispatchable queued downloads in exact dispatcher order."""
    target_has_run = exists(
        select(TaskOperationRun.task_run_id).where(
            TaskOperationRun.operation_id == TaskOperation.id,
            TaskOperationRun.target_id == TaskOperationTarget.id,
        )
    )
    resource_has_active_run = exists(
        select(TaskRun.id).where(
            TaskRun.resource_type == ResourceType.MEDIA_DOWNLOAD,
            TaskRun.resource_id == TaskOperationTarget.resource_id,
            TaskRun.status.in_(_ACTIVE_RUN_STATUSES),
        )
    )
    stmt = (
        select(TaskOperation)
        .join(
            TaskOperationTarget,
            TaskOperationTarget.operation_id == TaskOperation.id,
        )
        .options(selectinload(TaskOperation.targets))
        .where(
            TaskOperation.kind == MEDIA_DOWNLOAD_OPERATION_KIND,
            TaskOperation.status == OperationStatus.QUEUED.value,
            TaskOperationTarget.resource_type
            == ResourceType.MEDIA_DOWNLOAD.value,
            TaskOperationTarget.resource_id.is_not(None),
            ~target_has_run,
            ~resource_has_active_run,
        )
        .order_by(
            case((TaskOperation.prioritized_at.is_not(None), 0), else_=1),
            TaskOperation.prioritized_at.desc(),
            TaskOperation.created_at.asc(),
            # Bulk dependency creation can insert many media.download operations
            # inside one transaction. SQLite's server timestamp has only
            # second-level precision, so created_at alone no longer preserves
            # their creation/FIFO order. The target id is monotonic and is the
            # durable creation-order tiebreaker for these one-target operations.
            TaskOperationTarget.id.asc(),
            TaskOperation.id.asc(),
        )
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(session.scalars(stmt))


def media_download_queue_position_subquery(*, include_admission_waits: bool = False):
    """Return a SQL subquery mapping unreserved queued downloads to 1-based positions.

    With ``include_admission_waits``, downloads that wait for admission (such as
    a publication delay) are ranked too, at the place they take once the wait ends.
    """
    queue_order = (
        case((TaskOperation.prioritized_at.is_not(None), 0), else_=1),
        TaskOperation.prioritized_at.desc(),
        TaskOperation.created_at.asc(),
        TaskOperationTarget.id.asc(),
        TaskOperation.id.asc(),
    )
    has_run = exists(
        select(TaskOperationRun.task_run_id).where(
            TaskOperationRun.operation_id == TaskOperation.id,
        )
    )
    ranked = (
        select(
            TaskOperation.resource_id.label("media_download_id"),
            func.row_number().over(order_by=queue_order).label("queue_position"),
        )
        .join(
            TaskOperationTarget,
            TaskOperationTarget.operation_id == TaskOperation.id,
        )
        .where(
            TaskOperation.kind == MEDIA_DOWNLOAD_OPERATION_KIND,
            TaskOperation.status.in_(
                (OperationStatus.QUEUED.value, OperationStatus.WAITING.value)
                if include_admission_waits
                else (OperationStatus.QUEUED.value,)
            ),
            TaskOperation.resource_type == ResourceType.MEDIA_DOWNLOAD.value,
            TaskOperation.resource_id.is_not(None),
            TaskOperationTarget.resource_type == ResourceType.MEDIA_DOWNLOAD.value,
            TaskOperationTarget.resource_id == TaskOperation.resource_id,
            ~has_run,
        )
        .subquery()
    )
    # Grouped by download, so SQLite knows each download appears once. Without that it can guess
    # the queue holds a few rows and scan all of it for every download it joins it to: with
    # thousands of downloads queued, the Downloads page then took minutes to load.
    return (
        select(ranked.c.media_download_id, func.min(ranked.c.queue_position).label("queue_position"))
        .group_by(ranked.c.media_download_id)
        .subquery()
    )


def get_media_download_queue_positions(session: Session) -> dict[int, int]:
    """Return 1-based positions for downloads still waiting to claim a slot."""
    queue = media_download_queue_position_subquery()
    return {
        int(media_download_id): int(queue_position)
        for media_download_id, queue_position in session.execute(
            select(queue.c.media_download_id, queue.c.queue_position)
            .order_by(queue.c.queue_position)
        )
    }


def _schedule_delayed_media_download_dispatch(*, run_at: datetime) -> None:
    """Wake the constrained download queue when admission waits expire.

    One job for every wait that ends at the same moment, such as all downloads of a Site that throttles:
    the dispatch it runs takes all of them."""
    from apscheduler.triggers.date import DateTrigger
    from task_manager.scheduler.scheduler import start_scheduler

    scheduler = start_scheduler()
    scheduler.add_job(
        on_media_download_task_terminal,
        trigger=DateTrigger(run_date=run_at),
        id=f"{_DELAY_DISPATCH_JOB_PREFIX}-{run_at.timestamp():.0f}",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=None,
    )


def _refresh_waiting_media_download_operations(session: Session, disk: DiskSpace | None) -> None:
    """Refresh admission waits and recreate their wakeups after restarts."""
    waiting = list(
        session.scalars(
            select(TaskOperation).where(
                TaskOperation.kind == MEDIA_DOWNLOAD_OPERATION_KIND,
                TaskOperation.status == OperationStatus.WAITING.value,
            )
        )
    )
    wait_states = {operation.id: operation_admission_wait_state(operation) for operation in waiting}
    countdown_download_ids = [
        int(operation.resource_id)
        for operation in waiting
        if (
            operation.resource_id is not None
            and (state := wait_states[operation.id]) is not None
            and state["reason"] == MEDIA_DOWNLOAD_COUNTDOWN_WAIT_REASON
        )
    ]
    # Read countdown publication states in one query, rather than doing two ORM
    # lookups per episode every time the constrained download queue is checked.
    countdown_episodes = dict(session.execute(
        select(MediaDownloadBase.id, Episode)
        .join(Episode, Episode.id == MediaDownloadBase.media_item_id)
        .where(MediaDownloadBase.id.in_(countdown_download_ids))
    ).all()) if countdown_download_ids else {}

    disk_waits = [
        operation for operation in waiting
        if (state := wait_states[operation.id]) is not None and state["reason"] == MEDIA_DOWNLOAD_DISK_SPACE_REASON
    ]
    if disk_waits:
        if not disk_almost_full(disk):
            for operation in disk_waits:
                clear_operation_admission_wait(operation)
                refresh_operation(session, operation.id)
                wait_states[operation.id] = None
        else:
            _schedule_disk_space_check()

    wake_times: set[datetime] = set()
    for operation in waiting:
        wait_state = wait_states[operation.id]
        if wait_state is None:
            refresh_operation(session, operation.id)
            continue

        if wait_state["reason"] == MEDIA_DOWNLOAD_COUNTDOWN_WAIT_REASON:
            episode = countdown_episodes.get(operation.resource_id)
            if episode is not None and episode.publish_status == EpisodePublishStatus.PUBLISHED_FINAL:
                ready_at = episode_download_delay_ready_at(episode)
                if ready_at is not None and ready_at > datetime.now(timezone.utc):
                    set_operation_admission_wait(
                        operation,
                        reason=MEDIA_DOWNLOAD_PUBLICATION_DELAY_REASON,
                        message=MEDIA_DOWNLOAD_PUBLICATION_DELAY_MESSAGE,
                        until=ready_at,
                    )
                else:
                    clear_operation_admission_wait(operation)
                refresh_operation(session, operation.id)
                wait_state = operation_admission_wait_state(operation)

        if wait_state is None:
            continue

        until = wait_state.get("until")
        if isinstance(until, (int, float)) and not isinstance(until, bool):
            wake_times.add(datetime.fromtimestamp(float(until), tz=timezone.utc))
    for run_at in wake_times:
        _schedule_delayed_media_download_dispatch(run_at=run_at)


def dispatch_queued_media_download_operations(
    session: Session,
    *,
    budget: int | None = None,
    disk: DiskSpace | None | object = _READ_THE_DISK,
) -> int:
    """Reserve queued media.download operations up to the global download limit.

    The configured concurrency limit is a global reservation budget, so the
    budget read and every TaskRun reservation stay serialized until the caller's
    transaction commits. The optional budget is only an additional upper bound;
    it can never override maxConcurrentDownloads.

    ``disk`` is the download folder's ``disk_space()``, read before the transaction by a caller that
    opens one for the dispatch alone: a disk that is slow to answer then holds no other writer up.
    """
    if disk is _READ_THE_DISK:
        # Still before this dispatch takes the writer's turn.
        disk = disk_space()
    _hold_download_dispatch_lock_until_transaction_end(session)
    _refresh_waiting_media_download_operations(session, disk)
    # Downloads wait exactly while the "disk is almost full" alert is open, so the alert follows the disk here too.
    # Before the budget: downloads held for room keep their slots, and the queue behind them must say why it waits.
    from backend.services.notifications.checks import disk_check

    disk_check(session, disk)
    if disk_almost_full(disk):
        _wait_for_disk_space(session)

    available = remaining_media_download_budget(session)
    effective_budget = available if budget is None else min(max(0, int(budget)), available)
    if effective_budget <= 0:
        return 0

    # Someone is waiting for a quick download, so it claims a free slot first.
    from task_manager.tasks.quick_download_operations import dispatch_queued_quick_downloads

    quick = dispatch_queued_quick_downloads(session, budget=effective_budget)
    effective_budget -= quick
    if effective_budget <= 0:
        return quick

    # Reservation/link filters are part of the SQL candidate query, so the
    # dispatcher only materializes operations that can actually claim a slot.
    dispatched = 0
    now = datetime.now(timezone.utc)
    daily_starts = _DailyStarts(session, now)
    wake_times: set[datetime] = set()
    while dispatched < effective_budget:
        # More than the free slots at a time: a Site that throttles can hold thousands of them back.
        operations = _ordered_queued_media_download_operations(
            session,
            limit=max(effective_budget - dispatched, _QUEUE_BATCH),
        )
        progressed = False
        waiting: list[str] = []
        for operation in operations:
            if dispatched >= effective_budget:
                break
            until = _wait_for_throttled_site(session, operation, now) or daily_starts.wait(operation)
            if until is not None:
                waiting.append(operation.id)
                wake_times.add(until)
                progressed = True
            elif _reserve_target_dispatch(session, operation):
                daily_starts.started(operation)
                dispatched += 1
                progressed = True
        # The refresh makes them wait, so they leave the queue and the next round takes others. Once a round, so
        # a bulk action's parent is refreshed once rather than for each of its downloads.
        refresh_operations(session, waiting)
        if not progressed:
            break
    for run_at in wake_times:
        _schedule_delayed_media_download_dispatch(run_at=run_at)
    return quick + dispatched


def _wait_for_disk_space(session: Session) -> None:
    """Hold every queued download while the disk is almost full, so none of them starts and fails halfway."""
    queued = _ordered_queued_media_download_operations(session)
    if not queued:
        return
    # How much is free changes while they wait; the alert on Home says that, so the message here does not.
    keep_free = get_settings().health.min_free_disk_mb * 1024 * 1024
    message = (
        f"The disk is almost full. Downloads start once {keep_free / 1024 ** 3:.1f} GB is free in the download "
        f"folder again."
    )
    for operation in queued:
        set_operation_admission_wait(operation, reason=MEDIA_DOWNLOAD_DISK_SPACE_REASON, message=message)
        refresh_operation(session, operation.id)
    _schedule_disk_space_check()


def _schedule_disk_space_check() -> None:
    """One check for all downloads that wait for room, however many there are."""
    from apscheduler.triggers.date import DateTrigger
    from task_manager.scheduler.scheduler import start_scheduler

    start_scheduler().add_job(
        _check_disk_space,
        trigger=DateTrigger(run_date=datetime.now(timezone.utc) + _DISK_SPACE_CHECK_EVERY),
        id=_DISK_SPACE_CHECK_JOB_ID,
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=None,
    )


def _check_disk_space() -> None:
    """Let the downloads that wait for room go once there is room; until then only look again later."""
    disk = disk_space()
    if not disk_almost_full(disk):
        _dispatch(disk=disk)
        return
    with get_session() as session:
        waiting = session.scalar(select(exists().where(
            TaskOperation.kind == MEDIA_DOWNLOAD_OPERATION_KIND,
            TaskOperation.status == OperationStatus.WAITING.value,
        )))
    if waiting:
        _schedule_disk_space_check()


def _wait_for_throttled_site(session: Session, operation: TaskOperation, now: datetime) -> datetime | None:
    """Hold an automatic download back while its Site throttles downloads, and say until when; a download
    asked for in the UI starts anyway. The caller refreshes the operation and schedules its wakeup."""
    if operation.source != OperationSource.SYSTEM.value or not isinstance(operation.resource_id, int):
        return None
    site = site_paused(session, operation.resource_id, now)
    if site is None:
        return None
    set_operation_admission_wait(
        operation,
        reason=MEDIA_DOWNLOAD_SITE_THROTTLED_REASON,
        message=f"{site.name} held back its better resolutions, so its downloads wait a while",
        until=site.downloads_paused_until,
    )
    return site.downloads_paused_until


class _DailyStarts:
    """The automatic downloads each Site started in the last 24 hours, to hold the next one back at its daily
    limit. A download asked for in the UI neither counts nor waits."""

    def __init__(self, session: Session, now: datetime):
        self._session = session
        self._now = now
        self._by_site: dict[str, list[datetime]] | None = None

    def _site_key(self, operation: TaskOperation) -> str | None:
        download = self._session.get(MediaDownloadBase, operation.resource_id)
        return media_site_key(download.media) if download is not None else None

    def _starts(self) -> dict[str, list[datetime]]:
        if self._by_site is None:
            first_start = (
                select(TaskRun.resource_id, func.min(TaskRun.created_at))
                .join(TaskOperationRun, TaskOperationRun.task_run_id == TaskRun.id)
                .join(TaskOperation, TaskOperation.id == TaskOperationRun.operation_id)
                .where(
                    TaskOperation.kind == MEDIA_DOWNLOAD_OPERATION_KIND,
                    TaskOperation.source == OperationSource.SYSTEM.value,
                    TaskRun.resource_type == ResourceType.MEDIA_DOWNLOAD,
                    TaskRun.created_at >= self._now - _DAILY_LIMIT_WINDOW,
                )
                .group_by(TaskRun.resource_id)
            )
            self._by_site = {}
            for media_download_id, started_at in self._session.execute(first_start):
                download = self._session.get(MediaDownloadBase, media_download_id)
                site_key = media_site_key(download.media) if download is not None else None
                if site_key is not None and started_at is not None:
                    started = started_at if started_at.tzinfo else started_at.replace(tzinfo=timezone.utc)
                    self._by_site.setdefault(site_key, []).append(started)
        return self._by_site

    def wait(self, operation: TaskOperation) -> datetime | None:
        """Hold the operation back while its Site already started its daily number of automatic downloads,
        and say until when. The caller refreshes the operation and schedules its wakeup."""
        if operation.source != OperationSource.SYSTEM.value or not isinstance(operation.resource_id, int):
            return None
        site_key = self._site_key(operation)
        limit = site_setting(site_key, SiteSetting.DAILY_DOWNLOAD_LIMIT) if site_key else 0
        if not limit:
            return None
        starts = sorted(self._starts().get(site_key, ()))
        if len(starts) < limit:
            return None
        # The next one starts when enough of the oldest downloads are more than a day old.
        until = starts[len(starts) - limit] + _DAILY_LIMIT_WINDOW
        site = self._session.get(Site, site_key)
        name = site.name if site is not None else site_key
        set_operation_admission_wait(
            operation,
            reason=MEDIA_DOWNLOAD_DAILY_LIMIT_REASON,
            message=f"{name} started its {limit} automatic {'download' if limit == 1 else 'downloads'} for today",
            until=until,
        )
        return until

    def started(self, operation: TaskOperation) -> None:
        """Count a download the dispatcher just started."""
        if operation.source != OperationSource.SYSTEM.value or not isinstance(operation.resource_id, int):
            return
        if self._by_site is None:
            return  # Counted from its TaskRun once the starts are read.
        site_key = self._site_key(operation)
        if site_key is not None:
            self._by_site.setdefault(site_key, []).append(self._now)


def queue_throttled_download_again(session: Session, media_download_id: int) -> None:
    """Queue a download again after its Site throttled it; it waits until the Site's pause ends."""
    if get_active_media_download_operation(session, media_download_id) is not None:
        return
    download = session.get(MediaDownloadBase, media_download_id)
    if download is None or download.automatic_retry_suppressed or not last_throttled(session, media_download_id):
        return
    kept = download.artifact_status != MediaDownloadArtifactStatus.ABSENT.value
    create_media_download_operation(session, download, is_redownload=kept, prepare_existing_artifact=kept)


def on_media_download_task_terminal(
    *,
    resource_type: str | None = None,
    resource_id: int | None = None,
    **_,
) -> None:
    """Finalize pending episode replacements, then fill newly freed download slots."""
    _dispatch(resource_type=resource_type, resource_id=resource_id, disk=disk_space())


def _dispatch(*, disk: DiskSpace | None, resource_type: str | None = None, resource_id: int | None = None) -> None:
    def work(session):
        if resource_type == ResourceType.MEDIA_DOWNLOAD.value and resource_id is not None:
            queue_episode_redownload_if_ready(session, resource_id)
            queue_throttled_download_again(session, resource_id)
        dispatch_queued_media_download_operations(session, disk=disk)

    try:
        run_write_transaction(work)
    except Exception:
        logger.exception("Failed to dispatch the next queued media download operation")


def on_media_download_transfer_complete() -> None:
    """Release a primary-media lane after its durable transfer-complete snapshot."""
    on_media_download_task_terminal()
