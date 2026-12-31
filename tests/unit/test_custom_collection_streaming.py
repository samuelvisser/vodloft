"""A collection with the links of several Sites keeps a stream profile's settings per Site: it streams the episodes of
a Site that streams, serves the others from their downloads, and the form shows a setting once only where every Site
offers the same choices."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.db.models.stream_profile import RssStreamProfile, StreamProfileSite
from backend.services.errors import ServiceError
from backend.services.sites import collection_sites
from backend.services.stream_episodes import can_stream_from_source
from backend.services.stream_profile_sites import (
    DOWNLOADS, SITE_STREAM, SettingPlace, episode_settings, profile_site_settings, set_profile_sites, settings_layout,
    site_choices,
)
from backend.types.link_season_types import OutsideVideos

YOUTUBE_PLAYLIST = "https://www.youtube.com/playlist?list=PLcustomstreaming"
VIMEO_SHOWCASE = "https://vimeo.com/showcase/1234567"
YOUTUBE_VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
VIMEO_VIDEO = "https://vimeo.com/76979871"


def _link(id_, url):
    return SimpleNamespace(id=id_, url=url, source_key="ytdlp")


def _custom(*urls):
    """A collection without a link of its own, which holds what its links have."""
    return SimpleNamespace(
        sharing_url=None, source_key="ytdlp", outside_videos=OutsideVideos.ONLY.value,
        lists=[_link(index + 1, url) for index, url in enumerate(urls)],
    )


def _episode(collection, url, *, part_of=None):
    return SimpleNamespace(collection=collection, sharing_url=url, source_key="ytdlp", part_of=part_of)


def _row(site_key, **settings):
    values = {
        "use_downloads": True, "use_source_stream": False, "stream_live_episodes": False, "proxy_source_stream": True,
        "prefer_exact_match": False, "preferred_format": "format_1080p", "video_output_mode": "mp4",
        "ep_id_type_list": ["ep"], **settings,
    }
    return StreamProfileSite(site_key=site_key, **values)


def _choices(collection):
    return {site.key: site_choices(site, RssStreamProfile) for site in collection_sites(collection)}


def test_a_custom_collection_is_on_each_of_its_links_sites_once_in_their_order():
    collection = _custom(VIMEO_SHOWCASE, YOUTUBE_PLAYLIST, "https://vimeo.com/showcase/7654321")
    assert [site.key for site in collection_sites(collection)] == ["vimeo", "youtube"]


def test_a_collection_with_a_link_of_its_own_is_on_its_own_site_only():
    channel = SimpleNamespace(
        sharing_url="https://vimeo.com/channels/staffpicks", source_key="ytdlp", outside_videos=OutsideVideos.ADD.value,
        lists=[_link(1, YOUTUBE_PLAYLIST)],
    )
    assert [site.key for site in collection_sites(channel)] == ["vimeo"]


def test_only_a_site_that_streams_offers_its_stream():
    choices = _choices(_custom(YOUTUBE_PLAYLIST, VIMEO_SHOWCASE))
    assert choices["youtube"].sources == (DOWNLOADS, SITE_STREAM)
    assert choices["vimeo"].sources == (DOWNLOADS,)
    assert choices["vimeo"].stream_live_episodes == (False,)


def test_settings_whose_choices_differ_go_in_the_sections_of_the_sites_with_a_choice():
    layout = settings_layout(_choices(_custom(YOUTUBE_PLAYLIST, VIMEO_SHOWCASE)))
    # Vimeo can't stream, so only YouTube has a choice of source; Vimeo's row gets downloads anyway.
    assert layout["sources"] == SettingPlace(site_keys=("youtube",))
    assert layout["stream_live_episodes"] == SettingPlace(site_keys=("youtube",))


def test_a_setting_every_site_offers_the_same_choices_of_is_shown_once():
    collection = _custom(YOUTUBE_PLAYLIST, "https://www.youtube.com/playlist?list=PLanother")
    layout = settings_layout(_choices(collection))
    assert layout["sources"] == SettingPlace(shared=True)
    assert all(place.shared or not place.site_keys for place in layout.values())


def test_a_setting_with_one_choice_on_every_site_is_not_shown():
    layout = settings_layout(_choices(_custom(VIMEO_SHOWCASE)))
    assert layout["sources"] == SettingPlace()


def test_saving_keeps_one_row_per_site_and_gives_a_site_without_choice_its_one_value():
    collection = _custom(YOUTUBE_PLAYLIST, VIMEO_SHOWCASE)
    profile = RssStreamProfile()
    set_profile_sites(profile, collection_sites(collection), [_row("youtube", use_source_stream=True), _row("vimeo")])
    assert [row.site_key for row in profile.sites] == ["youtube", "vimeo"]
    assert profile.sites[0].use_source_stream and not profile.sites[1].use_source_stream


def test_a_site_with_one_source_is_given_it_whatever_was_sent():
    collection = _custom(YOUTUBE_PLAYLIST, VIMEO_SHOWCASE)
    profile = RssStreamProfile()
    set_profile_sites(profile, collection_sites(collection), [_row("youtube"), _row("vimeo", use_downloads=False, use_source_stream=True)])
    assert profile.sites[1].use_downloads and not profile.sites[1].use_source_stream


def test_a_choice_a_site_does_not_offer_is_refused_under_that_sites_field():
    collection = _custom(YOUTUBE_PLAYLIST, VIMEO_SHOWCASE)
    profile = RssStreamProfile()
    wanted = [_row("youtube", video_output_mode="mp4_hls"), _row("vimeo", video_output_mode="mp4_hls")]
    with pytest.raises(ServiceError, match="Vimeo has no HLS video") as refused:
        set_profile_sites(profile, collection_sites(collection), wanted)
    assert refused.value.field == ("sites", 1, "videoOutputMode")
    # Nothing changes when one Site is refused.
    assert profile.sites == []


def test_every_site_of_the_collection_needs_its_settings():
    with pytest.raises(ServiceError, match="episodes from Vimeo"):
        set_profile_sites(RssStreamProfile(), collection_sites(_custom(YOUTUBE_PLAYLIST, VIMEO_SHOWCASE)), [_row("youtube")])


def test_a_site_added_after_the_profile_was_saved_starts_from_the_values_it_offers_too():
    profile = RssStreamProfile()
    profile.sites = [_row("youtube", use_source_stream=True, preferred_format="format_720p")]
    vimeo = next(site for site in collection_sites(_custom(VIMEO_SHOWCASE)))
    settings = profile_site_settings(profile, vimeo)
    assert settings.id is None and settings.site_key == "vimeo"
    assert settings.use_downloads and not settings.use_source_stream
    assert settings.preferred_format == "format_720p"


def test_each_episode_is_served_by_its_own_sites_settings():
    collection = _custom(YOUTUBE_PLAYLIST, VIMEO_SHOWCASE)
    profile = RssStreamProfile()
    profile.sites = [_row("youtube", use_source_stream=True), _row("vimeo", preferred_format="format_720p")]
    assert episode_settings(profile, _episode(collection, YOUTUBE_VIDEO)).site_key == "youtube"
    assert episode_settings(profile, _episode(collection, VIMEO_VIDEO)).preferred_format == "format_720p"


def test_each_episode_streams_only_from_a_site_that_streams():
    collection = _custom(VIMEO_SHOWCASE, YOUTUBE_PLAYLIST)
    profile = RssStreamProfile()
    profile.sites = [_row("vimeo"), _row("youtube", use_source_stream=True)]
    assert can_stream_from_source(profile, _episode(collection, YOUTUBE_VIDEO))
    assert not can_stream_from_source(profile, _episode(collection, VIMEO_VIDEO))
    # The Site only has the whole video, never a part of a split one.
    assert not can_stream_from_source(profile, _episode(collection, YOUTUBE_VIDEO, part_of=1))
