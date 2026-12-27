from typing import Optional

from fastapi import APIRouter, Query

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
from backend.security.deps import requires, requires_any, signed_in
from backend.api.models.source import SiteAPIRead
from backend.api.models.stream_profile_site import StreamProfileSiteOptionsRead
from backend.types.collection_types import CollectionType
from backend.types.stream_profile_types import StreamProfileScope, StreamProfileType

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
    """The stream profiles that cover a collection, also with other collections."""
    with db_session() as s:
        return get_stream_profiles_list(s, access, collection_slug)

@router.get("/site-options", dependencies=[requires_any((Area.STREAM_PROFILES, Level.VIEW), (Area.LIBRARY, Level.MANAGE))], response_model=StreamProfileSiteOptionsRead)
def stream_profiles_site_options(
    profile_type: StreamProfileType = Query(alias="type"),
    scope: StreamProfileScope = Query(default=StreamProfileScope.COLLECTION),
    collection_ids: list[int] = Query(default_factory=list, alias="collectionIds"),
    site_key: Optional[str] = Query(default=None, alias="siteKey"),
    source_key: Optional[str] = Query(default=None, alias="sourceKey"),
    url: Optional[str] = Query(default=None, max_length=2048),
    collection_type: Optional[CollectionType] = Query(default=None, alias="collectionType"),
    profile_id: Optional[int] = Query(default=None, alias="profileId"),
    access: Access = signed_in(),
):
    """What a stream profile form shows for each Site its scope covers, or of the link a new collection is added
    from: such as streaming YouTube's episodes and serving Vimeo's from their downloads."""
    with db_session() as s:
        return stream_site_options(
            s, access, profile_type, scope=scope, collection_ids=collection_ids, site_key=site_key,
            source_key=source_key, url=url, collection_type=collection_type.value if collection_type else None,
            profile_id=profile_id,
        )


@router.get(
    "/scope-sites", dependencies=[requires_any((Area.STREAM_PROFILES, Level.VIEW), (Area.LIBRARY, Level.MANAGE))],
    response_model=list[SiteAPIRead],
)
def stream_profiles_scope_sites(access: Access = signed_in()):
    """The Sites a stream profile can cover every episode of."""
    with db_session() as s:
        return scope_site_choices(s, access)


@router.get("/stream-access", dependencies=[requires(Area.STREAM_PROFILES, Level.VIEW)], response_model=StreamAccessRead)
def stream_access(access: Access = signed_in()):
    """The addresses of the playlist and guide with all of the user's channels."""
    with db_session() as s:
        return get_stream_access(s, access)


@router.post("/stream-access/regenerate", dependencies=[requires(Area.STREAM_PROFILES, Level.VIEW)], response_model=StreamAccessRead)
def stream_access_regenerate(access: Access = signed_in()):
    """Give the user's playlist and guide new addresses, so a leaked one stops working."""
    return run_write_transaction(lambda s: regenerate_stream_access(s, access))


@router.post("/{stream_profile_id}/regenerate-password", dependencies=[requires(Area.STREAM_PROFILES, Level.VIEW)], response_model=StreamProfileSignInRead)
def stream_profile_regenerate_password(stream_profile_id: int, access: Access = signed_in()):
    """Give the profile a new sign-in password, so a leaked one stops working."""
    return run_write_transaction(lambda s: regenerate_sign_in_password(s, access, stream_profile_id))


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
