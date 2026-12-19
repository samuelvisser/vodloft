from fastapi import APIRouter, HTTPException, Request

from .service import *
from .as_view import stream_profile_view_router
from .bulk import change_stream_profiles, delete_stream_profiles, summarize_stream_profiles
from ...models.profile_bulk import (
    BulkChangeIn, BulkResultRead, BulkSelectionIn, BulkSummaryRead, StreamProfileBulkChangesIn,
)
from backend.db.core import run_write_transaction
from ...models.stream_profile import *
from backend.app import db_session
from backend.security.access import Access, Area, Level
from backend.security import deps
from backend.security.deps import requires, requires_any, signed_in
from backend.api.endpoints.sources.service import site_options_read
from backend.api.models.source import SiteOptionsAPIRead
from backend.db.models import Collection
from backend.services.sites import collection_stream_site
from sources import get_source

router = APIRouter(prefix="/stream-profiles", tags=["Stream Profiles (base)"])

# Mount sub-routers
router.include_router(stream_profile_view_router)


@router.get("", dependencies=[requires_any((Area.STREAM_PROFILES, Level.VIEW), (Area.LIBRARY, Level.MANAGE))], response_model=list[StreamProfileAPIRead])
def stream_profiles_list(access: Access = signed_in()):
    """
    List all stream profiles (any type).
    """
    with db_session() as s:
        return get_stream_profiles_list(s, access)


@router.get("/by-collection-slug/{collection_slug}", dependencies=[requires_any((Area.STREAM_PROFILES, Level.VIEW), (Area.LIBRARY, Level.MANAGE))], response_model=list[StreamProfileAPIRead])
def stream_profiles_by_collection_slug_list(collection_slug: str, access: Access = signed_in()):
    """
    List all download profiles in any collection.
    """
    with db_session() as s:
        return get_stream_profiles_list(s, access, collection_slug)

@router.get("/site-options/{collection_id}", dependencies=[requires_any((Area.STREAM_PROFILES, Level.VIEW), (Area.LIBRARY, Level.MANAGE))], response_model=SiteOptionsAPIRead)
def stream_profiles_site_options(collection_id: int, request: Request):
    """What the Site a saved Collection's stream profiles stream from offers. A collection with links of several Sites
    streams from the first of them that streams, such as YouTube."""
    with db_session() as s:
        collection = s.get(Collection, collection_id)
        if collection is None or not deps.request_access(request).allows_site(collection.site_key):
            raise HTTPException(status_code=404, detail="Collection not found")
        return site_options_read(collection_stream_site(collection), get_source(collection.source_key))


@router.get("/stream-access", dependencies=[requires(Area.STREAM_PROFILES, Level.VIEW)], response_model=StreamAccessRead)
def stream_access(access: Access = signed_in()):
    """The addresses of the playlist and guide with all of the user's channels."""
    with db_session() as s:
        return get_stream_access(s, access)


@router.post("/stream-access/regenerate", dependencies=[requires(Area.STREAM_PROFILES, Level.VIEW)], response_model=StreamAccessRead)
def stream_access_regenerate(access: Access = signed_in()):
    """Give the user's playlist and guide new addresses, so a leaked one stops working."""
    return run_write_transaction(lambda s: regenerate_stream_access(s, access))


@router.post("/bulk/summary", dependencies=[requires(Area.STREAM_PROFILES, Level.VIEW)], response_model=BulkSummaryRead)
def stream_profiles_bulk_summary(body: BulkSelectionIn, access: Access = signed_in()):
    """What the chosen profiles are set to now, for the bulk edit's Change settings."""
    with db_session() as s:
        return summarize_stream_profiles(s, access, body)


@router.post("/bulk/change", dependencies=[requires(Area.STREAM_PROFILES, Level.VIEW)], response_model=BulkResultRead)
def stream_profiles_bulk_change(body: BulkChangeIn[StreamProfileBulkChangesIn], access: Access = signed_in()):
    """Give the chosen profiles the same settings; a setting a feed doesn't have is left alone."""
    return run_write_transaction(lambda s: change_stream_profiles(s, access, body))


@router.post("/bulk/delete", dependencies=[requires(Area.STREAM_PROFILES, Level.VIEW)], response_model=BulkResultRead)
def stream_profiles_bulk_delete(body: BulkSelectionIn, access: Access = signed_in()):
    """Delete the chosen profiles."""
    return run_write_transaction(lambda s: delete_stream_profiles(s, access, body))


@router.get("/{stream_profile_id}", dependencies=[requires_any((Area.STREAM_PROFILES, Level.VIEW), (Area.LIBRARY, Level.MANAGE))], response_model=StreamProfileAPIRead)
def stream_profile_detail(stream_profile_id: int, access: Access = signed_in()):
    """
    Retrieve a single stream profile by its base id.
    """
    with db_session() as s:
        return get_stream_profile(s, access, stream_profile_id)
