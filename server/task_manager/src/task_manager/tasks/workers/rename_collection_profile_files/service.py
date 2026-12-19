from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.db.core import write_when_changed
from backend.db.models import Episode, Collection, CollectionLocalMediaProfile
from backend.db.models.media_download import EpisodeMediaDownload
from backend.services.custom_indexes import ensure_episode_custom_indexes_ready
from backend.services.media_paths import media_destination
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.services.download_relocation import (
    DownloadRelocation, missing_files_note, number_shared_destinations, plan_download_relocation, recovered_relocation,
    relocate_downloads,
)
from task_manager.scheduler.results import TaskResult
from task_manager.tasks.helpers.progress import update_progress
from task_manager.tasks.workers.file_watcher.service import resolve_media_download_file


logger = logging.getLogger(__name__)


_PHYSICAL_STATUSES = (
    MediaDownloadArtifactStatus.AVAILABLE.value,
    MediaDownloadArtifactStatus.CORRUPTED.value,
    MediaDownloadArtifactStatus.MISSING.value,
)


def run_rename_collection_profile_files(
    *,
    collection_id: int,
    local_media_profile_id: int,
    episode_ids: list[int] | tuple[int, ...] | None = None,
    expected_sources: dict[str, str] | None = None,
    season_folders: bool = True,
    progress=None,
) -> TaskResult:
    """Plan the renames, then move the files outside any transaction. Without ``season_folders`` each
    file keeps its folder and only its name changes."""
    update_progress(progress, 0, "Planning file renames")
    planned = write_when_changed(lambda session: _plan_renames(
        session, collection_id=collection_id, local_media_profile_id=local_media_profile_id,
        episode_ids=episode_ids, expected_sources=expected_sources, season_folders=season_folders,
    ))
    if isinstance(planned, TaskResult):
        update_progress(progress, 100, planned.summary)
        return planned
    moves, considered, unchanged, missing = planned
    renamed, skipped = relocate_downloads(moves, progress=progress, skip_existing=True)
    summary = (
        f"Renamed {renamed} file(s)" + (f"; skipped {skipped} existing destination(s)" if skipped else "")
        + missing_files_note(missing)
    )
    update_progress(progress, 100, summary)
    return TaskResult(summary=summary, data={
        "files_considered": considered, "files_renamed": renamed,
        "files_unchanged": unchanged, "files_skipped_existing": skipped, "files_missing": missing,
    })


def _plan_renames(
    session: Session,
    *,
    collection_id: int,
    local_media_profile_id: int,
    episode_ids,
    expected_sources: dict[str, str] | None,
    season_folders: bool = True,
) -> TaskResult | tuple[list[DownloadRelocation], int, int, int]:
    """The moves to make, the number of files considered, unchanged and missing; or the result when there is nothing to
    move. A download whose file is gone is left alone, unless its file is already at its new name.

    It looks at every file, so it first runs on a read session: finding a file updates its record in a transaction of
    its own, and only custom indexes that still had to be made make it run again in a write transaction.
    """
    profile = session.get(CollectionLocalMediaProfile, local_media_profile_id)
    if profile is None:
        return TaskResult(summary="Local Media Profile no longer exists")

    collection = session.get(Collection, collection_id)
    if collection is None:
        return TaskResult(summary="Collection no longer exists")

    stmt = (
        select(EpisodeMediaDownload)
        .options(joinedload(EpisodeMediaDownload.local_media_profile))
        .join(Episode, Episode.id == EpisodeMediaDownload.media_item_id)
        .where(
            Episode.collection_id == collection_id,
            EpisodeMediaDownload.local_media_profile_id == local_media_profile_id,
            EpisodeMediaDownload.artifact_status.in_(_PHYSICAL_STATUSES),
        )
        .order_by(Episode.index.asc(), EpisodeMediaDownload.id.asc())
    )
    if episode_ids is not None:
        ids = tuple(dict.fromkeys(int(value) for value in episode_ids))
        if not ids:
            return TaskResult(summary="No files need renaming")
        stmt = stmt.where(Episode.id.in_(ids))

    downloads = list(session.scalars(stmt).unique())
    if not downloads:
        return TaskResult(
            summary="No existing files need renaming",
            data={"files_considered": 0, "files_renamed": 0, "files_unchanged": 0},
        )

    planned: list[tuple[EpisodeMediaDownload, Path, Path]] = []
    moves: list[DownloadRelocation] = []
    unchanged = 0
    missing = 0
    for download in downloads:
        # The rename moves a local HLS bundle as a whole: it need not look at every segment.
        source = resolve_media_download_file(session, download, check_segments=False)
        if expected_sources is not None and str(source or download.file_path) != expected_sources.get(str(download.media_item_id)):
            unchanged += 1
            continue
        episode = session.get(Episode, download.media_item_id)
        if episode is None:
            raise ValueError(f"Episode for media download {download.id} no longer exists")

        ensure_episode_custom_indexes_ready(session, episode=episode, profile=profile)
        if source is None:
            recovered = download.file_path and recovered_relocation(download, media_destination(
                session, download, profile, Path(download.file_path), season_folders=season_folders,
            ))
            if recovered:
                moves.append(recovered)
            else:
                missing += 1
            continue
        planned.append((download, source, media_destination(session, download, profile, source, season_folders=season_folders)))

    destinations = number_shared_destinations([(source, destination) for _download, source, destination in planned])
    for (download, source, _wanted), destination in zip(planned, destinations):
        if source == destination:
            unchanged += 1
            continue
        moves.append(plan_download_relocation(download, source, destination))

    if not moves:
        return TaskResult(
            summary="Files already have the expected names" + missing_files_note(missing),
            data={
                "files_considered": len(downloads),
                "files_renamed": 0,
                "files_unchanged": unchanged,
                "files_missing": missing,
            },
        )

    return moves, len(downloads), unchanged, missing
