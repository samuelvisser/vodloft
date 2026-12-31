from fastapi import APIRouter, Query, status

from .service import *
from ...models.episode import *
from ...models.collection import MetadataRefreshAPIRequest
from ...models.reconcile import MovePreviewAPIRead, ReconcileAPIIn, ReconcileAPIRead
from ..reconcile import episode_scope, move_as_shown, preview_move
from ...models.media_download import EpisodeDownloadAPICreate
from ...models.operations import EpisodeMetadataOperationAccepted, MediaDownloadOperationAccepted
from ..media_downloads.service import create_episode_download
from backend.app import db_session
from backend.db.models import Episode
from backend.services.episode_download_delay import episode_download_delay_ready_at
from task_manager.scheduler.types import OperationSource
from task_manager.tasks.media_download_operations import (
    create_media_download_operation,
    dispatch_queued_media_download_operations,
)
from backend.security.access import Area, Level
from backend.types.download_profile_types import EpisodeTagKey
from backend.security.deps import requires
from backend.db.core import run_write_transaction
from backend.services.episode_types import change_episode_type, episode_types, preview_episode_type
from backend.services.episode_chapters import episode_chapters, preview_chapter_files, set_episode_chapters

router = APIRouter(prefix="/episodes", tags=["Episodes"])


@router.post(
    "/{episode_slug}/downloads",
    dependencies=[requires(Area.MANAGED_DOWNLOADS, Level.MANAGE)],
    response_model=MediaDownloadOperationAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def episode_download_create(episode_slug: str, body: EpisodeDownloadAPICreate):
    """Start now or schedule an episode download through the canonical operation path."""
    def work(s):
        download = create_episode_download(s, episode_slug, body)
        scheduled_ready_at = None
        if body.schedule_for_delay:
            episode = download.media
            if not isinstance(episode, Episode):
                raise RuntimeError("Episode download does not reference an episode")
            scheduled_ready_at = episode_download_delay_ready_at(episode)
        operation = create_media_download_operation(
            s,
            download,
            source=(
                OperationSource.SYSTEM
                if body.schedule_for_delay
                else OperationSource.UI
            ),
            not_before=scheduled_ready_at,
        )
        dispatch_queued_media_download_operations(s)
        result = {
            "queued": True,
            "operation_id": operation.id,
            "media_download_id": download.id,
        }
        return result

    return run_write_transaction(work)


@router.get("/as-view/by-collection-slug/{collection_slug}/page", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=EpisodeAPIReadViewPage)
def episode_views_by_collection_page(
        collection_slug: str,
        cursor: str | None = Query(default=None, max_length=2048),
        limit: int = Query(default=25, ge=1, le=100),
        season_id: int | None = Query(default=None, ge=1),
        episode_type: list[EpisodeTagKey] = Query(default_factory=list, max_length=20),
        hide_locked: bool = Query(default=False),
        search: str = Query(default="", max_length=200),
):
    """Return one compact episode page for a collection grid or browser cache preview.

    Repeat ``episode_type`` to list only episodes with those tags, such as ``short``; without it, every episode.
    ``hide_locked`` leaves out the episodes that need an access VODLoft does not have, such as a channel membership.
    ``search`` lists only the episodes whose title has every one of its words.
    """
    with db_session() as s:
        return get_episode_views_by_collection_page(
            s,
            collection_slug,
            cursor=cursor,
            limit=limit,
            season_id=season_id,
            episode_types=episode_type,
            hide_locked=hide_locked,
            search=search,
        )


@router.get("/as-view/recently-indexed", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=list[EpisodeIndexedActivityAPIRead])
def recently_indexed_episode_views(
        limit: int = Query(default=7, ge=1, le=50),
):
    """Return the most recently indexed episodes for activity surfaces."""
    with db_session() as s:
        return get_recently_indexed_episodes(s, limit=limit)


@router.post(
    "/{episode_slug}/refresh-metadata",
    dependencies=[requires(Area.LIBRARY, Level.MANAGE)],
    response_model=EpisodeMetadataOperationAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def episode_metadata_refresh(episode_slug: str, body: MetadataRefreshAPIRequest):
    """Queue an immediate metadata refresh for one episode, which writes what it finds into its files when asked."""
    def work(s):
        return request_episode_metadata_refresh(s, episode_slug, body)

    return run_write_transaction(work)


@router.get(
    "/{episode_slug}/same-video", dependencies=[requires(Area.LIBRARY, Level.VIEW)],
    response_model=list[SameVideoEpisodeAPIRead],
)
def episode_same_video_get(episode_slug: str):
    """Every episode of the episode's video in its collection, each in a season of its own with its own files."""
    with db_session() as s:
        try:
            return same_video_episodes(s, episode_slug)
        finally:
            s.rollback()


@router.get(
    "/{episode_slug}/chapters", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=EpisodeChaptersAPIRead,
)
def episode_chapters_get(episode_slug: str):
    """The episode's chapters, the ones set by hand or its Site's, with its Site's beside them."""
    with db_session() as s:
        try:
            return episode_chapters(s, episode_slug)
        finally:
            s.rollback()


@router.post(
    "/{episode_slug}/chapters/preview", dependencies=[requires(Area.LIBRARY, Level.MANAGE)],
    response_model=ChapterFilesPreviewAPIRead,
)
def episode_chapters_preview(episode_slug: str, body: EpisodeChaptersAPIUpdate):
    """What saving these chapters does to the video's downloaded files. Changes nothing."""
    with db_session() as s:
        try:
            return preview_chapter_files(s, episode_slug, body.chapter_list())
        finally:
            s.rollback()


@router.put(
    "/{episode_slug}/chapters", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=EpisodeChaptersAPIRead,
)
def episode_chapters_put(episode_slug: str, body: EpisodeChaptersAPIUpdate):
    """Set the episode's chapters by hand, or give it its Site's again, and write them into its downloaded files."""
    run_write_transaction(lambda w: set_episode_chapters(w, episode_slug, body.chapter_list()), concurrent=True)
    with db_session() as s:
        try:
            return episode_chapters(s, episode_slug)
        finally:
            s.rollback()


@router.get(
    "/{episode_slug}/type", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=EpisodeTypesAPIRead,
)
def episode_type_get(episode_slug: str):
    """The type of the episode, and the types it can be given."""
    with db_session() as s:
        try:
            return EpisodeTypesAPIRead.model_validate(episode_types(s, episode_slug))
        finally:
            s.rollback()


@router.get(
    "/{episode_slug}/type/preview", dependencies=[requires(Area.LIBRARY, Level.MANAGE)],
    response_model=EpisodeTypePreviewAPIRead,
)
def episode_type_preview(episode_slug: str, tag: str = Query(pattern=r"^[a-z][a-z-]*$", max_length=40)):
    """What giving the episode, and the other episodes of its video, this type does. Changes nothing."""
    with db_session() as s:
        try:
            return EpisodeTypePreviewAPIRead.model_validate(preview_episode_type(s, episode_slug, tag))
        finally:
            s.rollback()


@router.put(
    "/{episode_slug}/type", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=EpisodeTypesAPIRead,
)
def episode_type_put(episode_slug: str, body: EpisodeTypeAPIUpdate):
    """Give the episode, and the other episodes of its video, this type by hand, or its Site's again, then move their
    files to their new names. Refused when it would now do something else than the preview the user agreed to
    showed."""
    run_write_transaction(lambda w: change_episode_type(w, episode_slug, body.tag, fingerprint=body.fingerprint))
    with db_session() as s:
        try:
            return EpisodeTypesAPIRead.model_validate(episode_types(s, episode_slug))
        finally:
            s.rollback()


@router.get(
    "/{episode_slug}/season-place", dependencies=[requires(Area.LIBRARY, Level.VIEW)],
    response_model=EpisodeSeasonPlaceAPIRead,
)
def episode_season_place_get(episode_slug: str):
    """Whether the episode belongs in another season now that its collection's playlists changed."""
    with db_session() as s:
        try:
            return episode_season_place(s, episode_slug)
        finally:
            s.rollback()


@router.post(
    "/{episode_slug}/reconcile/preview", dependencies=[requires(Area.LIBRARY, Level.MANAGE)],
    response_model=MovePreviewAPIRead,
)
def episode_reconcile_preview(episode_slug: str):
    """What moving the episode to the season its collection's lists put it in now does. Changes nothing."""
    with db_session() as s:
        return preview_move(s, episode_scope(episode_slug))


@router.post(
    "/{episode_slug}/reconcile", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=ReconcileAPIRead,
)
def episode_reconcile(episode_slug: str, body: ReconcileAPIIn):
    """Move the episode, with its files, to the season it belongs in now."""
    return move_as_shown(episode_scope(episode_slug), body)


@router.get("/{episode_slug}", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=EpisodeAPIRead)
def episode_detail(episode_slug: str):
    with db_session() as s:
        return get_episode(s, episode_slug)


