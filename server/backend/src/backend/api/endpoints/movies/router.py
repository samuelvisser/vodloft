from fastapi import APIRouter, HTTPException, status

from .service import *
from .bulk import delete_movies
from ...models.profile_bulk import BulkResultRead, BulkSelectionIn
from ...models.movie import *
from ...models.media_download import MediaDownloadAPICreate
from ...models.operations import (
    MediaDownloadOperationAccepted,
    MovieDeleteDownloadsOperationAccepted,
    MovieRedownloadOperationAccepted,
    TaskOperationAccepted,
)
from ..dailywire.movies.service import (
    get_live_movie as get_live_dailywire_movie,
    get_movie_for_action as get_dailywire_movie,
)
from ..media_downloads.service import create_movie_download, create_movie_extra_download
from backend.app import db_session
from backend.api.models.change_preview import ChangePreviewAPIRead
from task_manager.scheduler.types import OperationSource
from task_manager.tasks.media_download_operations import (
    create_media_download_operation,
    dispatch_queued_media_download_operations,
)
from backend.security.access import Access, Area, Level
from backend.security.deps import may_delete_files, requires, signed_in
from backend.db.core import run_write_transaction

router = APIRouter(prefix="/movies", tags=["Movies"])


def _release(movie_data):
    """The movie's release date from TMDB when one is due, looked up before the write transaction."""
    with db_session() as s:
        return look_up_release(s, movie_data)


@router.post("/bulk/delete", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=BulkResultRead)
def movies_bulk_delete(body: BulkSelectionIn):
    """Delete the chosen movies, as deleting each on its page does."""
    return run_write_transaction(lambda s: delete_movies(s, body))


@router.post("/{movie_slug}/index", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=MovieAPIRead, status_code=status.HTTP_201_CREATED)
def movie_index(movie_slug: str, access: Access = signed_in()):
    """Index a browsed Daily Wire movie and its extras without downloading anything."""
    access.check_site("dailywire")
    try:
        movie_data = get_dailywire_movie(movie_slug)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    release = _release(movie_data)

    def work(s):
        movie, _ = index_dailywire_movie(s, movie_data, release=release)
        return MovieAPIRead.model_validate(movie)

    return run_write_transaction(work)


@router.post(
    "/{movie_slug}/downloads",
    dependencies=[requires(Area.MANAGED_DOWNLOADS, Level.MANAGE)],
    response_model=MediaDownloadOperationAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def movie_download_create(movie_slug: str, body: MediaDownloadAPICreate):
    """Persist a movie artifact target and start it as a generic UI operation."""
    try:
        movie_data = get_dailywire_movie(movie_slug)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    release = _release(movie_data)

    def work(s):
        movie, _ = index_dailywire_movie(s, movie_data, release=release)
        download = create_movie_download(s, movie, body)
        operation = create_media_download_operation(
            s,
            download,
            source=OperationSource.UI,
        )
        dispatch_queued_media_download_operations(s)
        result = {
            "queued": True,
            "operation_id": operation.id,
            "media_download_id": download.id,
        }
        return result

    return run_write_transaction(work)


@router.post(
    "/{movie_slug}/extras/{movie_extra_slug}/downloads",
    dependencies=[requires(Area.MANAGED_DOWNLOADS, Level.MANAGE)],
    response_model=MediaDownloadOperationAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def movie_extra_download_create(movie_slug: str, movie_extra_slug: str, body: MediaDownloadAPICreate):
    """Persist a movie-extra artifact target and start it as a generic UI operation."""
    try:
        movie_data = get_dailywire_movie(movie_slug)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    release = _release(movie_data)

    def work(s):
        movie, _ = index_dailywire_movie(s, movie_data, release=release)
        download = create_movie_extra_download(s, movie, movie_extra_slug, body)
        operation = create_media_download_operation(
            s,
            download,
            source=OperationSource.UI,
        )
        dispatch_queued_media_download_operations(s)
        result = {
            "queued": True,
            "operation_id": operation.id,
            "media_download_id": download.id,
        }
        return result

    return run_write_transaction(work)


@router.post(
    "/{movie_slug}/extras/refresh",
    dependencies=[requires(Area.LIBRARY, Level.MANAGE)],
    response_model=TaskOperationAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def movie_extras_refresh(movie_slug: str):
    """Queue a UI-visible refresh that indexes newly published movie extras."""
    def work(s):
        return request_movie_extras_refresh(s, movie_slug)

    return run_write_transaction(work)


@router.post(
    "/{movie_slug}/redownload-media",
    dependencies=[requires(Area.MANAGED_DOWNLOADS, Level.MANAGE)],
    response_model=MovieRedownloadOperationAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def movie_redownload_media(movie_slug: str):
    """Delete and re-download all existing movie and movie-extra artifacts."""
    def work(s):
        return request_movie_redownload(s, movie_slug)

    return run_write_transaction(work)


@router.post(
    "/{movie_slug}/delete-downloads",
    dependencies=[requires(Area.MANAGED_DOWNLOADS, Level.MANAGE), may_delete_files()],
    response_model=MovieDeleteDownloadsOperationAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def movie_delete_downloads(movie_slug: str):
    """Delete all existing movie and movie-extra files, keeping their download records."""
    def work(s):
        return request_movie_download_delete(s, movie_slug)

    return run_write_transaction(work)


@router.get("", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=list[MovieAPIRead])
def movie_list():
    with db_session() as s:
        return get_movies_list(s)


@router.post("", dependencies=[requires(Area.ADD_MEDIA, Level.VIEW)], response_model=MovieAPIRead, status_code=status.HTTP_201_CREATED)
def movie_create(body: MovieAPICreate, access: Access = signed_in()):
    access.check_link_at(body.source_key, body.sharing_url)
    def work(s):
        return create_movie(s, body)

    return run_write_transaction(work)


@router.post("/{movie_slug}/release-metadata/retry", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=MovieAPIRead)
def movie_release_metadata_retry(movie_slug: str):
    with db_session() as s:
        lookup = retry_release_lookup(s, movie_slug)
    return run_write_transaction(lambda s: store_retried_release(s, movie_slug, lookup))


@router.post("/{movie_slug}/refresh", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=MovieAPIRead)
def movie_refresh(movie_slug: str):
    """Refresh an indexed movie from Daily Wire while callers keep rendering local data."""
    try:
        movie_data = get_live_dailywire_movie(movie_slug)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    release = _release(movie_data)

    def work(s):
        return refresh_dailywire_movie(s, movie_slug, movie_data, release=release)

    return run_write_transaction(work)


@router.get("/{movie_slug}", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=MovieAPIRead)
def movie_detail(movie_slug: str):
    with db_session() as s:
        return get_movie(s, movie_slug)


@router.post("/{movie_slug}/preview", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=ChangePreviewAPIRead)
def movie_update_preview(movie_slug: str, body: MovieAPIUpdate):
    """What saving these settings does to the downloaded files of the movie and its extras, such as moving those a
    new title renames, and which settings cause it. Changes nothing."""
    with db_session() as s:
        try:
            return ChangePreviewAPIRead.model_validate(preview_movie_update(s, movie_slug, body))
        finally:
            s.rollback()


@router.patch("/{movie_slug}", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=MovieAPIRead)
def movie_update(movie_slug: str, body: MovieAPIUpdate):
    """Change the movie. The downloaded files that a new title, for one, renames move to their new paths right away."""
    if body.fingerprint is not None:
        with db_session() as s:
            try:
                check_movie_update(s, movie_slug, body)
            finally:
                s.rollback()

    def work(s):
        return update_movie(s, movie_slug, body)

    return run_write_transaction(work)


@router.delete("/{movie_slug}", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=MovieAPIRead)
def movie_delete(movie_slug: str):
    def work(s):
        return delete_movie(s, movie_slug)

    return run_write_transaction(work)
