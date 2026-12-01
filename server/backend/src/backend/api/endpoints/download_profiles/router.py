from fastapi import APIRouter, HTTPException, Query, Request, status

from .service import *
from .as_view import download_profile_view_router
from .bulk import change_download_profiles, delete_download_profiles, summarize_download_profiles
from ...models.profile_bulk import (
    BulkChangeIn, BulkResultRead, BulkSelectionIn, BulkSummaryRead, DownloadProfileBulkChangesIn,
)
from ...models.download_profile import *
from backend.app import db_session
from backend.services.example_episodes import example_session
from backend.security.access import Area, Level
from backend.security import deps
from backend.security.deps import may_delete_files, requires, requires_any
from backend.services.episode_filters import EpisodeSelection
from backend.services.out_of_scope_downloads import (
    download_profile_statistics, get_profile, newly_out_of_scope, out_of_scope_page, picked_out_of_scope,
    request_out_of_scope_delete,
)
from backend.api.models.operations import DownloadProfileDeleteOutOfScopeOperationAccepted
from backend.db.models import Collection
from backend.api.models.source import (
    DownloadOptionsAPIRead, DownloadProfileDefaultsAPIRead, SiteOptionsAPIRead, UpgradeChecksAPIRead,
)
from backend.services.site_settings import download_profile_defaults, offered_settings, profile_seasons
from config.settings.site_settings import SiteSettingGroup
from backend.services.sites import collection_site
from sources import get_source
from backend.db.core import run_write_transaction

router = APIRouter(prefix="/download-profiles", tags=["Download Profiles"])

# Mount sub-routers
router.include_router(download_profile_view_router)


@router.get("", dependencies=[requires_any((Area.DOWNLOAD_PROFILES, Level.VIEW), (Area.ADD_MEDIA, Level.VIEW), (Area.LIBRARY, Level.MANAGE))], response_model=list[DownloadProfileAPIRead])
def download_profiles_list():
    """
    List all download profiles.
    """
    with db_session() as s:
        return get_download_profiles_list(s)


@router.get("/by-collection-slug/{collection_slug}", dependencies=[requires_any((Area.DOWNLOAD_PROFILES, Level.VIEW), (Area.ADD_MEDIA, Level.VIEW), (Area.LIBRARY, Level.MANAGE))], response_model=list[DownloadProfileAPIRead])
def download_profiles_by_collection_slug_list(collection_slug: str):
    """
    List all download profiles in any collection.
    """
    with db_session() as s:
        return get_download_profiles_list(s, collection_slug)


@router.post("/bulk/summary", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.MANAGE)], response_model=BulkSummaryRead)
def download_profiles_bulk_summary(body: BulkSelectionIn):
    """What the chosen profiles are set to now, for the bulk edit's Change settings."""
    with db_session() as s:
        return summarize_download_profiles(s, body)


@router.post("/bulk/change", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.MANAGE)], response_model=BulkResultRead)
def download_profiles_bulk_change(body: BulkChangeIn[DownloadProfileBulkChangesIn]):
    """Give the chosen profiles the same settings; a setting their Site doesn't have is left alone."""
    return run_write_transaction(lambda s: change_download_profiles(s, body))


@router.post("/bulk/delete", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.MANAGE)], response_model=BulkResultRead)
def download_profiles_bulk_delete(body: BulkSelectionIn):
    """Delete the chosen profiles."""
    return run_write_transaction(lambda s: delete_download_profiles(s, body))


@router.post("/which-episodes", dependencies=[requires_any((Area.DOWNLOAD_PROFILES, Level.VIEW), (Area.ADD_MEDIA, Level.VIEW))], response_model=WhichEpisodesAPIRead)
def download_profiles_which_episodes(body: WhichEpisodesAPIRequest, request: Request):
    """How many of the Collection's indexed episodes each Which episodes line leaves out, and optionally which."""
    if body.example_collection is not None:
        if not deps.request_access(request).allows_link(body.example_collection.source_key, body.example_collection.sharing_url):
            raise HTTPException(status_code=404, detail="Site not found")
        try:
            with example_session(body.example_collection.example()) as (s, collection, _examples):
                return count_which_episodes(s, collection, body)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Could not look up the newest episodes: {exc}") from exc
    with db_session() as s:
        collection = s.get(Collection, body.collection_id)
        if collection is None or not deps.request_access(request).allows_site(collection.site_key):
            raise HTTPException(status_code=404, detail="Collection not found")
        return count_which_episodes(s, collection, body)


@router.get("/skipped-by-filter/{collection_id}", dependencies=[requires_any((Area.DOWNLOAD_PROFILES, Level.VIEW), (Area.LIBRARY, Level.VIEW))], response_model=list[SkippedByFilterAPIRead])
def download_profiles_skipped_by_filter(collection_id: int, request: Request):
    """Episodes of the Collection that a Download Profile's own rules leave out, with the rule."""
    with db_session() as s:
        collection = s.get(Collection, collection_id)
        if collection is None or not deps.request_access(request).allows_site(collection.site_key):
            raise HTTPException(status_code=404, detail="Collection not found")
        return skipped_by_filter(s, collection_id)


@router.get("/waiting-for-countdown/{collection_id}", dependencies=[requires_any((Area.DOWNLOAD_PROFILES, Level.VIEW), (Area.LIBRARY, Level.VIEW))], response_model=list[WaitingForCountdownAPIRead])
def download_profiles_waiting_for_countdown(collection_id: int, request: Request):
    """Episodes of the Collection that a Download Profile downloads once their countdown is gone."""
    with db_session() as s:
        collection = s.get(Collection, collection_id)
        if collection is None or not deps.request_access(request).allows_site(collection.site_key):
            raise HTTPException(status_code=404, detail="Collection not found")
        return waiting_for_countdown(s, collection_id)


@router.get("/site-options/{collection_id}", dependencies=[requires_any((Area.DOWNLOAD_PROFILES, Level.VIEW), (Area.ADD_MEDIA, Level.VIEW))], response_model=SiteOptionsAPIRead)
def download_profiles_site_options(collection_id: int, request: Request):
    """Choices only some sites offer, such as YouTube's auto-generated subtitles, for a saved Collection."""
    with db_session() as s:
        collection = s.get(Collection, collection_id)
        if collection is None or not deps.request_access(request).allows_site(collection.site_key):
            raise HTTPException(status_code=404, detail="Collection not found")
        site = collection_site(collection)
        return SiteOptionsAPIRead(
            settings=offered_settings(site, SiteSettingGroup.DOWNLOAD_PROFILE),
            profile_defaults=DownloadProfileDefaultsAPIRead.model_validate(download_profile_defaults(site)),
            profile_seasons=profile_seasons(site, get_source(collection.source_key)),
            upgrade_checks=UpgradeChecksAPIRead.model_validate(site.upgrade_checks),
            site_key=site.key, site_name=site.name, stream_methods=site.stream_methods,
            stream_video_heights=site.stream_video_heights, stream_file_height=site.stream_file_height,
            stream_proxy_choice=site.stream_proxy_choice,
            video_output_help=site.video_output_help,
            downloads=DownloadOptionsAPIRead.model_validate(site.downloads),
        )


@router.get("/{download_profile_id}/statistics", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.VIEW)], response_model=DownloadProfileStatisticsAPIRead)
def download_profile_statistics_read(download_profile_id: int):
    """What the profile's page counts: its downloads, and which of them its filters leave out."""
    with db_session() as s:
        return DownloadProfileStatisticsAPIRead.model_validate(download_profile_statistics(s, get_profile(s, download_profile_id)))


@router.get("/{download_profile_id}/out-of-scope-downloads", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.VIEW)], response_model=OutOfScopePageAPIRead)
def download_profile_out_of_scope_downloads(
        download_profile_id: int, offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200),
):
    """A page of the profile's downloads that its filters leave out, newest first. Downloads made by hand are not the profile's."""
    with db_session() as s:
        return OutOfScopePageAPIRead.model_validate(out_of_scope_page(s, get_profile(s, download_profile_id), offset, limit))


@router.post("/{download_profile_id}/out-of-scope-downloads/preview", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.MANAGE)], response_model=OutOfScopePreviewAPIRead)
def download_profile_out_of_scope_preview(
        download_profile_id: int, body: OutOfScopePreviewAPIRequest,
        offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200),
):
    """The profile's downloads that the edit form's filters would newly leave out once saved."""
    with db_session() as s:
        profile = get_profile(s, download_profile_id)
        selection = EpisodeSelection(
            collection=profile.collection, download_with_countdown=body.download_with_countdown, filters=body.filters,
        )
        return OutOfScopePreviewAPIRead.model_validate(newly_out_of_scope(s, profile, selection, offset, limit))


@router.post("/{download_profile_id}/out-of-scope-downloads/delete", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.MANAGE), requires(Area.MANAGED_DOWNLOADS, Level.MANAGE), may_delete_files()], response_model=DownloadProfileDeleteOutOfScopeOperationAccepted, status_code=status.HTTP_202_ACCEPTED)
def download_profile_delete_out_of_scope_downloads(download_profile_id: int, body: OutOfScopeDeleteAPIRequest):
    """Delete the picked downloads and their files in the background, if the profile still leaves them out."""
    with db_session() as s:
        ids = picked_out_of_scope(
            s, download_profile_id, not_kept=body.not_kept, kept=body.kept, include=body.include, exclude=body.exclude,
        )
    return run_write_transaction(lambda s: request_out_of_scope_delete(s, download_profile_id, ids))


@router.get("/{download_profile_id}", dependencies=[requires_any((Area.DOWNLOAD_PROFILES, Level.VIEW), (Area.ADD_MEDIA, Level.VIEW), (Area.LIBRARY, Level.MANAGE))], response_model=DownloadProfileAPIRead)
def download_profile_detail(download_profile_id: int):
    """
    Retrieve a single download profile.
    """
    with db_session() as s:
        return get_download_profile(s, download_profile_id)


@router.post("", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.MANAGE)], response_model=DownloadProfileAPIRead, status_code=status.HTTP_201_CREATED)
def download_profiles_create(body: DownloadProfileAPICreate):
    """
    Create a new download profile.

    Creates a profile defining which episodes of a collection to download automatically.
    Returns the created profile with tracking information.
    """
    def work(s):
        return create_download_profile(s, body)

    return run_write_transaction(work)


@router.patch("/{download_profile_id}", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.MANAGE)], response_model=DownloadProfileAPIRead)
def download_profiles_update(download_profile_id: int, body: DownloadProfileAPIUpdate):
    """
    Update an existing download profile.
    """
    def work(s):
        return update_download_profile(s, download_profile_id, body)

    return run_write_transaction(work)


@router.delete("/{download_profile_id}", dependencies=[requires(Area.DOWNLOAD_PROFILES, Level.MANAGE)], response_model=DownloadProfileAPIRead)
def download_profiles_delete(download_profile_id: int):
    """
    Delete a download profile.

    Permanently removes the specified profile configuration.
    Returns the deleted profile's information for confirmation.
    """
    def work(s):
        return delete_download_profile(s, download_profile_id)

    return run_write_transaction(work)
