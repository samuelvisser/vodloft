"""Moving a movie's downloaded files when a setting of the movie that names them changes, such as its title.

A Video profile's output template can name a movie's files and those of its extras by the movie's own settings, such as
``{{ movie_title }}``. Changing one is an explicit change by the user, so saving it renames the files right away, as a
collection's do (``backend.services.collection_file_moves``). The Edit page shows what moves before it saves.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from backend.db.models import VideoLocalMediaProfile
from backend.db.models.media_download import MediaDownloadBase
from backend.db.models.media_item import Movie
from backend.services.change_preview import ChangePreview, Effects
from backend.services.profile_file_renames import (
    CannotNameFiles, renamed_files, request_movie_local_media_profile_file_rename,
)
from backend.services.errors import ServiceError
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.move_cause_types import MoveCause, MoveCauseOrigin, MoveCauseValue
from backend.utils.custom_metadata import get_custom_metadata

_ON_DISK = (MediaDownloadArtifactStatus.AVAILABLE.value, MediaDownloadArtifactStatus.CORRUPTED.value)

MovieSettings = dict[str, MoveCauseValue]


def naming_settings(movie: Movie) -> MovieSettings:
    """The movie's settings that a Video profile can name its files by, as they are now: take them before changing
    them. Its custom metadata goes by each field's name."""
    return {
        "title": movie.title,
        "author_name": movie.author_name,
        "extended_title": movie.extended_title,
        "mature_rating": movie.mature_rating,
        **{f"metadata.{key}": str(value) for key, value in get_custom_metadata(movie).items()},
    }


def _changes(movie: Movie, before: MovieSettings) -> list[MoveCause]:
    after = naming_settings(movie)
    return [
        MoveCause(MoveCauseOrigin.MOVIE, setting, before.get(setting), after.get(setting))
        for setting in dict.fromkeys([*before, *after]) if before.get(setting) != after.get(setting)
    ]


def _downloads(s: Session, movie: Movie) -> list[MediaDownloadBase]:
    """The downloaded files of the movie and its extras."""
    ids = [movie.id, *(extra.id for extra in movie.movie_extras)]
    return list(s.scalars(
        select(MediaDownloadBase).where(
            MediaDownloadBase.media_item_id.in_(ids), MediaDownloadBase.artifact_status.in_(_ON_DISK),
            MediaDownloadBase.file_path.is_not(None),
        ).order_by(MediaDownloadBase.id)
    ))


def preview_movie_change(s: Session, movie: Movie, change: Callable[[], None]) -> ChangePreview:
    """What saving ``change`` of the movie's settings does to its downloaded files and those of its extras: those that
    get another path, with the settings that cause it. ``change`` is made in ``s``, which the caller rolls back:
    nothing is saved. Reading only."""
    before = naming_settings(movie)
    with s.no_autoflush:
        change()
        causes = _changes(movie, before)
        if not causes:
            return ChangePreview()
        try:
            renamed = renamed_files(s, _downloads(s, movie))
        except CannotNameFiles as exc:
            raise ServiceError(f"A Local Media Profile's output template can't name the files: {exc}") from exc
    if not renamed:
        return ChangePreview()
    return ChangePreview(effects=Effects(renamed=renamed), causes=causes)


@contextmanager
def moving_movie_files(movie: Movie) -> Iterator[None]:
    """Rename the movie's downloaded files, and those of its extras, once the change made inside it changed a setting
    that names them. Runs in a write transaction."""
    before = naming_settings(movie)
    yield
    s = object_session(movie)
    if s is None or not _changes(movie, before):
        return
    profile_ids = sorted({download.local_media_profile_id for download in _downloads(s, movie)})
    for profile_id in profile_ids:
        profile = s.get(VideoLocalMediaProfile, profile_id)
        if profile is not None:
            request_movie_local_media_profile_file_rename(s, profile)


__all__ = ["moving_movie_files", "naming_settings", "preview_movie_change"]
