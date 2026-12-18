from fastapi import APIRouter, Query, status

from .service import *
from ...models.episode import *
from ...models.collection import MetadataRefreshAPIRequest
from ...models.reconcile import MovePreviewAPIRead, ReconcileAPIIn, ReconcileAPIRead
from ..reconcile import episode_scope, move_as_shown, preview_move
from ...models.media_download import EpisodeDownloadAPICreate
from ...models.operations import EpisodeMetadataOperationAccepted, MediaDownloadOperationAccepted, TaskOperationAccepted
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


@router.get("/by-collection-slug/{collection_slug}", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=list[EpisodeAPIRead])
def episodes_by_collection_list(collection_slug: str, limit: int | None = None):
    """List complete episode records for callers that need episode detail fields."""
    with db_session() as s:
        return get_episodes_by_collection_list(s, collection_slug, limit)


@router.get("/as-view/by-collection-slug/{collection_slug}", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=list[EpisodeAPIReadView])
def episode_views_by_collection_list(collection_slug: str, limit: int | None = None):
    """List compact episode fields."""
    with db_session() as s:
        return get_episode_views_by_collection_list(s, collection_slug, limit)


@router.get("/as-view/by-collection-slug/{collection_slug}/page", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=EpisodeAPIReadViewPage)
def episode_views_by_collection_page(
        collection_slug: str,
        cursor: str | None = Query(default=None, max_length=2048),
        limit: int = Query(default=25, ge=1, le=100),
        season_id: int | None = Query(default=None, ge=1),
        episode_type: list[EpisodeTagKey] = Query(default_factory=list, max_length=20),
        hide_locked: bool = Query(default=False),
):
    """Return one compact episode page for a collection grid or browser cache preview.

    Repeat ``episode_type`` to list only episodes with those tags, such as ``short``; without it, every episode.
    ``hide_locked`` leaves out the episodes that need an access VODLoft does not have, such as a channel membership.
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
        )


@router.get("/as-view/recently-indexed", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=list[EpisodeIndexedActivityAPIRead])
def recently_indexed_episode_views(
        limit: int = Query(default=7, ge=1, le=50),
):
    """Return the most recently indexed episodes for activity surfaces."""
    with db_session() as s:
        return get_recently_indexed_episodes(s, limit=limit)


@router.post("", dependencies=[requires(Area.ADD_MEDIA, Level.VIEW)], response_model=EpisodeAPIRead, status_code=status.HTTP_201_CREATED)
def episode_create(body: EpisodeAPICreate):
    """
    Create a new episode for a collection.

    Creates a new episode with the provided metadata and associates it with a collection.
    Returns the created episode with a generated slug identifier.
    """
    def work(s):
        return create_episode(s, body)

    return run_write_transaction(work)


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


@router.patch("/{episode_slug}", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=EpisodeAPIRead)
def episode_update(episode_slug: str, body: EpisodeAPIUpdate):
    def work(s):
        return update_episode(s, episode_slug, body)

    return run_write_transaction(work)


@router.delete("/{episode_slug}", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=EpisodeAPIRead)
def episode_delete(episode_slug: str):
    def work(s):
        return delete_episode(s, episode_slug)

    return run_write_transaction(work)
