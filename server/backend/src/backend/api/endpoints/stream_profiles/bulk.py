"""Bulk edit on the Stream Profiles table."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Callable

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from pydantic.alias_generators import to_camel
from sqlalchemy.orm import Session, joinedload, with_polymorphic

from backend.api.models.profile_bulk import (
    BulkChangeIn,
    BulkFieldSummaryRead,
    BulkResultRead,
    BulkValueCountRead,
    BulkSelectionIn,
    BulkSummaryRead,
    StreamProfileBulkChangesIn,
)
from backend.api.models.iptv_stream_profile import IptvStreamProfileAPIRead, IptvStreamProfileAPIUpdate
from backend.api.models.rss_stream_profile import RssStreamProfileAPIRead, RssStreamProfileAPIUpdate
from backend.api.models.stream_profile_site import StreamSiteSettingsRead
from backend.api.models.webdav_stream_profile import WebdavStreamProfileAPIRead, WebdavStreamProfileAPIUpdate
from backend.api.profile_bulk import in_order, offered_changes, reason_of, skipped, summarize
from backend.db.models.stream_profile import StreamProfileBase, StreamProfileSite
from backend.security.access import Access
from backend.services.errors import ServiceError
from backend.services.sites import collection_sites
from backend.services.stream_profile_sites import profile_site_settings, site_choices
from backend.services.stream_profile_owners import owned_by
from backend.types.local_media_profile_types import PreferredFormat
from backend.types.stream_profile_types import StreamProfileType
from sources import Site

from ..iptv_stream_profiles.service import delete_stream_profile_iptv, update_stream_profile_iptv
from ..rss_stream_profiles.service import delete_stream_profile_rss, update_stream_profile_rss
from ..webdav_stream_profiles.service import delete_stream_profile_webdav, update_stream_profile_webdav


@dataclass(frozen=True)
class _ProfileType:
    """How a bulk edit reads, changes and deletes a profile of one type, as its own edit page does."""

    read: type[BaseModel]
    update: type[BaseModel]
    save: Callable
    delete: Callable


_PROFILE_TYPES = {
    StreamProfileType.RSS.value: _ProfileType(
        RssStreamProfileAPIRead, RssStreamProfileAPIUpdate, update_stream_profile_rss, delete_stream_profile_rss,
    ),
    StreamProfileType.IPTV.value: _ProfileType(
        IptvStreamProfileAPIRead, IptvStreamProfileAPIUpdate, update_stream_profile_iptv, delete_stream_profile_iptv,
    ),
    StreamProfileType.WEBDAV.value: _ProfileType(
        WebdavStreamProfileAPIRead, WebdavStreamProfileAPIUpdate, update_stream_profile_webdav,
        delete_stream_profile_webdav,
    ),
}


# The settings a bulk edit changes in a profile's rows per Site, in every row whose Site offers them.
_SITE_SETTINGS = ("use_downloads", "use_source_stream", "proxy_source_stream", "stream_live_episodes")


def _site_offers(profile: StreamProfileBase, settings: StreamProfileSite, site: Site, name: str) -> bool:
    """Whether a profile's settings on a Site have the setting, as its edit page shows it."""
    choices = site_choices(site, type(profile))
    video = settings.preferred_format != PreferredFormat.FORMAT_AUDIO_ONLY.value
    if name in ("use_downloads", "use_source_stream"):
        return len(choices.sources) > 1
    if name == "proxy_source_stream":
        return video and len(choices.proxy_source_stream) > 1
    if name == "stream_live_episodes":
        return "hls" in profile.media_kinds(settings) and len(choices.stream_live_episodes) > 1
    return False


def _site_rows(profile: StreamProfileBase) -> list[tuple[Site, StreamProfileSite]]:
    return [(site, profile_site_settings(profile, site)) for site in collection_sites(profile.collection)]


def _offers(profile: StreamProfileBase, name: str) -> bool:
    """Whether the profile has the setting on any of its Sites, as its edit page shows it."""
    if name not in _SITE_SETTINGS:
        return True
    return any(_site_offers(profile, settings, site, name) for site, settings in _site_rows(profile))


def _profiles(s: Session, access: Access, ids: list[int]) -> list[StreamProfileBase]:
    profile = with_polymorphic(StreamProfileBase, "*")
    items = (
        owned_by(s.query(profile), profile.owner_user_id, access)
        .filter(profile.id.in_(ids))
        .options(joinedload(profile.collection))
        .all()
    )
    return in_order(ids, items, lambda item: item.id)


def _name(profile: StreamProfileBase) -> str:
    return profile.overwrite_collection_title or profile.collection.title


def summarize_stream_profiles(s: Session, access: Access, body: BulkSelectionIn) -> BulkSummaryRead:
    profiles = _profiles(s, access, body.ids)
    summary = summarize(profiles, StreamProfileBulkChangesIn, _offers, skip=_SITE_SETTINGS)
    # A setting per Site counts each Site's value, so profiles whose Sites differ show as mixed.
    for name in _SITE_SETTINGS:
        having = [profile for profile in profiles if _offers(profile, name)]
        counts = Counter(
            getattr(settings, name)
            for profile in having for site, settings in _site_rows(profile)
            if _site_offers(profile, settings, site, name)
        )
        summary.fields[to_camel(name)] = BulkFieldSummaryRead(
            offered=len(having),
            values=[BulkValueCountRead(value=value, count=count) for value, count in counts.most_common()],
        )
    return summary


def _changed_sites(profile: StreamProfileBase, changes: dict) -> list[dict]:
    """The profile's settings on each Site with the changes, in every Site that offers each one."""
    sites = []
    for site, settings in _site_rows(profile):
        values = StreamSiteSettingsRead.model_validate(settings).model_dump()
        values.update({
            name: value for name, value in changes.items()
            if name in _SITE_SETTINGS and _site_offers(profile, settings, site, name)
        })
        sites.append(values)
    return sites


def change_stream_profiles(
        s: Session, access: Access, body: BulkChangeIn[StreamProfileBulkChangesIn],
) -> BulkResultRead:
    """Give the chosen feeds the same settings, checked as their edit page checks them, in each of their Sites that
    offers them. One that cannot take them is skipped with why."""
    done = 0
    left: list = []
    for profile in _profiles(s, access, body.ids):
        changes = offered_changes(body.changes, profile, _offers)
        if not changes:
            left.append(skipped(profile.id, _name(profile), "It doesn't have these settings"))
            continue
        profile_type = _PROFILE_TYPES[profile.type]
        current = profile_type.read.model_validate(profile)
        try:
            update = profile_type.update.model_validate({
                **current.model_dump(), "title": current.effective_title,
                **{name: value for name, value in changes.items() if name not in _SITE_SETTINGS},
                "sites": _changed_sites(profile, changes),
            })
            profile_type.save(s, access, profile.id, update)
        except (HTTPException, ServiceError, ValidationError) as error:
            left.append(skipped(profile.id, _name(profile), reason_of(error)))
            continue
        done += 1
    return BulkResultRead(done=done, skipped=left)


def delete_stream_profiles(s: Session, access: Access, body: BulkSelectionIn) -> BulkResultRead:
    profiles = _profiles(s, access, body.ids)
    for profile in profiles:
        _PROFILE_TYPES[profile.type].delete(s, access, profile.id)
    return BulkResultRead(done=len(profiles), skipped=[])
