from __future__ import annotations

from pathlib import Path

from jinja2.exceptions import TemplateError

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.services.change_preview import ChangePreview, Effects, MovedFile, RenamedFiles
from backend.services.download_relocation import number_shared_destinations
from backend.services.errors import NotFoundError, ServiceError
from backend.services.media_paths import PathRules, media_destination
from backend.utils.custom_index import CustomIndexNotReadyError
from backend.db.models import (
    Episode,
    LocalMediaProfileBase,
    CollectionLocalMediaProfile,
    VideoLocalMediaProfile,
)
from backend.db.models.media_download import EpisodeMediaDownload, MediaDownloadBase
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.local_media_profile_types import LocalMediaProfileType
from backend.types.media_types import MediaType
from task_manager.scheduler.operation_factory import create_operation
from task_manager.scheduler.operations import complete_operation, queue_operation_target_dispatch

from backend.operations.local_media_profiles import LocalMediaProfileFileRenameOperation


_PHYSICAL_ARTIFACT_STATUSES = (
    MediaDownloadArtifactStatus.AVAILABLE.value,
    MediaDownloadArtifactStatus.CORRUPTED.value,
)


def request_collection_local_media_profile_file_rename(
        s: Session,
        local_media_profile_slug: str,
) -> dict[str, bool | int | str]:
    """Rename every existing episode artifact using one Collection Local Media Profile."""
    local_media_profile = (
        s.query(CollectionLocalMediaProfile)
        .filter_by(slug=local_media_profile_slug)
        .one_or_none()
    )
    if local_media_profile is None:
        raise NotFoundError("Media profile")

    episode_ids = tuple(s.scalars(
        select(Episode.id)
        .join(EpisodeMediaDownload, EpisodeMediaDownload.media_item_id == Episode.id)
        .where(
            EpisodeMediaDownload.local_media_profile_id == local_media_profile.id,
            EpisodeMediaDownload.artifact_status.in_(_PHYSICAL_ARTIFACT_STATUSES),
        )
        .distinct()
        .order_by(Episode.id.asc())
    ))
    collection_ids = tuple(s.scalars(
        select(Episode.collection_id)
        .join(EpisodeMediaDownload, EpisodeMediaDownload.media_item_id == Episode.id)
        .where(
            EpisodeMediaDownload.local_media_profile_id == local_media_profile.id,
            EpisodeMediaDownload.artifact_status.in_(_PHYSICAL_ARTIFACT_STATUSES),
        )
        .distinct()
        .order_by(Episode.collection_id.asc())
    ))

    operation = create_operation(
        s,
        LocalMediaProfileFileRenameOperation(
            local_media_profile,
            collection_ids=collection_ids,
        ),
    )
    if not collection_ids:
        complete_operation(
            s,
            operation.id,
            summary=f"No existing files use {local_media_profile.name}",
            data={
                "files_renamed": 0,
                "files_unchanged": 0,
                "files_recovered": 0,
                "files_considered": 0,
            },
        )
    else:
        for collection_id in collection_ids:
            queue_operation_target_dispatch(s, operation.id, f"collection:{collection_id}")

    s.flush()
    return {
        "queued": bool(episode_ids),
        "episodes_queued": len(episode_ids),
        "operation_id": operation.id,
    }


def request_movie_local_media_profile_file_rename(
        s: Session,
        local_media_profile: VideoLocalMediaProfile,
) -> dict[str, bool | int | str]:
    """Rename the files of a Video profile: its single videos, movies and movie extras."""
    media_types = (MediaType.VIDEO.value, MediaType.MOVIE.value, MediaType.MOVIE_EXTRA.value)
    download_ids = tuple(s.scalars(
        select(MediaDownloadBase.id)
        .where(
            MediaDownloadBase.local_media_profile_id == local_media_profile.id,
            MediaDownloadBase.type.in_(media_types),
            MediaDownloadBase.artifact_status.in_(_PHYSICAL_ARTIFACT_STATUSES),
        )
        .order_by(MediaDownloadBase.id.asc())
    ))

    operation = create_operation(
        s,
        LocalMediaProfileFileRenameOperation(
            local_media_profile,
            movie_profile=True,
        ),
    )
    if not download_ids:
        complete_operation(
            s,
            operation.id,
            summary=f"No existing files use {local_media_profile.name}",
            data={
                "files_renamed": 0,
                "files_unchanged": 0,
                "files_recovered": 0,
                "files_considered": 0,
            },
        )
    else:
        queue_operation_target_dispatch(
            s,
            operation.id,
            f"profile:{local_media_profile.id}",
        )

    s.flush()
    return {
        "queued": bool(download_ids),
        # Retain the existing accepted response contract. For Video profiles this
        # field represents managed video, movie and movie-extra artifacts rather than episodes.
        "episodes_queued": len(download_ids),
        "operation_id": operation.id,
    }


def request_local_media_profile_file_rename(
        s: Session,
        local_media_profile_slug: str,
) -> dict[str, bool | int | str]:
    profile = (
        s.query(LocalMediaProfileBase)
        .filter_by(slug=local_media_profile_slug)
        .one_or_none()
    )
    if profile is None:
        raise NotFoundError("Media profile")

    if LocalMediaProfileType(profile.type).for_collections:
        return request_collection_local_media_profile_file_rename(
            s,
            local_media_profile_slug,
        )
    if profile.type == LocalMediaProfileType.VIDEO.value:
        video_profile = s.get(VideoLocalMediaProfile, profile.id)
        if video_profile is None:
            raise NotFoundError("Media profile")
        return request_movie_local_media_profile_file_rename(s, video_profile)

    raise ServiceError("This Local Media Profile type does not support file renaming")


# Files a preview shows of each collection, newest first.
_FILES = 500


def preview_file_renames(s: Session, profile: LocalMediaProfileBase, rules: PathRules | None = None) -> ChangePreview:
    """What renaming the profile's downloaded files does, under its own rules or the draft ``rules`` a form is about to
    save: each file that gets another path, by collection, as the rename gives it (``media_destination``). A file
    whose path needs a custom index VODLoft has not worked out yet has no new path: the rename works it out. Nothing
    is saved, and no file is touched. Reading only."""
    media_types = (
        (MediaType.EPISODE.value,) if LocalMediaProfileType(profile.type).for_collections
        else (MediaType.VIDEO.value, MediaType.MOVIE.value, MediaType.MOVIE_EXTRA.value)
    )
    downloads = list(s.scalars(
        select(MediaDownloadBase).where(
            MediaDownloadBase.local_media_profile_id == profile.id,
            MediaDownloadBase.type.in_(media_types),
            MediaDownloadBase.artifact_status.in_(_PHYSICAL_ARTIFACT_STATUSES),
            MediaDownloadBase.file_path.is_not(None),
        ).order_by(MediaDownloadBase.id.asc())
    ))
    try:
        return ChangePreview(effects=Effects(renamed=renamed_files(s, downloads, rules)))
    except CannotNameFiles as exc:
        raise ServiceError(f"The output template can't name the files: {exc}", field="outputTemplate") from exc


def collection_renames(s: Session, collection_id: int) -> list[RenamedFiles]:
    """The collection's downloaded files that get another path when they are renamed under their Local Media
    Profiles as the collection is now, such as in a session that holds a change of the collection not saved yet. Reading
    only.

    Raises ``ServiceError`` when a profile's output template can't name a file."""
    downloads = list(s.scalars(
        select(EpisodeMediaDownload)
        .join(Episode, Episode.id == EpisodeMediaDownload.media_item_id)
        .where(
            Episode.collection_id == collection_id,
            EpisodeMediaDownload.artifact_status.in_(_PHYSICAL_ARTIFACT_STATUSES),
            EpisodeMediaDownload.file_path.is_not(None),
        ).order_by(EpisodeMediaDownload.id.asc())
    ))
    try:
        return renamed_files(s, downloads)
    except CannotNameFiles as exc:
        raise ServiceError(f"A Local Media Profile's output template can't name the files: {exc}") from exc


class CannotNameFiles(Exception):
    """An output template that can't name a file."""


def renamed_files(
    s: Session, downloads: list[MediaDownloadBase], rules: PathRules | None = None,
) -> list[RenamedFiles]:
    """Which of the ``downloads`` get another path when renamed, by collection, as the rename gives it
    (``media_destination``): under their own Local Media Profile's rules, or under ``rules``. A file whose path needs a
    custom index VODLoft has not worked out yet has no new path: the rename works it out."""
    planned: list[tuple[MediaDownloadBase, Path, Path | None]] = []
    for download in downloads:
        source = Path(download.file_path)
        try:
            destination = media_destination(s, download, download.local_media_profile, source, rules)
        except CustomIndexNotReadyError:
            destination = None
        except (TemplateError, ValueError, TypeError, ArithmeticError) as exc:
            raise CannotNameFiles(str(exc)) from exc
        planned.append((download, source, destination))

    known = [(source, destination) for _download, source, destination in planned if destination is not None]
    numbered = iter(number_shared_destinations(known))
    groups: dict[str, list[tuple[MediaDownloadBase, Path, Path | None]]] = {}
    for download, source, destination in planned:
        settled = next(numbered) if destination is not None else None
        if settled == source:
            continue
        media = download.media
        holder = media.collection.title if isinstance(media, Episode) else download.local_media_profile.name
        groups.setdefault(holder, []).append((download, source, settled))

    def newest(item: tuple[MediaDownloadBase, Path, Path | None]):
        published = getattr(item[0].media, "published_date", None)
        return (published is not None, published or 0, item[0].id)

    renamed = []
    for holder in sorted(groups, key=str.casefold):
        files = sorted(groups[holder], key=newest, reverse=True)
        renamed.append(RenamedFiles(holder, len(files), [
            MovedFile(download.media.title, str(source), str(destination) if destination is not None else None)
            for download, source, destination in files[:_FILES]
        ]))
    return renamed
