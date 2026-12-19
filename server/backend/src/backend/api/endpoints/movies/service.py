from __future__ import annotations

from backend.services.change_preview import ChangePreview, check_unchanged
from backend.services.movie_file_moves import moving_movie_files, preview_movie_change
from backend.utils.helpers import name_in_text
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from backend.api.endpoints.movie_extras.service import create_movie_extra
from backend.db.model_mapping import create_database_fields, update_database_fields
from backend.api.models.movie import *
from backend.db.models.media_download import MediaDownloadBase
from backend.db.models.media_item import Movie, MovieExtra
from backend.db.core import get_session
from backend.integrations.tmdb import MovieReleaseLookupResult, lookup_movie_release_metadata
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.media_types import MediaType
from backend.services.movies import (
    DAILYWIRE_RELEASE_SOURCE,
    apply_movie_release_lookup,
    index_dailywire_movie,
    look_up_release,
    sync_indexed_dailywire_movie,
)
from backend.services.errors import ServiceError
from sources import DAILYWIRE
from sources.dailywire.api.records import DwMovieRecord
from ..dailywire.movies.service import get_movie_for_action
from task_manager.scheduler.operation_factory import create_operation
from task_manager.scheduler.operations import complete_operation, queue_operation_target_dispatch
from task_manager.tasks.media_download_operations import attach_redownload_dependencies

from backend.operations.movies import (
    MovieDeleteDownloadsOperation,
    MovieExtrasRefreshOperation,
    MovieRedownloadOperation,
)


def get_movies_list(s: Session) -> list[MovieAPIRead]:
    items = s.query(Movie).order_by(Movie.title.asc()).all()
    return [MovieAPIRead.model_validate(it) for it in items]


def get_movie(s: Session, movie_slug: str) -> MovieAPIRead:
    item = s.query(Movie).filter(Movie.slug == movie_slug).one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Movie not found")
    return MovieAPIRead.model_validate(item)


def request_movie_extras_refresh(s: Session, movie_slug: str) -> dict[str, bool | str]:
    """Queue a UI-visible movie-extra refresh through the TaskOperation pipeline."""
    movie: Optional[Movie] = s.query(Movie).filter(Movie.slug == movie_slug).one_or_none()
    if movie is None:
        raise HTTPException(status_code=404, detail="Movie not found")

    operation = create_operation(s, MovieExtrasRefreshOperation(movie))
    queue_operation_target_dispatch(s, operation.id, operation.targets[0].slot_key)
    return {"queued": True, "operation_id": operation.id}


def _movie_downloads_with_files(s: Session, movie_slug: str) -> tuple[Movie, tuple[MediaDownloadBase, ...]]:
    """The movie and the downloads of it and its extras that have a file."""
    movie: Optional[Movie] = s.query(Movie).filter(Movie.slug == movie_slug).one_or_none()
    if movie is None:
        raise HTTPException(status_code=404, detail="Movie not found")

    movie_extra_ids = select(MovieExtra.id).where(
        MovieExtra.movie_id == movie.id
    )
    downloads = tuple(
        s.query(MediaDownloadBase)
        .filter(
            or_(
                and_(
                    MediaDownloadBase.type == MediaType.MOVIE.value,
                    MediaDownloadBase.media_item_id == movie.id,
                ),
                and_(
                    MediaDownloadBase.type == MediaType.MOVIE_EXTRA.value,
                    MediaDownloadBase.media_item_id.in_(movie_extra_ids),
                ),
            ),
            MediaDownloadBase.artifact_status != MediaDownloadArtifactStatus.ABSENT.value,
        )
        .order_by(MediaDownloadBase.id.asc())
        .all()
    )
    return movie, downloads


def request_movie_redownload(s: Session, movie_slug: str) -> dict[str, bool | int | str]:
    movie, downloads = _movie_downloads_with_files(s, movie_slug)
    download_ids = tuple(download.id for download in downloads)

    operation = create_operation(
        s,
        MovieRedownloadOperation(movie, media_download_ids=download_ids),
    )
    if not download_ids:
        complete_operation(
            s,
            operation.id,
            summary=f"No downloaded media exists for {name_in_text(movie.title)}",
            data={"downloads_requested": 0, "downloads_completed": 0},
        )
    else:
        attach_redownload_dependencies(s, operation, downloads)

    s.flush()
    return {
        "queued": bool(download_ids),
        "downloads_queued": len(download_ids),
        "operation_id": operation.id,
    }


def request_movie_download_delete(s: Session, movie_slug: str) -> dict[str, bool | int | str]:
    """Delete the files of a movie and its extras, keeping their download records."""
    movie, downloads = _movie_downloads_with_files(s, movie_slug)
    download_ids = tuple(download.id for download in downloads)

    operation = create_operation(
        s,
        MovieDeleteDownloadsOperation(movie, media_download_ids=download_ids),
    )
    if not download_ids:
        complete_operation(
            s,
            operation.id,
            summary=f"No downloaded media exists for {name_in_text(movie.title)}",
            data={"files_deleted": 0, "downloads_requested": 0},
        )
    else:
        for download_id in download_ids:
            queue_operation_target_dispatch(s, operation.id, f"media_download:{download_id}")

    s.flush()
    return {
        "queued": bool(download_ids),
        "downloads_queued": len(download_ids),
        "operation_id": operation.id,
    }


def _movie_to_retry(s: Session, movie_slug: str) -> Movie:
    item: Optional[Movie] = s.query(Movie).filter(Movie.slug == movie_slug).one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Movie not found")
    if item.release_date_source == DAILYWIRE_RELEASE_SOURCE:
        raise HTTPException(
            status_code=409,
            detail="Daily Wire already supplies this movie's release date",
        )
    if item.release_date_lookup_status != "error":
        raise HTTPException(
            status_code=409,
            detail="TMDB release metadata can only be retried after a lookup error",
        )
    return item


def retry_release_lookup(s: Session, movie_slug: str) -> MovieReleaseLookupResult:
    """Look a movie's release date up at TMDB again after a lookup error. With a read session, before the write
    transaction that stores it with ``store_retried_release``."""
    item = _movie_to_retry(s, movie_slug)
    lookup = lookup_movie_release_metadata(
        title=item.title,
        description=item.description,
        duration_seconds=item.duration,
    )
    if lookup is None:
        raise HTTPException(
            status_code=422,
            detail="Configure a TMDB API Read Access Token before retrying movie release metadata",
        )
    return lookup


def store_retried_release(s: Session, movie_slug: str, lookup: MovieReleaseLookupResult) -> MovieAPIRead:
    item = _movie_to_retry(s, movie_slug)
    apply_movie_release_lookup(item, lookup)
    s.flush()
    return MovieAPIRead.model_validate(item)


def create_movie(s: Session, body: MovieAPICreate) -> MovieAPIRead:
    item = create_database_fields(
        Movie,
        body,
        exclude_fields={"movie_extras", "official_trailer_slug"},
    )
    item.type = MediaType.MOVIE.value
    s.add(item)
    s.flush()

    for movie_extra in body.movie_extras:
        create_movie_extra(s, item.id, movie_extra)

    if body.official_trailer_slug is not None:
        official_trailer = next(
            (extra for extra in item.movie_extras if extra.slug == body.official_trailer_slug),
            None,
        )
        if official_trailer is None:
            raise ServiceError("The official trailer must be one of the movie's extras", field="officialTrailerSlug")
        item.official_trailer = official_trailer
        s.flush()

    return MovieAPIRead.model_validate(item)


def refresh_dailywire_movie(
    s: Session,
    movie_slug: str,
    movie_data: DwMovieRecord,
    *,
    release: MovieReleaseLookupResult | None = None,
) -> MovieAPIRead:
    """Refresh a movie that is already indexed without ever creating a new row."""
    item: Optional[Movie] = s.query(Movie).filter(Movie.slug == movie_slug).one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Movie not found")

    sync_indexed_dailywire_movie(s, movie=item, movie_data=movie_data, release=release)
    return MovieAPIRead.model_validate(item)


def update_movie(s: Session, movie_slug: str, body: MovieAPIUpdate) -> MovieAPIRead:
    item: Optional[Movie] = s.query(Movie).filter(Movie.slug == movie_slug).one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Movie not found")

    # The files a Video profile names by what changed, such as the title, move right away.
    with moving_movie_files(item):
        update_database_fields(item, body, exclude_fields={"fingerprint"})
        s.flush()
    return MovieAPIRead.model_validate(item)


def preview_movie_update(s: Session, movie_slug: str, body: MovieAPIUpdate) -> ChangePreview:
    """What saving ``body`` does to the downloaded files of the movie and its extras, such as moving those a new title
    renames. Changes the movie in ``s`` to work it out: the caller rolls it back."""
    item = s.query(Movie).filter(Movie.slug == movie_slug).one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Movie not found")
    return preview_movie_change(s, item, lambda: update_database_fields(item, body, exclude_fields={"fingerprint"}))


def check_movie_update(s: Session, movie_slug: str, body: MovieAPIUpdate) -> None:
    """Refuse the save when it would now move other files than the preview the user agreed to showed. Changes the
    movie in ``s`` to work it out: the caller rolls it back."""
    check_unchanged(body.fingerprint, preview_movie_update(s, movie_slug, body))


def delete_movie(s: Session, movie_slug: str) -> MovieAPIRead:
    item = s.query(Movie).filter(Movie.slug == movie_slug).one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Movie not found")

    payload = MovieAPIRead.model_validate(item)
    s.delete(item)
    s.flush()
    return payload


def look_up_movies(
    source_key: str, slugs: list[str],
) -> list[tuple[DwMovieRecord, MovieReleaseLookupResult | None]]:
    """The Source's records of the movies ``slugs``, such as a Daily Wire host's movies a creator adds, with their
    release dates, looked up before the write transaction that adds them with ``add_movies``."""
    if not slugs:
        return []
    if source_key != DAILYWIRE:
        raise ServiceError("VODLoft can't add movies from this site")
    records = [get_movie_for_action(slug) for slug in slugs]
    s = get_session()
    try:
        return [(record, look_up_release(s, record)) for record in records]
    finally:
        s.close()


def add_movies(s: Session, movies: list[tuple[DwMovieRecord, MovieReleaseLookupResult | None]]) -> list[Movie]:
    """Put movies looked up with ``look_up_movies`` in the Library. ``s`` is a write transaction's session."""
    return [index_dailywire_movie(s, record, release=release)[0] for record, release in movies]
