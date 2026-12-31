from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence, cast

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, lazyload, selectinload

from backend.db.core import run_write_transaction
from backend.db.models import DownloadProfile, Episode, LocalMediaProfileBase, Metadata
from backend.db.models.media_item.Episode import DOWNLOAD_DISMISSED_META_PREFIX
from backend.db.models.media_download import EpisodeMediaDownload, MediaDownloadBase
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.media_download_history_types import MediaDownloadHistoryAction
from backend.types.episode_types import EpisodePublishStatus
from backend.services.notifications.emitters import episode_deleted
from backend.services.episode_filters import EpisodeSelection, evaluate, is_date_line, retention_downloads, retention_removes, wanted_episodes
from backend.types.media_types import MediaType
from backend.services.media_download_history import automatic_retry_at, gives_up_retrying, record_media_download_history
from backend.services.download_options import effective_filename_mode, file_changes
from backend.services.download_relocation import remove_folders_left_empty
from backend.utils.output_template import resolve_episode_output_path
from task_manager.tasks.media_download_operations import (
    ArtifactRemoval,
    artifact_removal,
    delete_download_files,
    files_still_there,
    get_active_media_download_operation,
    media_downloads_with_an_operation,
    prepare_media_download_artifact,
)
from task_manager.tasks.workers.file_watcher.service import (
    media_download_file_is_as_recorded,
    resolve_media_download_file,
)

logger = logging.getLogger(__name__)


def _download_profile_stmt():
    """Load profiles with the collection and filters Which episodes needs."""
    return select(DownloadProfile).options(
        joinedload(DownloadProfile.collection),
        selectinload(DownloadProfile.filters),
    )


def resolve_target_profiles(
        s: Session, *, resource_type: Optional[str], resource_id: Optional[int]
) -> Sequence[DownloadProfile]:
    """Resolve which enabled Download Profiles a worker run should act on."""
    if resource_type == "episode":
        episode = s.get(Episode, resource_id) if resource_id is not None else None
        if episode is None:
            return []
        return _enabled_profiles_for_collection(s, episode.collection_id)

    if resource_type == "collection":
        if resource_id is None:
            return []
        return _enabled_profiles_for_collection(s, resource_id)

    if resource_type == "download_profile" and resource_id:
        profile = s.scalars(
            _download_profile_stmt().where(DownloadProfile.id == resource_id)
        ).one_or_none()
        if profile is None or not profile.enable_profile:
            return []
        return [profile]

    return list(s.scalars(
        _download_profile_stmt().where(DownloadProfile.enable_profile.is_(True))
    ))


def _enabled_profiles_for_collection(s: Session, collection_id: int) -> Sequence[DownloadProfile]:
    return list(s.scalars(
        _download_profile_stmt().where(
            DownloadProfile.collection_id == collection_id,
            DownloadProfile.enable_profile.is_(True),
        )
    ))


def get_download_profile_episodes(
        s: Session,
        profile: DownloadProfile,
        *,
        only_episode: Optional[Episode] = None,
) -> list[Episode]:
    """Episodes a Download Profile currently wants represented by artifacts."""
    return wanted_episodes(
        s,
        EpisodeSelection.of_profile(profile),
        only_episode=only_episode,
    )


_EPISODES_NAMED_IN_A_QUERY = 100
# SQLite allows a query this many values at most.
_IDS_PER_QUERY = 900


def episodes_with_nothing_to_do(s: Session, profile: DownloadProfile, episodes: Sequence[Episode]) -> set[int]:
    """The wanted episodes whose download is on disk and asks nothing of this pass.

    A pass mostly finds what the one before it left: every file where it belongs. This finds that
    out in a few reads and a look at each file, before any write transaction, so only the episodes
    that do need something are reconciled one by one by ``ensure_episode_download``. It leaves out
    no episode that function would change anything for.
    """
    wanted = {episode.id: episode for episode in episodes}
    if not wanted:
        return set()
    statement = (
        select(EpisodeMediaDownload)
        .join(Episode, Episode.id == EpisodeMediaDownload.media_item_id)
        .where(
            Episode.collection_id == profile.collection_id,
            EpisodeMediaDownload.local_media_profile_id == profile.local_media_profile_id,
            EpisodeMediaDownload.download_profile_id == profile.id,
            EpisodeMediaDownload.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
        )
        # Looking at the file needs neither its sidecar files nor its metadata rows.
        .options(lazyload(EpisodeMediaDownload.assets), lazyload(EpisodeMediaDownload.meta_items))
    )
    if len(wanted) <= _EPISODES_NAMED_IN_A_QUERY:
        # A pass for one new episode has no use for the rest of the collection's downloads.
        statement = statement.where(EpisodeMediaDownload.media_item_id.in_(wanted))
    downloads = s.scalars(statement).all()
    busy = media_downloads_with_an_operation(s)
    marks_for_final = profile.download_with_countdown and profile.redownload_final
    settled = set()
    for download in downloads:
        episode = wanted.get(download.media_item_id)
        if episode is None or download.id in busy:
            continue
        if (
            marks_for_final
            and episode.publish_status == EpisodePublishStatus.PUBLISHED_PRELIMINARY
            and not download.redownload_when_final
            and not download.automatic_retry_suppressed
        ):
            continue
        if media_download_file_is_as_recorded(download):
            settled.add(episode.id)
    return settled


def dismissed_episodes(s: Session, profile: DownloadProfile, episode_ids: Sequence[int]) -> set[int]:
    """Which of these episodes had their download for the profile's Local Media Profile deleted by a person.

    ``Episode.download_dismissed`` in one read, for episodes loaded without their metadata rows.
    """
    if not episode_ids:
        return set()
    key = f"{DOWNLOAD_DISMISSED_META_PREFIX}{profile.local_media_profile_id}"
    dismissed: set[int] = set()
    for start in range(0, len(episode_ids), _IDS_PER_QUERY):
        dismissed.update(s.scalars(select(Metadata.parent_id).where(
            Metadata.parent_table == Episode.__tablename__,
            Metadata.key == key,
            Metadata.value.is_not(None),
            Metadata.parent_id.in_(episode_ids[start:start + _IDS_PER_QUERY]),
        )))
    return dismissed


@dataclass(frozen=True)
class DownloadAction:
    """Whether one persistent MediaDownload needs a new media.download operation."""

    media_download_id: int
    needs_operation: bool
    is_redownload: bool = False
    prepare_existing_artifact: bool | None = None


def ensure_episode_download(
        s: Session,
        profile: DownloadProfile,
        episode: Episode,
        *,
        defer_artifact_preparation: bool = False,
) -> DownloadAction:
    """Reconcile one desired episode artifact without encoding worker state on it."""
    local_media_profile = cast(LocalMediaProfileBase, profile.local_media_profile)
    local_media_profile_id = cast(int, profile.local_media_profile_id)
    existing: Optional[EpisodeMediaDownload] = (
        s.query(EpisodeMediaDownload)
        .filter(
            EpisodeMediaDownload.media_item_id == episode.id,
            EpisodeMediaDownload.local_media_profile_id == profile.local_media_profile_id,
        )
        .one_or_none()
    )
    redownload_when_final = (
        profile.download_with_countdown
        and profile.redownload_final
        and episode.publish_status == EpisodePublishStatus.PUBLISHED_PRELIMINARY
    )

    if existing is None:
        download = EpisodeMediaDownload(
            type=MediaType.EPISODE.value,
            media_item_id=episode.id,
            local_media_profile_id=local_media_profile_id,
            download_profile_id=profile.id,
            artifact_status=MediaDownloadArtifactStatus.ABSENT.value,
            file_path="",
            redownload_when_final=redownload_when_final,
        )
        s.add(download)
        s.flush()
        download.file_path = str(resolve_episode_output_path(
            local_media_profile.output_template,
            episode=episode,
            local_media_profile=local_media_profile,
            media_download=download,
            filename_mode=effective_filename_mode(local_media_profile),
        ))
        s.flush()
        record_media_download_history(
            s,
            download.id,
            MediaDownloadHistoryAction.CREATED,
            metadata={
                "file_path": download.file_path,
                "local_media_profile_id": local_media_profile_id,
                "download_profile_id": profile.id,
            },
        )
        return DownloadAction(download.id, True)

    if redownload_when_final and not existing.automatic_retry_suppressed:
        existing.redownload_when_final = True

    target_path = str(resolve_episode_output_path(
        local_media_profile.output_template,
        episode=episode,
        local_media_profile=local_media_profile,
        media_download=existing,
        filename_mode=effective_filename_mode(local_media_profile),
    ))

    if get_active_media_download_operation(s, existing.id) is not None:
        if existing.download_profile_id != profile.id:
            existing.download_profile_id = profile.id
        s.flush()
        return DownloadAction(existing.id, False)

    if existing.artifact_status != MediaDownloadArtifactStatus.ABSENT.value:
        resolve_media_download_file(s, existing)

    if existing.download_profile_id != profile.id:
        existing.download_profile_id = profile.id

    if existing.automatic_retry_suppressed:
        s.flush()
        return DownloadAction(existing.id, False)

    if existing.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value:
        s.flush()
        return DownloadAction(existing.id, False)

    if existing.artifact_status == MediaDownloadArtifactStatus.MISSING.value and not _folder_is_there(existing.file_path):
        # The folder went with the file, as when the disk with the downloads is not mounted: downloading everything
        # again would fill whatever disk is there now. The file watcher finds the files once the disk is back; a file
        # deleted from a folder that is still there is downloaded again as before.
        logger.warning(
            "Not downloading media download %s again: the folder of its missing file '%s' is gone too",
            existing.id, existing.file_path,
        )
        s.flush()
        return DownloadAction(existing.id, False)

    if gives_up_retrying(s, existing.id):
        # It failed every time for a week: only Retry tries it again.
        existing.automatic_retry_suppressed = True
        record_media_download_history(s, existing.id, MediaDownloadHistoryAction.RETRIES_STOPPED)
        s.flush()
        return DownloadAction(existing.id, False)

    if automatic_retry_at(s, existing.id) is not None:
        # It keeps failing: it waits longer after each failed try (automatic_retry_at).
        s.flush()
        return DownloadAction(existing.id, False)

    if (
        not file_changes().deletes
        and existing.artifact_status != MediaDownloadArtifactStatus.ABSENT.value
        and files_still_there(s, existing)
    ):
        # Downloading it again would replace a file VODLoft may not replace.
        s.flush()
        return DownloadAction(existing.id, False)

    if defer_artifact_preparation:
        needs_preparation = (
            existing.artifact_status != MediaDownloadArtifactStatus.ABSENT.value
        )
        s.flush()
        return DownloadAction(
            existing.id,
            True,
            prepare_existing_artifact=needs_preparation,
        )

    prepare_media_download_artifact(s, existing)
    existing.file_path = target_path
    s.flush()
    return DownloadAction(existing.id, True)


def _folder_is_there(file_path: str | None) -> bool:
    """Whether the folder a download's file was in can be read, so a file missing from it was really removed."""
    if not file_path:
        return True
    try:
        return Path(file_path).parent.is_dir()
    except OSError:
        return False


@dataclass(frozen=True)
class ExpiredDownload:
    """A download its profile's retention takes away, with the files to delete first."""
    id: int
    removal: ArtifactRemoval | None
    deleted_file: str | None
    """The file the Episode deleted notification names; None when the download had none."""
    reason: str


def expired_downloads(s: Session, profile: DownloadProfile) -> list[ExpiredDownload]:
    """The downloads that a date line of the profile now leaves out.

    Only date lines delete: changing the other filters later never deletes anything,
    and downloads kept by hand or by a Keep filter are never removed. With manual downloads
    included, the Collection's manual downloads in the profile's Local Media Profile go too. A download that
    is not on disk yet goes as soon as a date line leaves it out; one that is, only when
    the profile deletes older episodes.
    """
    if not any(is_date_line(item) for item in profile.filters):
        return []
    evaluation = evaluate(s, EpisodeSelection.of_profile(profile))
    expired = []
    for row in retention_downloads(s, profile):
        if not retention_removes(evaluation, row, delete_older_episodes=profile.delete_older_episodes):
            continue
        removal = deleted_file = None
        if profile.delete_older_episodes:
            if row.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value:
                deleted_file = row.file_path
            # Finds a file the user renamed in its folder, as any other removal does. Temporary files of an
            # unfinished attempt go too, also when nothing finished on disk.
            removal = artifact_removal(s, row)
        expired.append(ExpiredDownload(row.id, removal, deleted_file, (
            "It fell outside its Download Profile's limit." if row.download_profile_id is not None
            else "It fell outside the limit of a Download Profile that also deletes manual downloads."
        )))
    return expired


def remove_expired_downloads(expired: list[ExpiredDownload]) -> int:
    """Delete the files of these downloads and then forget them. Runs outside any transaction.

    One whose files cannot be deleted stays in VODLoft, and the next run tries it again."""
    gone: list[ExpiredDownload] = []
    folders: set[Path] = set()
    for download in expired:
        # Where VODLoft may not delete files, retention only forgets downloads that have no file yet.
        if download.removal is not None and file_changes().deletes:
            try:
                delete_download_files(download.id, download.removal)
            except OSError as exc:
                logger.warning("Kept download %s, whose files could not be deleted: %s", download.id, exc)
                continue
            folders.update(path.parent for path in download.removal.paths)
        gone.append(download)
    if not gone:
        return 0
    remove_folders_left_empty(folders)

    def forget(s: Session) -> int:
        forgotten = 0
        for download in gone:
            row = s.get(MediaDownloadBase, download.id)
            if row is None:
                continue
            if download.deleted_file is not None:
                episode_deleted(s, row.media, path=download.deleted_file, reason=download.reason)
            # Retention cleanup is the end of this managed download's lifetime.
            s.delete(row)
            forgotten += 1
        return forgotten

    return run_write_transaction(forget)
