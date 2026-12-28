"""A Rumble channel is one collection however its link was copied, and a list yt-dlp tells no title of is named after
its id rather than its whole link."""
from __future__ import annotations

import pytest

from sources.ytdlp import YtDlpSource, sites
from sources.ytdlp.site_implementations import IMPLEMENTATIONS


@pytest.mark.parametrize(("url", "link"), [
    ("https://rumble.com/c/StevenCrowder?e9s=src_v1_sa", "https://rumble.com/c/StevenCrowder"),
    ("https://rumble.com/user/someone/videos?e9s=x#top", "https://rumble.com/user/someone/videos"),
    ("https://rumble.com/c/StevenCrowder", "https://rumble.com/c/StevenCrowder"),
    # A video's link is not a channel's: left as it is.
    ("https://rumble.com/v7k37s8-a-video.html?e9s=src_v1_ucp", "https://rumble.com/v7k37s8-a-video.html?e9s=src_v1_ucp"),
])
def test_a_rumble_channels_link_loses_its_tracking_query(url, link):
    assert YtDlpSource().collection_link(url) == link


def test_rumble_follows_its_contract():
    assert IMPLEMENTATIONS["rumble"].key == sites.site_for("https://rumble.com/c/someone").key


def _collection(info: dict) -> str:
    implementation = YtDlpSource()._implementation(info["webpage_url"])
    return YtDlpSource._collection(info, info["webpage_url"], implementation).title


def test_a_list_without_a_title_is_named_after_its_id():
    url = "https://rumble.com/c/StevenCrowder"
    assert _collection({"_type": "playlist", "id": "StevenCrowder", "webpage_url": url}) == "StevenCrowder"
    # A number names nothing; the link says more.
    assert _collection({"_type": "playlist", "id": "12345", "webpage_url": "https://example.com/list/12345"}) == (
        "https://example.com/list/12345"
    )
    assert _collection({"_type": "playlist", "id": "x", "title": "A title", "webpage_url": url}) == "A title"
