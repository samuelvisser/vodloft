"""What a stream profile does on each Site of the episodes it covers.

A collection can hold the links of several Sites, such as a YouTube playlist and a Vimeo showcase, and a profile can
cover several collections; each Site offers its own choices: YouTube streams and Vimeo doesn't, YouTube has HLS video and Vimeo only MP4 files. So every setting
whose choices come from a Site is kept per Site, in a ``StreamProfileSite`` row, and each episode is served by the row
of its own Site.

The form shows such a setting once when every Site offers the same choices, in each Site's own section where they
differ, and not at all for a Site with only one choice, which its row gets anyway (``settings_layout``).
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Callable, Iterable, Optional

from backend.db.models import Episode
from backend.db.models.stream_profile import StreamProfileBase, StreamProfileSite
from backend.services.errors import ServiceError
from backend.services.sites import episode_site
from backend.services.stream_profile_scope import profile_sites
from backend.types.local_media_profile_types import PREFERRED_FORMAT_HEIGHTS, PreferredFormat
from backend.types.stream_profile_types import RSS_HLS_OUTPUT_MODES, RssVideoOutputMode
from sources import Site, StreamMethod

DOWNLOADS = "downloads"
"""A Site's episodes are served from their downloads."""
SITE_STREAM = "stream"
"""A Site's episodes are streamed straight from it when they are not downloaded."""

# The video formats a stream profile offers, best first, beside audio only.
_VIDEO_FORMATS = (
    PreferredFormat.FORMAT_4K, PreferredFormat.FORMAT_1080P, PreferredFormat.FORMAT_720P, PreferredFormat.FORMAT_360P,
)
_AUDIO = PreferredFormat.FORMAT_AUDIO_ONLY.value


@dataclass(frozen=True)
class SiteChoices:
    """What a profile of one type can choose for the episodes of one Site, by its contract alone, never by the other
    choices of the profile, so a field doesn't move while the user fills in the form. A setting with one choice is
    not shown for the Site; its row gets that value."""

    sources: tuple[str, ...]
    """Downloads, and the Site's stream where it streams (``use_downloads`` and ``use_source_stream``)."""
    preferred_format: tuple[str, ...]
    ep_id_type_list: tuple[str, ...]
    """The Site's episode tags; a profile picks any of them."""
    prefer_exact_match: tuple[bool, ...]
    video_output_mode: tuple[str, ...]
    proxy_source_stream: tuple[bool, ...]
    stream_live_episodes: tuple[bool, ...]


SETTINGS = tuple(field.name for field in fields(SiteChoices))
"""Every setting that depends on the Site, in the order the form shows them."""


def site_choices(site: Site, profile_type: type[StreamProfileBase]) -> SiteChoices:
    streams = profile_type.streams_from_site and site.streams
    heights = {*site.stream_video_heights, *site.downloads.video_heights} if streams else set(site.downloads.video_heights)
    video = tuple(fmt.value for fmt in _VIDEO_FORMATS if PREFERRED_FORMAT_HEIGHTS[fmt] in heights)
    hls = StreamMethod.HLS in site.stream_methods or site.downloads.hls_bundle
    outputs = tuple(
        mode.value for mode in RssVideoOutputMode if hls or mode not in RSS_HLS_OUTPUT_MODES
    ) if profile_type.video_outputs and video else ()
    return SiteChoices(
        sources=(DOWNLOADS, SITE_STREAM) if streams else (DOWNLOADS,),
        preferred_format=(*video, _AUDIO),
        ep_id_type_list=tuple(tag.key for tag in site.episode_tags),
        prefer_exact_match=(False, True) if streams and video else (False,),
        video_output_mode=outputs,
        proxy_source_stream=(True, False) if streams and video and site.stream_proxy_choice else (True,),
        stream_live_episodes=(
            (False, True) if streams and video and StreamMethod.LIVE in site.stream_methods else (False,)
        ),
    )


@dataclass(frozen=True)
class SettingPlace:
    """Where the form shows a setting: once for every Site (``shared``), or in the sections of the Sites in
    ``site_keys``. Neither means no Site has a choice."""

    shared: bool = False
    site_keys: tuple[str, ...] = ()


def settings_layout(choices: dict[str, SiteChoices]) -> dict[str, SettingPlace]:
    """Where the form shows each setting for these Sites, by their keys: once when every Site offers the same choices,
    and otherwise in the section of each Site that has more than one."""
    layout = {}
    for name in SETTINGS:
        offered = {key: getattr(site, name) for key, site in choices.items()}
        showing = tuple(key for key, values in offered.items() if len(values) > 1)
        if showing and len(set(offered.values())) == 1:
            layout[name] = SettingPlace(shared=True)
        else:
            layout[name] = SettingPlace(site_keys=showing)
    return layout


def cannot_stream_note(sites: Iterable[Site], profile_type: type[StreamProfileBase]) -> Optional[str]:
    """What the form says of the Sites that can't stream, for a profile that streams other Sites."""
    if not profile_type.streams_from_site:
        return None
    sites = list(sites)
    without = [site.name for site in sites if not site.streams]
    if not without:
        return None
    names = without[0] if len(without) == 1 else f"{', '.join(without[:-1])} and {without[-1]}"
    their = "its" if len(without) == 1 else "their"
    if len(without) == len(sites):
        return f"{names} can't stream, so {their} episodes are only offered once they are downloaded."
    return f"{names} can't stream, so {their} episodes are offered once they are downloaded."


def new_site_settings(site: Site, profile_type: type[StreamProfileBase]) -> StreamProfileSite:
    """What a new profile of this type starts with on the Site."""
    choices = site_choices(site, profile_type)
    preferred = PreferredFormat.FORMAT_1080P.value
    if preferred not in choices.preferred_format:
        preferred = choices.preferred_format[0]
    output = None
    if preferred != _AUDIO and choices.video_output_mode:
        output = choices.video_output_mode[0]
    live = profile_type.live_by_default and True in choices.stream_live_episodes and (
        not profile_type.video_outputs or output in RSS_HLS_OUTPUT_MODES
    )
    return StreamProfileSite(
        site_key=site.key,
        use_downloads=True,
        use_source_stream=SITE_STREAM in choices.sources,
        stream_live_episodes=live,
        proxy_source_stream=True,
        prefer_exact_match=False,
        preferred_format=preferred,
        video_output_mode=output,
        ep_id_type_list=[tag.key for tag in site.episode_tags if tag.selected_by_default],
    )


def fit_to_site(settings: StreamProfileSite, site: Site, profile_type: type[StreamProfileBase]) -> None:
    """Give the settings the only choice of each setting the Site has one of, which the form doesn't show, and only
    the episode types the Site has. What the Site offers more of is left for ``check_site_settings``."""
    choices = site_choices(site, profile_type)
    if choices.sources == (DOWNLOADS,):
        settings.use_downloads, settings.use_source_stream = True, False
    for name in ("preferred_format", "prefer_exact_match", "proxy_source_stream", "stream_live_episodes"):
        offered = getattr(choices, name)
        if len(offered) == 1:
            setattr(settings, name, offered[0])
    if settings.preferred_format == _AUDIO or not choices.video_output_mode:
        settings.video_output_mode = None
    elif len(choices.video_output_mode) == 1:
        settings.video_output_mode = choices.video_output_mode[0]
    if len(choices.ep_id_type_list) == 1:
        settings.ep_id_type_list = list(choices.ep_id_type_list)
    else:
        settings.ep_id_type_list = [key for key in settings.ep_id_type_list if key in choices.ep_id_type_list]


def check_site_settings(
        settings: StreamProfileSite, site: Site, profile_type: type[StreamProfileBase], path: tuple[str | int, ...],
) -> None:
    """Refuse settings the Site doesn't offer, under the field at ``path`` (``sites``, its index) that can fix it."""
    choices = site_choices(site, profile_type)

    def refuse(field: str, message: str) -> ServiceError:
        return ServiceError(message, field=(*path, field))

    if settings.use_source_stream and SITE_STREAM not in choices.sources:
        raise refuse("useSourceStream", f"{site.name} cannot stream episodes; serve its downloaded episodes instead")
    if not settings.use_downloads and not settings.use_source_stream:
        raise refuse("useDownloads", f"Serve {site.name}'s episodes from their downloads, its stream or both")
    if settings.preferred_format not in choices.preferred_format:
        raise refuse("preferredFormat", f"{site.name} has no {settings.preferred_format.removeprefix('format_')} video")
    # A feed serves the downloaded version nearest to its format, or the Site's own stream, which only comes in the
    # resolutions the Site streams.
    height = PREFERRED_FORMAT_HEIGHTS.get(PreferredFormat(settings.preferred_format))
    if height is not None and settings.use_source_stream and not settings.use_downloads and site.stream_video_heights:
        if height not in site.stream_video_heights:
            raise refuse("preferredFormat", f"{site.name} streams no {settings.preferred_format.removeprefix('format_')} video")
    if settings.video_output_mode is not None and settings.video_output_mode not in choices.video_output_mode:
        raise refuse("videoOutputMode", f"{site.name} has no HLS video; choose an MP4 video output")
    if settings.stream_live_episodes and True not in choices.stream_live_episodes:
        raise refuse("streamLiveEpisodes", f"{site.name} cannot stream live episodes")
    if not settings.ep_id_type_list:
        raise refuse("epIdTypeList", f"Choose the episode types to offer from {site.name}")


def profile_site_settings(profile: StreamProfileBase, site: Site) -> StreamProfileSite:
    """What the profile does on the Site: its row, or for a Site it has none for, such as a Site whose first link came
    after the profile was saved, what a new profile starts with there, with the values of the profile's first row the
    Site offers too. That row is not saved until the profile is."""
    stored = next((row for row in profile.sites if row.site_key == site.key), None)
    if stored is not None:
        return stored
    profile_type = type(profile)
    settings = new_site_settings(site, profile_type)
    template = profile.sites[0] if profile.sites else None
    if template is not None:
        choices = site_choices(site, profile_type)
        if SITE_STREAM in choices.sources or not template.use_source_stream:
            settings.use_downloads, settings.use_source_stream = template.use_downloads, template.use_source_stream
        for name in ("preferred_format", "prefer_exact_match", "proxy_source_stream", "stream_live_episodes"):
            if getattr(template, name) in getattr(choices, name):
                setattr(settings, name, getattr(template, name))
        if template.video_output_mode in choices.video_output_mode:
            settings.video_output_mode = template.video_output_mode
        types = [key for key in template.ep_id_type_list if key in choices.ep_id_type_list]
        if types:
            settings.ep_id_type_list = types
        fit_to_site(settings, site, profile_type)
        if settings.preferred_format != _AUDIO and settings.video_output_mode is None and choices.video_output_mode:
            settings.video_output_mode = choices.video_output_mode[0]
    return settings


def episode_settings(profile: StreamProfileBase, episode: Episode) -> StreamProfileSite:
    """What the profile does with an episode: the settings of the episode's Site."""
    return profile_site_settings(profile, episode_site(episode))


def profile_settings(profile: StreamProfileBase) -> list[StreamProfileSite]:
    """The settings of every Site the profile covers, in the order of its collections."""
    return [profile_site_settings(profile, site) for site in profile_sites(profile)]


def set_profile_sites(
        profile: StreamProfileBase, sites: list[Site], wanted: list[StreamProfileSite],
        allows_site: Callable[[str], bool] = lambda key: True,
) -> None:
    """Give a profile exactly one row per Site it covers (``sites``), with the wanted settings, each fitted to and
    checked against its Site. Rows of Sites the profile no longer covers go; rows of Sites the user may not use stay
    as they are."""
    profile_type = type(profile)
    by_key = {row.site_key: (index, row) for index, row in enumerate(wanted)}
    unknown = [row.site_key for row in wanted if row.site_key not in {site.key for site in sites}]
    if unknown:
        raise ServiceError(f"The profile covers no episodes from {', '.join(unknown)}", field="sites")
    stored = {row.site_key: row for row in profile.sites}
    # Check every Site before changing any, so a refused Site leaves the profile as it was.
    kept: dict[str, Optional[StreamProfileSite]] = {}
    for site in sites:
        if not allows_site(site.key):
            kept[site.key] = stored.get(site.key)
            continue
        if site.key not in by_key:
            raise ServiceError(f"Choose what to do with the episodes from {site.name}", field="sites")
        index, settings = by_key[site.key]
        fit_to_site(settings, site, profile_type)
        check_site_settings(settings, site, profile_type, ("sites", index))
    rows = []
    for site in sites:
        if site.key in kept:
            if kept[site.key] is not None:
                rows.append(kept[site.key])
            continue
        settings = by_key[site.key][1]
        row = stored.get(site.key) or StreamProfileSite(site_key=site.key)
        for name in _ROW_FIELDS:
            setattr(row, name, getattr(settings, name))
        rows.append(row)
    profile.sites = rows


_ROW_FIELDS = (
    "use_downloads", "use_source_stream", "stream_live_episodes", "proxy_source_stream", "prefer_exact_match",
    "preferred_format", "video_output_mode", "ep_id_type_list",
)
