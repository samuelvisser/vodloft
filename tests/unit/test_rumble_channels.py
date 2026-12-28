"""Rumble channels: VODLoft reads a channel's pages itself for its name, pictures and videos, which yt-dlp no longer
finds since Rumble's redesign, and keeps one link per channel however it was copied."""
from __future__ import annotations

import json
from contextlib import contextmanager

import pytest
from sources import ytdlp_runner as runner
from sources.ytdlp import sites
from sources.ytdlp.site_implementations.rumble import (
    RumbleImplementation,
    channel_facts,
)
from sources.ytdlp.source import video_slug

ROOT = "https://rumble.com/c/StevenCrowder"


def _header(name: str | None = "Steven Crowder", picture: bool = True) -> str:
    avatar = f'<img\n class="channel-header--img"\n src="https://hugh.cdn.rumble.cloud/avatar.jpeg"\n alt="{name}"\n >' if picture else (
        '<span class="channel-header--letter">S</span>'
    )
    return (
        f'<meta property=og:title content="{name}">'
        '<img class="channel-header--backsplash-img"\n src="https://hugh.cdn.rumble.cloud/banner.png" alt="" >'
        f'<div class="channel-header--thumb">{avatar}</div>'
        f'<div class="channel-header--title"><div class="flex"><h1>{name}</h1><svg><title>Verified</title></svg></div>'
        '<span><span>1.95M Followers</span></span></div>'
    )


def _item(number: int, date: str, *, short: bool = False, premium: bool = False) -> dict:
    url = f"https://rumble.com/shorts/p{number}" if short else f"https://rumble.com/p{number}-video-{number}.html"
    return {
        "object_type": "video", "id": number, "url": url, "title": f"Video {number}", "duration": 60 if short else 3202,
        "thumb": f"https://hugh.cdn.rumble.cloud/{number}.jpg", "upload_date": f"{date}T16:00:00+00:00", "is_short": short,
        "availability": "premium" if premium else None,
    }


def _page(*items: dict) -> str:
    grid = json.dumps({"items": list(items), "analytics": {}})
    return f'{_header()}<rum-videos-grid>\n    <script type="application/json">\n        {grid}\n    </script>\n</rum-videos-grid>'


PAGES = {
    ROOT: _page(_item(1, "2026-12-23")),
    f"{ROOT}/videos": _page(_item(453349682, "2026-12-23"), _item(2, "2026-11-24", premium=True)),
    f"{ROOT}/videos?page=1": _page(_item(453349682, "2026-12-23"), _item(2, "2026-11-24", premium=True)),
    f"{ROOT}/videos?page=2": _page(_item(3, "2026-11-10")),
    f"{ROOT}/livestreams?page=1": _page(_item(4, "2026-12-17")),
    f"{ROOT}/shorts": _page(_item(5, "2026-12-20", short=True)),
    f"{ROOT}/shorts?page=1": _page(_item(5, "2026-12-20", short=True)),
}


@pytest.fixture
def rumble(monkeypatch):
    read: list[str] = []

    @contextmanager
    def pages(self, url):
        def page(page_url):
            read.append(page_url)
            return PAGES.get(page_url)

        yield page

    monkeypatch.setattr(RumbleImplementation, "_pages", pages)
    implementation = RumbleImplementation(sites.site_of("rumble"), None)
    implementation.read_pages = read
    return implementation


def test_a_channels_header_names_and_pictures_it():
    assert channel_facts(_header()) == (
        "Steven Crowder", "https://hugh.cdn.rumble.cloud/avatar.jpeg", "https://hugh.cdn.rumble.cloud/banner.png",
    )
    # A channel without a picture of its own shows its first letter; its name is still its heading.
    assert channel_facts(_header("Tim &amp; Co", picture=False))[0] == "Tim & Co"


def test_a_channel_is_one_collection_without_the_tracking_part_of_its_link(rumble):
    assert rumble.collection_link("https://rumble.com/c/StevenCrowder?e9s=src_v1_sa") == ROOT
    assert rumble.collection_link("https://www.rumble.com/c/StevenCrowder/about") == ROOT
    assert rumble.collection_link("https://rumble.com/c/StevenCrowder/videos?page=2") == f"{ROOT}/videos"
    assert rumble.collection_link("https://rumble.com/v7k37s8-a-video.html") == "https://rumble.com/v7k37s8-a-video.html"
    assert rumble.creator_root("https://rumble.com/user/someone/shorts") == "https://rumble.com/user/someone"
    assert rumble.creator_root("https://rumble.com/v7k37s8-a-video.html") is None
    assert rumble.is_creator_page("https://rumble.com/c/StevenCrowder?e9s=src_v1_sa")
    assert not rumble.is_creator_page(f"{ROOT}/videos")


def test_a_channels_collection_lists_its_videos_livestreams_and_shorts(rumble):
    assert rumble.listing_urls(f"{ROOT}?e9s=src_v1_sa") == [f"{ROOT}/videos", f"{ROOT}/shorts", f"{ROOT}/livestreams"]
    assert rumble.listing_urls(ROOT, frozenset({"videos"})) == [f"{ROOT}/videos"]


def test_a_channels_page_alone_gives_its_name_and_pictures(rumble):
    info = rumble.listing(f"{ROOT}?e9s=src_v1_sa", 0)

    assert info["title"] == info["channel"] == "Steven Crowder"
    assert info["id"] == info["channel_id"] == "StevenCrowder"
    assert info["webpage_url"] == ROOT
    assert info["thumbnail"] == "https://hugh.cdn.rumble.cloud/avatar.jpeg"
    assert info["_banner"] == "https://hugh.cdn.rumble.cloud/banner.png"
    assert info["entries"] == []
    assert rumble.read_pages == [ROOT]


def test_a_tab_is_listed_page_by_page_with_the_ids_yt_dlp_looks_its_videos_up_by(rumble):
    info = rumble.listing(f"{ROOT}/videos")
    entries = info["entries"]

    assert [entry["title"] for entry in entries] == ["Video 453349682", "Video 2", "Video 3"]
    # Rumble's player knows a video by its number in base 36, the id yt-dlp's lookup of its page gives it.
    assert entries[0]["id"] == "v7hwuuq"
    assert video_slug(entries[0]) == video_slug({"extractor_key": "RumbleEmbed", "id": "v7hwuuq"})
    assert entries[0]["url"] == "https://rumble.com/p453349682-video-453349682.html"
    assert entries[0]["channel"] == "Steven Crowder"
    assert entries[1]["availability"] == "premium_only"
    # The first page is read once, and the page after the last one has no videos.
    assert rumble.read_pages == [f"{ROOT}/videos", f"{ROOT}/videos?page=2", f"{ROOT}/videos?page=3"]


def test_the_channels_own_page_lists_every_feed_newest_first(rumble):
    entries = rumble.listing(ROOT)["entries"]

    assert [entry["title"] for entry in entries] == ["Video 453349682", "Video 5", "Video 4", "Video 2", "Video 3"]
    # A Short has no page yt-dlp reads, so it is looked up in Rumble's player.
    assert entries[1]["url"] == "https://rumble.com/embed/v5/"
    assert [entry["title"] for entry in rumble.listing(ROOT, 2)["entries"]] == ["Video 453349682", "Video 5"]


def test_a_feed_reads_its_newest_video_so_that_a_feed_the_channel_has_counts(rumble):
    assert [entry["title"] for entry in rumble.read(f"{ROOT}/shorts")["entries"]] == ["Video 5"]


def test_a_channel_rumble_does_not_have_is_an_error(rumble):
    with pytest.raises(runner.YtDlpError, match="no channel"):
        rumble.listing("https://rumble.com/c/nobody", 0)


def test_other_links_are_left_to_yt_dlp(rumble):
    assert rumble.listing("https://rumble.com/v7k37s8-a-video.html", 0) is None


def test_livestreams_and_shorts_get_their_tags(rumble):
    assert rumble.episode_tag({"live_status": "was_live"}, "https://rumble.com/v1-x.html") == "livestream"
    assert rumble.episode_tag({"width": 1080, "height": 1920, "duration": 55}, "https://rumble.com/embed/v5/") == "short"
    assert rumble.episode_tag({"width": 1080, "height": 1920, "duration": 1200}, "https://rumble.com/v1-x.html") == "ep"
    assert rumble.episode_tag({"width": 1920, "height": 1080, "duration": 55}, "https://rumble.com/v1-x.html") == "ep"


def test_a_rumble_channel_is_named_and_pictured_on_add_media(rumble, monkeypatch):
    from sources.ytdlp import YtDlpSource

    source = YtDlpSource()
    monkeypatch.setattr(source, "_implementation_for", lambda site: rumble)
    found = source.resolve("https://rumble.com/c/StevenCrowder?e9s=src_v1_sa")

    assert (found.title, found.author_name, found.url) == ("Steven Crowder", "Steven Crowder", ROOT)
    assert found.image_url == "https://hugh.cdn.rumble.cloud/avatar.jpeg"
