"""Which collections and episodes a stream profile covers, by its scope.

A profile covers one collection, the collections the user chose, every collection, or every episode of one Site
(``StreamProfileScope``). Every collection is every one on a Site the profile's owner may use, also those added after
the profile was saved, and so is a Site's: a profile never offers what its owner may not see. Everything that asks
which episodes a profile offers starts here: the feeds, channels and shares, and the settings it keeps per Site.
"""
from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy import ColumnElement, false, select
from sqlalchemy.orm import Session, object_session

from backend.db.models import Collection, Episode
from backend.db.models.stream_profile import StreamProfileBase
from backend.db.models.user import User
from backend.security.access import Access
from backend.services import users
from backend.services.sites import collection_sites
from backend.types.stream_profile_types import StreamProfileScope
from sources import Site, UnknownSourceError, site_of


def _session(profile: StreamProfileBase) -> Session:
    session = object_session(profile)
    if session is None:
        raise RuntimeError("A stream profile's collections are read through its session")
    return session


def owner_access(s: Session, owner_user_id: Optional[int]) -> Optional[Access]:
    """What the owner of a profile may use; None for a profile of an install without user accounts."""
    if owner_user_id is None:
        return None
    owner = s.get(User, owner_user_id)
    return users.access_of(owner) if owner is not None else None


def _allowed(collections: Iterable[Collection], access: Optional[Access]) -> list[Collection]:
    return [collection for collection in collections if access is None or access.allows_site(collection.site_key)]


def scope_collections(
        s: Session, scope: StreamProfileScope, access: Optional[Access], *, collection: Optional[Collection] = None,
        chosen: Iterable[Collection] = (), site_key: Optional[str] = None,
) -> list[Collection]:
    """The collections a profile with this scope covers, oldest first. Of every collection and a Site's, only those
    ``access`` may see; the collections the user chose stay theirs."""
    if scope is StreamProfileScope.COLLECTION:
        return [collection] if collection is not None else []
    if scope is StreamProfileScope.COLLECTIONS:
        return sorted(chosen, key=lambda item: item.id)
    query = select(Collection).order_by(Collection.id)
    if scope is StreamProfileScope.SITE:
        query = query.where(Collection.id.in_(
            select(Episode.collection_id).where(Episode.site_key == site_key).distinct()
        ))
    return _allowed(s.scalars(query), access)


def profile_collections(profile: StreamProfileBase) -> list[Collection]:
    """The collections the profile covers, oldest first."""
    scope = StreamProfileScope(profile.scope)
    if scope is StreamProfileScope.COLLECTION:
        return [profile.collection] if profile.collection is not None else []
    if scope is StreamProfileScope.COLLECTIONS:
        return sorted(profile.chosen_collections, key=lambda item: item.id)
    s = _session(profile)
    return scope_collections(s, scope, owner_access(s, profile.owner_user_id), site_key=profile.site_key)


def single_collection(profile: StreamProfileBase) -> Optional[Collection]:
    """The one collection of a profile that covers one, which names it unless it has a title of its own."""
    return profile.collection if profile.scope == StreamProfileScope.COLLECTION.value else None


def scope_sites(scope: StreamProfileScope, collections: Iterable[Collection], site_key: Optional[str]) -> list[Site]:
    """Every Site the episodes of these collections are on, in the collections' order; for the site scope only that
    Site, as its collections' Source offers it."""
    unique: dict[str, Site] = {}
    for collection in collections:
        for site in collection_sites(collection):
            unique.setdefault(site.key, site)
    if scope is not StreamProfileScope.SITE:
        return list(unique.values())
    if site_key in unique:
        return [unique[site_key]]
    try:
        return [site_of(site_key)] if site_key else []
    except UnknownSourceError:
        return []


def profile_sites(profile: StreamProfileBase, collections: Optional[list[Collection]] = None) -> list[Site]:
    """Every Site of the episodes the profile covers: a profile keeps its settings per Site
    (``backend.services.stream_profile_sites``)."""
    if collections is None:
        collections = profile_collections(profile)
    return scope_sites(StreamProfileScope(profile.scope), collections, profile.site_key)


def episode_clause(profile: StreamProfileBase, collections: Optional[list[Collection]] = None) -> ColumnElement[bool]:
    """Which episodes the profile covers, for a query of episodes; ``collections`` narrows it to some of them, such
    as an IPTV channel's one."""
    if collections is None:
        collections = profile_collections(profile)
    ids = [collection.id for collection in collections]
    if not ids:
        return false()
    clause = Episode.collection_id.in_(ids)
    if profile.scope == StreamProfileScope.SITE.value:
        clause = clause & (Episode.site_key == profile.site_key)
    return clause


def covers_episode(profile: StreamProfileBase, episode: Episode) -> bool:
    if profile.scope == StreamProfileScope.SITE.value and episode.site_key != profile.site_key:
        return False
    return any(collection.id == episode.collection_id for collection in profile_collections(profile))


def covers_collection(profile: StreamProfileBase, collection: Collection) -> bool:
    return any(item.id == collection.id for item in profile_collections(profile))


def profile_title(profile: StreamProfileBase) -> str:
    """What apps call the profile: its own title, or the name of its one collection."""
    return profile.effective_title
