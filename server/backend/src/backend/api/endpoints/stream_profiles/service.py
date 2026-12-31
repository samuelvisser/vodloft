from __future__ import annotations
from backend.security.access import Access
from backend.services.stream_profile_owners import check_owner, owned_by

from typing import Optional, TypeVar

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, with_polymorphic
from fastapi import HTTPException

from backend.api.models.stream_profile import StreamAccessRead, StreamProfileAPIRead, StreamProfileSignInRead
from backend.db.model_mapping import create_database_fields, update_database_fields
from backend.api.endpoints.sources.service import site_options_read
from backend.api.models.source import EpisodeTagAPIRead, SiteAPIRead
from backend.api.models.stream_profile_site import (
    StreamProfileSiteOptionsRead, StreamSettingsLayoutRead, StreamSiteChoicesRead, StreamSiteOptionsRead,
    StreamSiteSettingsRead,
)
from backend.db.models import (
    Collection, Episode, IptvStreamProfile, RssStreamProfile, Site, StreamProfileBase, StreamProfileSite,
    WebdavStreamProfile,
)
from backend.services.errors import ServiceError
from backend.types.collection_contracts import collection_contract
from backend.types.collection_types import CollectionType
from backend.types.stream_profile_types import StreamProfileScope, StreamProfileType
from backend.services.stream_tokens import stream_token_holder
from backend.services.sites import collection_sites, collection_words, episode_tags_named, preferred_sources
from backend.services.stream_filters import set_stream_filters
from backend.services.stream_profile_scope import covers_collection, profile_sites, scope_collections, scope_sites
from backend.services.stream_profile_sites import (
    cannot_stream_note, new_site_settings, profile_site_settings, set_profile_sites, settings_layout, site_choices,
)
from backend.utils.helpers import generate_stream_profile_password, generate_stream_profile_token
from backend.services.stream_episodes import keeps_live_episode_handoff
from sources import Source, UnknownSourceError, all_sources, get_source, source_site

Profile = TypeVar("Profile", bound=StreamProfileBase)

_MODELS: dict[StreamProfileType, type[StreamProfileBase]] = {
    StreamProfileType.RSS: RssStreamProfile,
    StreamProfileType.IPTV: IptvStreamProfile,
    StreamProfileType.WEBDAV: WebdavStreamProfile,
}


def get_stream_profiles_list(s: Session, access: Access, collection_slug: Optional[str] = None) -> list[StreamProfileAPIRead]:
    """The stream profiles the user may see; with ``collection_slug``, those that cover that collection, also with
    other collections."""
    SP = with_polymorphic(StreamProfileBase, "*")
    items = owned_by(s.query(SP), SP.owner_user_id, access).order_by(SP.id.asc()).all()
    if collection_slug is not None:
        collection = s.query(Collection).filter_by(slug=collection_slug).one_or_none()
        items = [item for item in items if collection is not None and covers_collection(item, collection)]
    return [StreamProfileAPIRead.model_validate(it) for it in items]


def get_stream_profile(s: Session, access: Access, stream_profile_id: int) -> StreamProfileAPIRead:
    SP = with_polymorphic(StreamProfileBase, "*")
    item: Optional[SP] = (
        s.query(SP)
        .filter_by(id=stream_profile_id)
        .one_or_none()
    )

    if item is None:
        raise HTTPException(status_code=404, detail="Stream profile not found")
    check_owner(item, access)

    return StreamProfileAPIRead.model_validate(item)


def title_override(title: str, collection_title: str) -> Optional[str]:
    """What a profile stores of its title: nothing when it is the collection's own."""
    normalized = title.strip()
    return None if normalized == collection_title else normalized


def get_stream_access(s: Session, access: Access) -> StreamAccessRead:
    return StreamAccessRead.model_validate(stream_token_holder(s, access.user_id))


def regenerate_stream_access(s: Session, access: Access) -> StreamAccessRead:
    """Rotate the user's stream token, so the previous playlist and guide addresses stop working."""
    holder = stream_token_holder(s, access.user_id)
    holder.stream_token = generate_stream_profile_token()
    s.flush()
    return StreamAccessRead.model_validate(holder)


def regenerate_sign_in_password(s: Session, access: Access, stream_profile_id: int) -> StreamProfileSignInRead:
    """Give the profile a new password, so apps signed in with the previous one stop opening it."""
    item = owned_profile(s, access, StreamProfileBase, stream_profile_id)
    item.sign_in_password = generate_stream_profile_password()
    s.flush()
    return StreamProfileSignInRead.model_validate(item)


def owned_profile(s: Session, access: Access, model: type[Profile], stream_profile_id: int) -> Profile:
    """The stream profile of this type, when the user may change it."""
    item = s.query(model).filter_by(id=stream_profile_id).one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Stream profile not found")
    check_owner(item, access)
    return item


def site_rows(body: BaseModel) -> list[StreamProfileSite]:
    """The settings per Site that a profile's request body asks for, to save with ``set_profile_sites``."""
    return [StreamProfileSite(**site.model_dump(mode="json")) for site in body.sites]


_SCOPE_FIELDS = frozenset({"title", "sites", "scope", "collection_ids", "site_key", "filters"})


def _chosen_collections(s: Session, access: Access, ids: list[int]) -> list[Collection]:
    collections = s.query(Collection).filter(Collection.id.in_(ids)).all() if ids else []
    if len(collections) != len(set(ids)) or not all(access.allows_site(item.site_key) for item in collections):
        raise ServiceError("Collection not found", field="collectionIds", status_code=404)
    return collections


def _apply_scope(s: Session, access: Access, item: StreamProfileBase, body: BaseModel) -> None:
    """Give the profile the body's scope, title, filters and settings per Site, each Site checked against what it
    offers. Nothing is flushed on the way: a new profile is not complete yet."""
    scope = StreamProfileScope(body.scope)
    item.scope = scope.value
    collections = _chosen_collections(s, access, body.collection_ids)
    item.collection = collections[0] if scope is StreamProfileScope.COLLECTION else None
    item.chosen_collections = collections if scope is StreamProfileScope.COLLECTIONS else []
    item.site_key = None
    if scope is StreamProfileScope.SITE:
        if s.get(Site, body.site_key) is None or not access.allows_site(body.site_key):
            raise ServiceError("VODLoft has no such Site", field="siteKey", status_code=404)
        item.site_key = body.site_key
    item.title = title_override(body.title, item.collection.title) if item.collection is not None else body.title
    set_stream_filters(item, body.filters)
    set_profile_sites(item, profile_sites(item), site_rows(body), allows_site=access.allows_site)


def new_profile(
        s: Session, access: Access, model: type[Profile], body: BaseModel, *,
        exclude_fields: frozenset[str] = frozenset(),
) -> Profile:
    """A new stream profile of this type for the body's collections, with a token of its own, owned by the user."""
    item = create_database_fields(model, body, exclude_fields={*_SCOPE_FIELDS, *exclude_fields})
    item.token = generate_stream_profile_token()
    item.owner_user_id = access.user_id
    s.add(item)
    with s.no_autoflush:
        _apply_scope(s, access, item, body)
    return item


def change_profile(
        s: Session, item: StreamProfileBase, body: BaseModel, access: Access, *,
        exclude_fields: frozenset[str] = frozenset(),
) -> None:
    """Give a stream profile the body's settings, as its edit page saves them."""
    update_database_fields(item, body, exclude_fields={*_SCOPE_FIELDS, *exclude_fields})
    with s.no_autoflush:
        _apply_scope(s, access, item, body)
    if not keeps_live_episode_handoff(item):
        item.live_episode_handoff_ids = []


def scope_site_choices(s: Session, access: Access) -> list[SiteAPIRead]:
    """The Sites a stream profile can cover every episode of: those the library has episodes from that the user may
    use."""
    sites = s.scalars(
        select(Site)
        .where(Site.key.in_(select(Episode.site_key).where(Episode.site_key.is_not(None)).distinct()))
        .order_by(func.lower(Site.name))
    )
    return [SiteAPIRead.model_validate(site) for site in sites if access.allows_site(site.key)]


def _site_source(source_key: Optional[str]) -> Source:
    try:
        return get_source(source_key) if source_key else all_sources()[0]
    except UnknownSourceError:
        return all_sources()[0]


def stream_site_options(
        s: Session, access: Access, profile_type: StreamProfileType, *, scope: StreamProfileScope = StreamProfileScope.COLLECTION,
        collection_ids: Optional[list[int]] = None, site_key: Optional[str] = None, source_key: Optional[str] = None,
        url: Optional[str] = None, collection_type: Optional[str] = None, profile_id: Optional[int] = None,
) -> StreamProfileSiteOptionsRead:
    """What a stream profile form of this type shows for the Sites the scope covers, or of the link a collection that
    is not saved yet is added from: each Site's choices, where each setting goes, and what a Site without settings of
    the profile's own starts with."""
    model = _MODELS.get(profile_type)
    if model is None:
        raise HTTPException(status_code=422, detail="Choose RSS, IPTV or WebDAV")
    profile = owned_profile(s, access, model, profile_id) if profile_id is not None else None
    words = None
    if source_key and url:
        try:
            sites = [source_site(url, source_key)]
            source = get_source(source_key)
        except UnknownSourceError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        words = collection_contract(CollectionType(collection_type)).words_for(sites[0].audio_only) if collection_type else None
    else:
        try:
            chosen = _chosen_collections(s, access, collection_ids or [])
        except ServiceError as exc:
            raise HTTPException(status_code=404, detail="Collection not found") from exc
        if scope in (StreamProfileScope.COLLECTION, StreamProfileScope.COLLECTIONS) and not chosen:
            raise HTTPException(status_code=422, detail="Choose a collection, or the link of one")
        if scope is StreamProfileScope.SITE and not site_key:
            raise HTTPException(status_code=422, detail="Choose a Site")
        collections = scope_collections(
            s, scope, access, collection=chosen[0] if chosen else None, chosen=chosen, site_key=site_key,
        )
        sites = [site for site in scope_sites(scope, collections, site_key) if access.allows_site(site.key)]
        if scope is StreamProfileScope.COLLECTION:
            words = collection_words(chosen[0])
        # Each Site as the Source of the first collection with its episodes reads it, or the one the user asks first.
        source_keys = preferred_sources(s)
        for collection in reversed(collections):
            for site in collection_sites(collection):
                source_keys[site.key] = collection.source_key
        source = None

    def site_read(site):
        defaults = profile_site_settings(profile, site) if profile is not None else new_site_settings(site, model)
        tags = episode_tags_named(site.episode_tags, words) if words is not None else site.episode_tags
        return StreamSiteOptionsRead(
            **site_options_read(site, source or _site_source(source_keys.get(site.key))).model_dump(),
            site_icon=site.icon, site_initials=site.initials,
            choices=StreamSiteChoicesRead.model_validate(site_choices(site, model)),
            episode_tags=[EpisodeTagAPIRead.model_validate(tag) for tag in tags],
            defaults=StreamSiteSettingsRead.model_validate(defaults),
        )

    return StreamProfileSiteOptionsRead(
        sites=[site_read(site) for site in sites],
        layout=StreamSettingsLayoutRead.model_validate(
            settings_layout({site.key: site_choices(site, model) for site in sites}),
        ),
        note=cannot_stream_note(sites, model),
    )
