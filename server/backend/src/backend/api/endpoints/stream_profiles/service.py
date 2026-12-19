from __future__ import annotations
from backend.security.access import Access
from backend.services.stream_profile_owners import check_owner, owned_by

from typing import Optional, TypeVar

from pydantic import BaseModel
from sqlalchemy.orm import Session, with_polymorphic
from fastapi import HTTPException

from backend.api.models.stream_profile import StreamAccessRead, StreamProfileAPIRead
from backend.db.model_mapping import create_database_fields, update_database_fields
from backend.api.endpoints.sources.service import site_options_read
from backend.api.models.source import EpisodeTagAPIRead
from backend.api.models.stream_profile_site import (
    StreamProfileSiteOptionsRead, StreamSettingsLayoutRead, StreamSiteChoicesRead, StreamSiteOptionsRead,
    StreamSiteSettingsRead,
)
from backend.db.models import Collection, IptvStreamProfile, RssStreamProfile, StreamProfileBase, StreamProfileSite, WebdavStreamProfile
from backend.types.collection_contracts import collection_contract
from backend.types.collection_types import CollectionType
from backend.types.stream_profile_types import StreamProfileType
from backend.services.stream_tokens import stream_token_holder
from backend.services.sites import collection_sites, collection_words, episode_tags_named
from backend.services.stream_profile_sites import (
    cannot_stream_note, new_site_settings, profile_site_settings, set_profile_sites, settings_layout, site_choices,
)
from backend.utils.helpers import generate_stream_profile_token
from backend.services.stream_episodes import keeps_live_episode_handoff
from sources import UnknownSourceError, get_source, source_site

Profile = TypeVar("Profile", bound=StreamProfileBase)

_MODELS: dict[StreamProfileType, type[StreamProfileBase]] = {
    StreamProfileType.RSS: RssStreamProfile,
    StreamProfileType.IPTV: IptvStreamProfile,
    StreamProfileType.WEBDAV: WebdavStreamProfile,
}


def get_stream_profiles_list(s: Session, access: Access, collection_slug: Optional[str] = None) -> list[StreamProfileAPIRead]:
    SP = with_polymorphic(StreamProfileBase, "*")
    if collection_slug is not None:
        items = (
            owned_by(s.query(SP), SP.owner_user_id, access)
            .filter(
                SP.collection.has(slug=collection_slug)
            )
            .order_by(SP.id.asc())
            .all()
        )
    else:
        items = (
            owned_by(s.query(SP), SP.owner_user_id, access)
            .order_by(SP.id.asc())
            .all()
        )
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


def new_profile(
        s: Session, access: Access, model: type[Profile], body: BaseModel, *,
        exclude_fields: frozenset[str] = frozenset(),
) -> Profile:
    """A new stream profile of this type for the body's collection, with a token of its own, owned by the user."""
    collection: Optional[Collection] = s.get(Collection, body.collection_id)
    if collection is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    item = create_database_fields(model, body, exclude_fields={"title", "sites", *exclude_fields})
    item.overwrite_collection_title = title_override(body.title, collection.title)
    item.collection = collection
    set_profile_sites(item, collection, site_rows(body), allows_site=access.allows_site)
    item.token = generate_stream_profile_token()
    item.owner_user_id = access.user_id
    s.add(item)
    return item


def change_profile(
        item: StreamProfileBase, body: BaseModel, access: Access, *, exclude_fields: frozenset[str] = frozenset(),
) -> None:
    """Give a stream profile the body's settings, as its edit page saves them."""
    set_profile_sites(item, item.collection, site_rows(body), allows_site=access.allows_site)
    update_database_fields(item, body, exclude_fields={"title", "sites", *exclude_fields})
    item.overwrite_collection_title = title_override(body.title, item.collection.title)
    if not keeps_live_episode_handoff(item):
        item.live_episode_handoff_ids = []


def stream_site_options(
        s: Session, access: Access, profile_type: StreamProfileType, *, collection_id: Optional[int] = None,
        source_key: Optional[str] = None, url: Optional[str] = None, collection_type: Optional[str] = None,
        profile_id: Optional[int] = None,
) -> StreamProfileSiteOptionsRead:
    """What a stream profile form of this type shows for the Sites of a saved collection, or of the link a collection
    that is not saved yet is added from: each Site's choices, where each setting goes, and what a Site without
    settings of the profile's own starts with."""
    model = _MODELS.get(profile_type)
    if model is None:
        raise HTTPException(status_code=422, detail="Choose RSS, IPTV or WebDAV")
    if collection_id is not None:
        collection = s.get(Collection, collection_id)
        if collection is None or not access.allows_site(collection.site_key):
            raise HTTPException(status_code=404, detail="Collection not found")
        sites = [site for site in collection_sites(collection) if access.allows_site(site.key)]
        words = collection_words(collection)
        source = get_source(collection.source_key)
        profile = owned_profile(s, access, model, profile_id) if profile_id is not None else None
        if profile is not None and profile.collection_id != collection.id:
            raise HTTPException(status_code=404, detail="Stream profile not found")
    elif source_key and url:
        try:
            sites = [source_site(url, source_key)]
            source = get_source(source_key)
        except UnknownSourceError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        words = collection_contract(CollectionType(collection_type)).words_for(sites[0].audio_only) if collection_type else None
        profile = None
    else:
        raise HTTPException(status_code=422, detail="Choose a collection, or the link of one")

    def site_read(site):
        defaults = profile_site_settings(profile, site) if profile is not None else new_site_settings(site, model)
        tags = episode_tags_named(site.episode_tags, words) if words is not None else site.episode_tags
        return StreamSiteOptionsRead(
            **site_options_read(site, source).model_dump(),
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
