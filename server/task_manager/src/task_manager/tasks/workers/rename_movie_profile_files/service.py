from __future__ import annotations

from pathlib import Path

from backend.services.media_paths import media_destination
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.db.core import write_when_changed
from backend.db.models import LocalMediaProfileBase, Movie, MovieExtra, Video
from backend.db.models.media_download import MediaDownloadBase
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.media_types import MediaType
from backend.types.local_media_profile_types import LocalMediaProfileType
from backend.services.download_relocation import (
    DownloadRelocation, number_shared_destinations, plan_download_relocation, relocate_downloads,
)
from task_manager.scheduler.results import TaskResult
from task_manager.tasks.helpers.progress import update_progress
from task_manager.tasks.workers.file_watcher.service import resolve_media_download_file


_PHYSICAL_STATUSES = (
    MediaDownloadArtifactStatus.AVAILABLE.value,
    MediaDownloadArtifactStatus.CORRUPTED.value,
)

# The media types each Local Media Profile type downloads.
_PROFILE_MEDIA_TYPES = {
    LocalMediaProfileType.VIDEO.value: (MediaType.VIDEO.value, MediaType.MOVIE.value, MediaType.MOVIE_EXTRA.value),
}


def run_rename_movie_profile_files(*, local_media_profile_id: int, progress=None) -> TaskResult:
    """Plan the renames, then move the files outside any transaction. Planning looks at every file, so it runs on a
    read session, and again in a write transaction only when it has something to store."""
    update_progress(progress, 0, "Planning file renames")
    planned = write_when_changed(
        lambda session: _plan_renames(session, local_media_profile_id=local_media_profile_id)
    )
    if isinstance(planned, TaskResult):
        update_progress(progress, 100, planned.summary)
        return planned
    moves, considered, unchanged = planned
    renamed, skipped = relocate_downloads(moves, progress=progress, skip_existing=False)
    summary = f"Renamed {renamed} file(s)" + (f"; skipped {skipped} existing destination(s)" if skipped else "")
    update_progress(progress, 100, summary)
    return TaskResult(summary=summary, data={
        "files_considered": considered, "files_renamed": renamed,
        "files_unchanged": unchanged, "files_skipped_existing": skipped,
    })


def _plan_renames(
    session: Session, *, local_media_profile_id: int,
) -> TaskResult | tuple[list[DownloadRelocation], int, int]:
    """The moves to make, the number of files considered and unchanged; or the result when there is nothing to move."""
    profile = session.get(LocalMediaProfileBase, local_media_profile_id)
    if profile is None:
        return TaskResult(summary="Local Media Profile no longer exists")
    media_types = _PROFILE_MEDIA_TYPES.get(profile.type)
    if media_types is None:
        raise ValueError(f"Local Media Profile {profile.name} is not a Video profile")

    downloads = list(session.scalars(
        select(MediaDownloadBase)
        .options(
            joinedload(MediaDownloadBase.media),
            joinedload(MediaDownloadBase.local_media_profile),
        )
        .where(
            MediaDownloadBase.local_media_profile_id == local_media_profile_id,
            MediaDownloadBase.type.in_(media_types),
            MediaDownloadBase.artifact_status.in_(_PHYSICAL_STATUSES),
        )
        .order_by(MediaDownloadBase.id.asc())
    ).unique())

    if not downloads:
        return TaskResult(
            summary="No existing files need renaming",
            data={
                "files_considered": 0,
                "files_renamed": 0,
                "files_unchanged": 0,
            },
        )

    planned: list[tuple[MediaDownloadBase, Path, Path]] = []
    moves: list[DownloadRelocation] = []
    unchanged = 0
    for download in downloads:
        source = resolve_media_download_file(session, download)
        if source is None:
            raise FileNotFoundError(
                f"Cannot rename media download {download.id}: "
                f"'{download.file_path}' does not exist"
            )

        if not isinstance(download.media, (Video, Movie, MovieExtra)):
            raise ValueError(f"Media download {download.id} is not a movie, movie extra or video")
        planned.append((download, source, media_destination(session, download, profile, source)))

    destinations = number_shared_destinations([(source, destination) for _download, source, destination in planned])
    for (download, source, _wanted), destination in zip(planned, destinations):
        if source == destination:
            unchanged += 1
            continue
        moves.append(plan_download_relocation(download, source, destination))

    if not moves:
        return TaskResult(
            summary="Files already have the expected names",
            data={
                "files_considered": len(downloads),
                "files_renamed": 0,
                "files_unchanged": unchanged,
            },
        )

    return moves, len(downloads), unchanged
