"""A collection with the links of several Sites streams the episodes of a Site that streams, and serves the others from
their downloads."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api.endpoints.stream_profiles.service import ensure_site_can_stream
from backend.services.sites import collection_stream_site
from backend.services.stream_episodes import can_stream_from_source
from backend.types.link_season_types import OutsideVideos

YOUTUBE_PLAYLIST = "https://www.youtube.com/playlist?list=PLcustomstreaming"
VIMEO_SHOWCASE = "https://vimeo.com/showcase/1234567"
MP4 = {"preferred_format": "format_1080p", "video_output_mode": "audio_mp4"}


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


def test_a_custom_collection_streams_from_the_first_of_its_links_sites_that_streams():
    assert collection_stream_site(_custom(VIMEO_SHOWCASE, YOUTUBE_PLAYLIST)).key == "youtube"
    # Without a link of a Site that streams, it is on its first link's Site, which serves downloads only.
    vimeo_only = collection_stream_site(_custom(VIMEO_SHOWCASE))
    assert vimeo_only.key == "vimeo" and not vimeo_only.streams


def test_a_collection_with_a_link_of_its_own_streams_from_its_own_site():
    channel = SimpleNamespace(
        sharing_url="https://vimeo.com/channels/staffpicks", source_key="ytdlp", outside_videos=OutsideVideos.ADD.value,
        lists=[_link(1, YOUTUBE_PLAYLIST)],
    )
    assert collection_stream_site(channel).key == "vimeo"


def test_a_feed_of_a_custom_collection_may_stream_when_one_of_its_links_sites_streams():
    ensure_site_can_stream(_custom(VIMEO_SHOWCASE, YOUTUBE_PLAYLIST), use_source_stream=True, stream_live_episodes=True, **MP4)
    with pytest.raises(HTTPException, match="cannot stream episodes"):
        ensure_site_can_stream(_custom(VIMEO_SHOWCASE), use_source_stream=True, stream_live_episodes=False, **MP4)


def test_each_episode_streams_only_from_a_site_that_streams():
    collection = _custom(VIMEO_SHOWCASE, YOUTUBE_PLAYLIST)
    profile = SimpleNamespace(collection=collection, use_source_stream=True)
    assert can_stream_from_source(profile, _episode(collection, "https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
    assert not can_stream_from_source(profile, _episode(collection, "https://vimeo.com/76979871"))
    # The Site only has the whole video, never a part of a split one.
    assert not can_stream_from_source(profile, _episode(collection, "https://www.youtube.com/watch?v=dQw4w9WgXcQ", part_of=1))
