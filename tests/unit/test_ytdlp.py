"""The yt-dlp Source: looking up links, downloading through yt-dlp, updates and cookies."""
from __future__ import annotations

import hashlib
import sys
import textwrap
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from yt_dlp.utils import smuggle_url, unsmuggle_url

from backend.api.errors import source_request_error_handler
from backend.services.source_requests import SourceRequestError
from downloader.errors import DownloadError, EncryptedMediaError, FileTooLargeError, MediaLiveError, MediaUnavailableError
from sources import Feature, LinkKind, PlaybackKind, ProgramStatus, Source, registry
from sources import ytdlp_runner as runner
from sources.ytdlp import GENERIC_SITE, YtDlpSource, embedded


YOUTUBE_VIDEO = {
    "_type": "video", "id": "dQw4w9WgXcQ", "extractor_key": "Youtube",
    "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "title": "A video",
    "description": "About it", "duration": 212, "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
    "uploader": "A Channel", "uploader_url": "https://www.youtube.com/@a-channel", "upload_date": "20091025",
}


@pytest.fixture
def ytdlp_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ytdlp_directory", lambda: tmp_path / "yt-dlp")
    return tmp_path / "yt-dlp"


@pytest.fixture
def pages(monkeypatch):
    """Answer reading a page for the player on it from a dict of link → HTML, and no page for any other link."""
    html: dict[str, str] = {}
    monkeypatch.setattr(embedded, "_page", html.get)
    return html


@pytest.fixture
def lookups(monkeypatch, pages):
    """Answer yt-dlp lookups from a dict of link → info."""
    answers: dict[str, dict] = {}
    calls: list[tuple[str, ...]] = []

    def run_json(*args, **_kwargs):
        calls.append(args)
        url = args[-1]
        if url not in answers:
            raise runner.YtDlpError(f"Unsupported URL: {url}")
        return answers[url]

    monkeypatch.setattr(runner, "run_json", run_json)
    return answers, calls


def test_a_youtube_video_resolves_to_a_video_named_by_its_id(lookups):
    answers, calls = lookups
    answers["https://youtu.be/dQw4w9WgXcQ"] = YOUTUBE_VIDEO
    source = YtDlpSource()

    link = source.resolve("https://youtu.be/dQw4w9WgXcQ")
    assert (link.kind, link.slug, link.site, link.author_name) == (LinkKind.VIDEO, "dQw4w9WgXcQ", "YouTube", "A Channel")
    assert link.url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    details = source.video_details("https://youtu.be/dQw4w9WgXcQ")
    assert details.published_at == datetime(2009, 10, 25, tzinfo=timezone.utc)
    assert details.duration == 212.0
    assert details.author_url == "https://www.youtube.com/@a-channel"
    # Adding the video right after looking it up reuses the lookup.
    assert len(calls) == 1
    assert "--no-playlist" in calls[0]
    assert link.live is False


def test_a_stream_that_is_live_right_now_says_so(lookups):
    answers, _calls = lookups
    answers["https://youtu.be/dQw4w9WgXcQ"] = {**YOUTUBE_VIDEO, "live_status": "is_live", "is_live": True}

    assert YtDlpSource().resolve("https://youtu.be/dQw4w9WgXcQ").live is True


def test_a_youtube_video_is_one_lookup_by_any_of_its_links(lookups):
    answers, calls = lookups
    answers["https://youtu.be/dQw4w9WgXcQ"] = YOUTUBE_VIDEO
    source = YtDlpSource()

    source.resolve("https://youtu.be/dQw4w9WgXcQ")
    # Add media adds the video by the link the lookup found, which is the same lookup.
    source.video_details("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert len(calls) == 1


def test_asking_for_a_link_being_looked_up_waits_for_that_lookup(monkeypatch):
    import threading

    started, release = threading.Event(), threading.Event()
    calls = []

    def run_json(*args, **_kwargs):
        calls.append(args)
        started.set()
        release.wait(5)
        return YOUTUBE_VIDEO

    monkeypatch.setattr(runner, "run_json", run_json)
    source = YtDlpSource()
    found = {}
    lookup = threading.Thread(target=lambda: found.setdefault("link", source.resolve("https://youtu.be/dQw4w9WgXcQ")))
    lookup.start()
    started.wait(5)
    adding = threading.Thread(target=lambda: found.setdefault("details", source.video_details("https://www.youtube.com/watch?v=dQw4w9WgXcQ")))
    adding.start()
    release.set()
    lookup.join(5)
    adding.join(5)
    assert found["link"].slug == found["details"].slug == "dQw4w9WgXcQ"
    assert len(calls) == 1


def test_a_youtube_link_says_what_it_is_from_the_link_alone(monkeypatch):
    class _OEmbed:
        def __init__(self, url):
            self.url = url

        def raise_for_status(self):
            pass

        def json(self):
            return {"title": "From oEmbed", "author_name": "A Channel", "thumbnail_url": "https://i.ytimg.com/x.jpg"}

    asked = []
    monkeypatch.setattr(
        "sources.ytdlp.site_implementations.youtube.requests.get", lambda url, params, timeout: asked.append(params["url"]) or _OEmbed(url),
    )
    source = YtDlpSource()

    video = source.preview("https://youtu.be/dQw4w9WgXcQ?si=shared")
    assert (video.kind, video.slug, video.url) == (LinkKind.VIDEO, "dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert video.title == "From oEmbed"

    playlist = source.preview("https://www.youtube.com/playlist?list=PL123")
    assert (playlist.kind, playlist.slug) == (LinkKind.COLLECTION, "PL123")

    # A channel has no oEmbed, but its link says it is a collection, at its Videos tab.
    channel = source.preview("https://www.youtube.com/@a-channel")
    assert (channel.kind, channel.slug, channel.url, channel.title) == (
        LinkKind.COLLECTION, None, "https://www.youtube.com/@a-channel/videos", None,
    )
    assert len(asked) == 2


def test_a_lookup_is_kept_by_the_link_yt_dlp_found_it_at_too(lookups):
    answers, calls = lookups
    answers["https://www.youtube.com/@a-channel/videos"] = {
        "_type": "playlist", "id": "UC1", "channel_id": "UC1", "channel": "A Channel", "title": "A Channel - Videos",
        "webpage_url": "https://www.youtube.com/channel/UC1/videos", "entries": [],
    }
    source = YtDlpSource()
    link = source.resolve("https://www.youtube.com/@a-channel")
    # Add collection asks for the collection by the link the lookup found.
    assert source.collection_details(link.url).slug == "UC1"
    assert len(calls) == 1


def test_other_sites_are_prefixed_and_unknown_pages_are_best_effort(lookups):
    answers, _ = lookups
    answers["https://vimeo.com/1"] = {"id": "1", "extractor_key": "Vimeo", "webpage_url_domain": "vimeo.com", "title": "V", "timestamp": 0}
    answers["https://example.com/clip.mp4"] = {"id": "clip", "extractor_key": "Generic", "title": "clip"}
    source = YtDlpSource()

    vimeo = source.resolve("https://vimeo.com/1")
    # A link is on its Site, named as the Site's contract names it.
    assert (vimeo.slug, vimeo.site) == ("vimeo-1", "Vimeo")
    assert source.video_details("https://vimeo.com/1").published_at == datetime(1970, 1, 1, tzinfo=timezone.utc)
    generic = source.resolve("https://example.com/clip.mp4")
    assert (generic.slug, generic.site) == ("generic-clip", GENERIC_SITE)
    # A page yt-dlp cannot use is not recognised, so the link gets the usual message.
    assert source.resolve("https://example.com/about") is None


VIMEO_LIGHTBOX = """<html><head>
<link rel="alternate" href="https://www.youtube.com/@a-film-festival">
<script type="application/ld+json">{"sameAs":["https:\\/\\/www.instagram.com\\/a-film-festival\\/"]}</script>
<script src="https://films.example/wp-content/player.js"></script>
</head><body>
<a href="https://www.youtube.com/watch?v=dQw4w9WgXcQ">Our trailer</a>
<div data-lightbox='{"type":"video","url":"https://player.vimeo.com/video/76979871?autoplay=1&#038;loop=1#t="}'></div>
<div data-settings="{&quot;url&quot;:&quot;https:\\/\\/player.vimeo.com\\/video\\/76979871?color&amp;title=1#t=&quot;}"></div>
<img src="https://i.vimeocdn.com/video/1.jpg">
</body></html>"""


def test_a_page_that_plays_one_video_from_another_site_is_that_video(lookups, pages):
    answers, _ = lookups
    pages["https://films.example/film/a-film/"] = VIMEO_LIGHTBOX
    # Vimeo refuses a player kept to the pages that embed it unless it is asked from such a page: yt-dlp is told the
    # page in the link, which stays the video's link.
    player = smuggle_url("https://player.vimeo.com/video/76979871", {"referer": "https://films.example/film/a-film/"})
    answers[player] = {"id": "76979871", "extractor_key": "Vimeo", "webpage_url": player, "title": "A film"}
    source = YtDlpSource()

    link = source.resolve("https://films.example/film/a-film/")
    # Its player's link, without the player's options; the page's links and profiles elsewhere are not its player.
    assert (link.kind, link.slug, link.site, link.url) == (LinkKind.VIDEO, "vimeo-76979871", "Vimeo", player)
    assert unsmuggle_url(link.url) == ("https://player.vimeo.com/video/76979871", {"referer": "https://films.example/film/a-film/"})


def test_a_page_that_plays_a_video_from_another_site_hands_its_player_link_on_as_it_is(lookups, pages):
    answers, _ = lookups
    pages["https://news.example/story/"] = '<div data-video="https://www.dailymotion.com/embed/video/x8abc12"></div>'
    answers["https://www.dailymotion.com/embed/video/x8abc12"] = {
        "id": "x8abc12", "extractor_key": "Dailymotion", "webpage_url": "https://www.dailymotion.com/video/x8abc12", "title": "A clip",
    }

    link = YtDlpSource().resolve("https://news.example/story/")
    assert (link.slug, link.url) == ("dailymotion-x8abc12", "https://www.dailymotion.com/video/x8abc12")


def test_a_page_that_plays_several_videos_is_none_of_them(lookups, pages):
    pages["https://films.example/films/"] = (
        '<div data-video="https://player.vimeo.com/video/1"></div><div data-video="https://player.vimeo.com/video/2"></div>'
    )

    assert YtDlpSource().resolve("https://films.example/films/") is None


def test_playlists_resolve_to_collections_but_are_not_videos(lookups):
    answers, _ = lookups
    answers["https://www.youtube.com/playlist?list=PL1"] = {
        "_type": "playlist", "id": "PL1", "extractor_key": "YoutubeTab", "title": "A playlist", "uploader": "A Channel",
    }
    source = YtDlpSource()
    link = source.resolve("https://www.youtube.com/playlist?list=PL1")
    assert (link.kind, link.slug, link.title) == (LinkKind.COLLECTION, "PL1", "A playlist")
    with pytest.raises(runner.YtDlpError, match="not a single video"):
        source.video_details("https://www.youtube.com/playlist?list=PL1")


def test_playback_hands_the_page_to_ytdlp_with_its_sites_cookies_file(ytdlp_dir):
    from sources import cookies

    source = YtDlpSource()
    playback = source.video_playback(slug="x", url="https://www.youtube.com/watch?v=x")
    assert playback.kind is PlaybackKind.YTDLP
    assert playback.url == "https://www.youtube.com/watch?v=x"
    assert "--cookies" not in playback.command

    cookies.store_site_cookies("youtube", ["#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tabc"])
    command = source.video_playback(slug="x", url="https://www.youtube.com/watch?v=x").command
    assert command[command.index("--cookies") + 1] == str(cookies.site_cookies_path("youtube"))
    # Another Site signs in with its own cookies file, or none.
    assert "--cookies" not in source.video_playback(slug="x", url="https://www.twitch.tv/videos/1").command
    assert "--cookies" not in source.video_playback(
        slug="x", url="https://www.youtube.com/watch?v=x", use_cookies=False,
    ).command


REDDIT_POST = "https://www.reddit.com/r/homeassistant/comments/1abcdef/a_post/"
REDDIT_INFO = {"_type": "video", "id": "1abcdef", "extractor_key": "Reddit", "webpage_url": REDDIT_POST, "title": "A post"}
BLOCKED = "[Reddit] 1abcdef: Your IP address is unable to access the Reddit API"


@pytest.fixture
def blocking(monkeypatch, pages):
    """yt-dlp lookups that a Site answers only when yt-dlp poses as one of the browsers in ``letting[link]``."""
    calls: list[tuple[str, ...]] = []
    letting: dict[str, set[str]] = {}

    def run_json(*args, **_kwargs):
        calls.append(args)
        url = args[-1]
        posing = args[args.index("--impersonate") + 1] if "--impersonate" in args else None
        if url in letting and posing not in letting[url]:
            raise runner.YtDlpError(BLOCKED)
        if url == REDDIT_POST:
            return REDDIT_INFO
        if url.startswith("https://youtu"):
            return YOUTUBE_VIDEO
        raise runner.YtDlpError("[generic] Unsupported URL")

    monkeypatch.setattr(runner, "run_json", run_json)
    return letting, calls


def _posing(call: tuple[str, ...]) -> str | None:
    return call[call.index("--impersonate") + 1] if "--impersonate" in call else None


def test_a_site_that_turns_ytdlp_away_is_tried_again_as_a_browser_and_remembered(blocking, ytdlp_dir):
    from progress_plan import PlanTracker

    letting, calls = blocking
    letting[REDDIT_POST] = {"chrome", "firefox"}
    plan = PlanTracker()

    link = YtDlpSource().resolve(REDDIT_POST, plan)
    assert link.title == "A post"
    assert [_posing(call) for call in calls] == [None, "chrome"]
    # The retry is a step of its own, so the wait has its reason.
    retries = [(stage.label, stage.state) for stage in plan.snapshot().stages if stage.code == "ytdlp_as_browser"]
    assert retries == [("Reddit turned yt-dlp away: trying again as Chrome", "completed")]

    # From then on the Site is reached as a browser at once, also by downloads, and other Sites as they are.
    calls.clear()
    source = YtDlpSource()
    source.resolve(REDDIT_POST)
    assert len(calls) == 1 and calls[0][:2] == ("--impersonate", "chrome")
    command = source.video_playback(slug="x", url=REDDIT_POST).command
    assert command[command.index("--impersonate") + 1] == "chrome"
    assert "--impersonate" not in source.video_playback(slug="x", url="https://www.youtube.com/watch?v=x").command


def test_a_site_that_turns_chrome_away_too_is_tried_as_firefox(blocking, ytdlp_dir):
    from progress_plan import PlanTracker

    letting, calls = blocking
    letting[REDDIT_POST] = {"firefox"}
    plan = PlanTracker()
    assert YtDlpSource().resolve(REDDIT_POST, plan).title == "A post"
    assert [_posing(call) for call in calls] == [None, "chrome", "firefox"]
    retries = [(stage.label, stage.state) for stage in plan.snapshot().stages if stage.code == "ytdlp_as_browser"]
    assert retries == [
        ("Reddit turned yt-dlp away: trying again as Chrome", "failed"),
        ("Reddit turned yt-dlp away as Chrome: trying again as Firefox", "completed"),
    ]
    calls.clear()
    YtDlpSource().resolve(REDDIT_POST)
    assert [_posing(call) for call in calls] == ["firefox"]


def test_a_site_that_later_turns_its_learnt_browser_away_is_tried_the_other_ways(blocking, ytdlp_dir):
    letting, calls = blocking
    letting[REDDIT_POST] = {"firefox"}
    YtDlpSource().resolve(REDDIT_POST)

    # Some days the Site lets only Chrome through.
    letting[REDDIT_POST] = {"chrome"}
    calls.clear()
    assert YtDlpSource().resolve(REDDIT_POST).title == "A post"
    assert [_posing(call) for call in calls] == ["firefox", None, "chrome"]
    calls.clear()
    YtDlpSource().resolve(REDDIT_POST)
    assert [_posing(call) for call in calls] == ["chrome"]

    # And once it lets yt-dlp through as it is again, nothing is posed as any more.
    letting[REDDIT_POST] = {None}
    calls.clear()
    YtDlpSource().resolve(REDDIT_POST)
    assert [_posing(call) for call in calls] == ["chrome", None]
    calls.clear()
    YtDlpSource().resolve(REDDIT_POST)
    assert [_posing(call) for call in calls] == [None]


def test_a_site_that_turns_every_way_away_is_said_to_block_vodloft_and_keeps_what_was_learnt(blocking, ytdlp_dir):
    letting, calls = blocking
    letting[REDDIT_POST] = {"firefox"}
    YtDlpSource().resolve(REDDIT_POST)

    letting[REDDIT_POST] = set()
    calls.clear()
    with pytest.raises(runner.YtDlpError, match="^Reddit is blocking VODLoft: .* try again later"):
        YtDlpSource().resolve(REDDIT_POST)
    assert [_posing(call) for call in calls] == ["firefox", None, "chrome"]
    letting[REDDIT_POST] = {"firefox"}
    calls.clear()
    YtDlpSource().resolve(REDDIT_POST)
    assert [_posing(call) for call in calls] == ["firefox"]


BANDCAMP_ALBUM = "https://anthonyrother.bandcamp.com/album/suicide-error"
CLIENT_CHALLENGE = (
    "[Bandcamp:album] suicide-error: Got client challenge webpage response with chrome-152:windows-10; please report "
    "this issue on https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template."
)


def test_a_bandcamp_album_behind_a_client_challenge_is_read_as_firefox(monkeypatch, pages, ytdlp_dir):
    """Bandcamp's challenge page lets yt-dlp through as Firefox only; yt-dlp itself retries as Chrome."""
    from progress_plan import PlanTracker

    calls: list[tuple[str, ...]] = []
    album = {
        "_type": "playlist", "id": "suicide-error", "extractor_key": "BandcampAlbum", "title": "SUICIDE ERROR",
        "uploader": "Anthony Rother", "webpage_url": BANDCAMP_ALBUM,
        "entries": [{"id": "1", "url": "https://anthonyrother.bandcamp.com/track/one", "title": "One"}],
    }

    def run_json(*args, **_kwargs):
        calls.append(args)
        if _posing(args) != "firefox":
            raise runner.YtDlpError(CLIENT_CHALLENGE)
        return album

    monkeypatch.setattr(runner, "run_json", run_json)
    plan = PlanTracker()
    link = YtDlpSource().resolve(BANDCAMP_ALBUM, plan)
    assert (link.kind, link.title) == (LinkKind.COLLECTION, "SUICIDE ERROR")
    assert [_posing(call) for call in calls[:3]] == [None, "chrome", "firefox"]
    assert [stage.label for stage in plan.snapshot().stages if stage.code == "ytdlp_as_browser"] == [
        "Bandcamp turned yt-dlp away: trying again as Chrome",
        "Bandcamp turned yt-dlp away as Chrome: trying again as Firefox",
    ]
    # Its downloads go as Firefox too.
    command = YtDlpSource().video_playback(slug="x", url="https://anthonyrother.bandcamp.com/track/one").command
    assert command[command.index("--impersonate") + 1] == "firefox"


def test_a_block_that_asks_for_an_account_keeps_ytdlps_words(monkeypatch, pages, ytdlp_dir):
    """Signing in may get past it, so the error still says how."""
    signed_out = "[Reddit] 1abcdef: Account authentication is required. Use --cookies-from-browser or --cookies"
    monkeypatch.setattr(runner, "run_json", lambda *args, **kwargs: (_ for _ in ()).throw(runner.YtDlpError(signed_out)))
    with pytest.raises(runner.YtDlpError, match="Account authentication is required"):
        YtDlpSource().resolve(REDDIT_POST)


@pytest.mark.parametrize(("message", "is_block"), [
    ("[Bandcamp:album] suicide-error: Got client challenge webpage response with chrome-152:windows-10; please report "
     "this issue on https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template.", True),
    ("[facebook] 123: Got client challenge response", True),
    ("[generic] page: Got HTTP Error 403 caused by Cloudflare anti-bot challenge; try again with --impersonate", True),
    ("[RumbleEmbed] v6abc: Unable to download webpage: HTTP Error 403: Forbidden", True),
    ("[TikTok] 7: Your IP address is blocked from accessing this post", True),
    ("[yandexmusic] 1: YandexMusic asks you to solve a CAPTCHA", True),
    (BLOCKED, True),
    # Not a block: the video, a country, a rate limit, or an id that happens to hold 403.
    ("[youtube] x403y: Video unavailable", False),
    ("[ARD] 1: This video is geo-blocked", False),
    ("[vimeo] 1: You are being rate-limited, try again later", False),
    ("[youtube] abc: Sign in to confirm you're not a bot. Use --cookies-from-browser or --cookies", False),
])
def test_what_counts_as_a_site_turning_ytdlp_away(message, is_block):
    from sources.ytdlp import impersonation

    assert impersonation.blocked(message) is is_block


def test_another_ytdlp_tries_the_site_its_own_way_again(blocking, ytdlp_dir):
    letting, calls = blocking
    letting[REDDIT_POST] = {"chrome"}
    YtDlpSource().resolve(REDDIT_POST)

    # An update of yt-dlp that gets past the block itself.
    ytdlp_dir.mkdir(parents=True, exist_ok=True)
    runner.updated_program_path().write_text("a newer yt-dlp")
    letting.clear()
    calls.clear()
    YtDlpSource().resolve(REDDIT_POST)
    assert len(calls) == 1 and "--impersonate" not in calls[0]


def test_only_a_blocked_run_is_tried_again_and_a_failed_retry_keeps_its_error(lookups, ytdlp_dir, monkeypatch):
    answers, calls = lookups
    source = YtDlpSource()
    # A link yt-dlp does not know is not a block.
    assert source.resolve("https://example.com/nothing-here") is None
    assert not any("--impersonate" in call for call in calls)

    tried: list[tuple[str, ...]] = []

    def refused(*args, **_kwargs):
        tried.append(args)
        raise runner.YtDlpError(BLOCKED if "--impersonate" not in args else "something else")

    monkeypatch.setattr(runner, "run_json", refused)
    with pytest.raises(runner.YtDlpError, match="unable to access the Reddit API"):
        YtDlpSource().resolve(REDDIT_POST)
    assert [("--impersonate" in args) for args in tried] == [False, True]
    # Nothing was learnt: the next lookup starts its own way again.
    tried.clear()
    with pytest.raises(runner.YtDlpError):
        YtDlpSource().resolve(REDDIT_POST)
    assert "--impersonate" not in tried[0]


def test_the_users_own_impersonation_wins(blocking, ytdlp_dir):
    from sources.ytdlp_options import call_options

    letting, calls = blocking
    letting[REDDIT_POST] = {"chrome"}
    YtDlpSource().resolve(REDDIT_POST)
    with call_options(("--impersonate", "safari")):
        command = YtDlpSource().video_playback(slug="x", url=REDDIT_POST).command
    assert command.count("--impersonate") == 1
    assert command[command.index("--impersonate") + 1] == "safari"


class _Release:
    """The two files yt-dlp publishes with a release: its program and their checksums."""

    def __init__(self, program: bytes, *, checksum_of: bytes | None = None):
        self.program = program
        self.checksum = hashlib.sha256(program if checksum_of is None else checksum_of).hexdigest()

    def get(self, url, **_kwargs):
        release = self

        class Response:
            text = f"{release.checksum}  yt-dlp\n{'0' * 64}  yt-dlp.exe\n"

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def raise_for_status(self):
                pass

            def iter_content(self, _size):
                yield release.program

        assert url in (runner.RELEASE_URL, runner.CHECKSUMS_URL)
        return Response()


def test_the_updated_release_replaces_the_shipped_ytdlp(ytdlp_dir, monkeypatch):
    assert runner.program()[1:] == ("-m", "yt_dlp")
    assert runner.update_due()

    monkeypatch.setattr(runner.requests, "get", _Release(b"release").get)
    monkeypatch.setattr(runner, "version", lambda prog=None: "2026.10.21")
    status = YtDlpSource().update_program()

    assert (ytdlp_dir / "yt-dlp").read_bytes() == b"release"
    assert runner.program() == (sys.executable, str(ytdlp_dir / "yt-dlp"))
    assert status.version == "2026.10.21"
    assert status.last_update_at is not None and status.last_update_error is None
    assert not runner.update_due()
    assert runner.update_due(datetime.now(timezone.utc) + timedelta(days=8))


def test_a_release_that_does_not_match_its_checksum_is_not_used(ytdlp_dir, monkeypatch):
    monkeypatch.setattr(runner.requests, "get", _Release(b"tampered", checksum_of=b"release").get)
    monkeypatch.setattr(runner, "version", lambda prog=None: "2026.10.21")

    with pytest.raises(runner.YtDlpError, match="checksum"):
        runner.update()

    assert not (ytdlp_dir / "yt-dlp").exists()
    assert list(ytdlp_dir.glob(".yt-dlp-*")) == []
    assert runner.last_update()[1] == "The downloaded yt-dlp release does not match its published checksum"


def test_a_failed_update_keeps_the_current_ytdlp_and_says_why(ytdlp_dir, monkeypatch):
    def offline(*_args, **_kwargs):
        raise OSError("the network is down")

    monkeypatch.setattr(runner.requests, "get", offline)
    with pytest.raises(OSError):
        runner.update()
    assert not (ytdlp_dir / "yt-dlp").exists()
    assert list(ytdlp_dir.glob(".yt-dlp-*")) == []
    assert runner.last_update() == (None, "the network is down")


def test_profile_formats_map_to_ytdlp_options():
    from downloader.ytdlp import resolve_ytdlp_source, ytdlp_format_options

    video = ytdlp_format_options("format_720p", audio_only=False)
    assert video[video.index("-S") + 1].startswith("res:720,")
    assert "--merge-output-format" in video
    audio = ytdlp_format_options("format_audio_only", audio_only=True)
    assert audio[audio.index("--audio-format") + 1] == "m4a"

    source = resolve_ytdlp_source("https://x", command=("yt-dlp",), preferred_format="format_4k", audio_only=False)
    assert (source.extension, source.ytdlp_command[0], source.use_hls) == ("mp4", "yt-dlp", False)
    assert resolve_ytdlp_source("https://x", command=("yt-dlp",), preferred_format="format_audio_only", audio_only=True).extension == "m4a"
    with pytest.raises(DownloadError, match="HLS"):
        resolve_ytdlp_source("https://x", command=("yt-dlp",), preferred_format="format_hls", audio_only=True)


def _option(options, name):
    return options[options.index(name) + 1]


def test_quality_choices_map_to_yt_dlp_formats():
    from downloader.ytdlp import YtdlpQuality, resolve_ytdlp_source, ytdlp_format_options

    # Up to 1440p, AV1 then H.264, MKV, Dutch audio.
    quality = YtdlpQuality(video_codecs=("av1", "h264"), container="mkv", audio_codec="opus", audio_language="nl")
    options = ytdlp_format_options("format_1440p", audio_only=False, quality=quality)
    allowed = "[vcodec~='^(av0?1|avc|h264)']"
    assert _option(options, "-f") == (
        f"bv*{allowed}+ba[language^=nl]/bv*{allowed}+ba/b{allowed}/bv*+ba[language^=nl]/bv*+ba/b"
    )
    assert _option(options, "-S") == "res:1440,vcodec:av01,acodec:opus"
    assert (_option(options, "--merge-output-format"), _option(options, "--remux-video")) == ("mkv", "mkv")

    # Skipping instead of taking the best version leaves out the fallbacks.
    strict = ytdlp_format_options("format_8k", audio_only=False, quality=YtdlpQuality(video_codecs=("vp9",), strict=True, prefer_small=True))
    assert _option(strict, "-f") == "bv*[vcodec~='^(vp0?9)']+ba/b[vcodec~='^(vp0?9)']"
    assert _option(strict, "-S") == "res:4320,vcodec:vp9,acodec:aac,+size,+br"

    opus = resolve_ytdlp_source("https://x", command=("yt-dlp",), preferred_format="format_audio_only", audio_only=True,
                                quality=YtdlpQuality(audio_format="opus", audio_language="de"))
    assert opus.extension == "opus"
    assert _option(opus.ytdlp_command, "-f") == "ba[acodec=opus][language^=de]/ba[acodec=opus]/ba[language^=de]/ba/b"
    assert _option(opus.ytdlp_command, "--audio-format") == "opus"
    video = resolve_ytdlp_source("https://x", command=("yt-dlp",), preferred_format="format_360p", audio_only=False, quality=YtdlpQuality(container="mkv"))
    assert (video.extension, video.format_downloaded) == ("mkv", "up to 360p")
    with pytest.raises(DownloadError):
        YtdlpQuality(video_codecs=("h264", "h264"))
    with pytest.raises(DownloadError):
        YtdlpQuality(audio_language="nl; rm -rf")


def test_a_video_without_an_allowed_codec_says_so(fake_ytdlp, tmp_path):
    from downloader.ytdlp import _error

    error = _error(["ERROR: [youtube] x: Requested format is not available. Use --list-formats for a list of available formats"])
    assert "none of the allowed video codecs" in str(error)


FAKE_YTDLP = textwrap.dedent('''
    import pathlib, sys
    args = sys.argv[1:]
    url = args[-1]
    if "drm" in url:
        print("ERROR: [site] 1: This video is DRM protected")
        sys.exit(1)
    if "gone" in url:
        print("ERROR: [youtube] x: Video unavailable")
        sys.exit(1)
    if "huge" in url:
        print("[download] File is larger than max-filesize (5000 bytes > 100 bytes). Aborting.")
        sys.exit(0)
    if "/stream" in url:
        # A live stream: yt-dlp would record it from now until it ends, saying nothing more.
        # yt-dlp flushes every line it prints.
        print("[vodloft-live] " + ("is_live" if "live" in url else "was_live"), flush=True)
        if "live" in url:
            import time
            time.sleep(60)
    work = pathlib.Path(args[args.index("-P") + 1])
    srt = "1\\n00:00:01,000 --> 00:00:02,000\\n{}\\n\\n"
    if "--skip-download" in args:
        # The second run, for auto-generated subtitles only.
        assert "--write-auto-subs" in args and "--write-subs" not in args
        (work / "auto.nl.srt").write_text(srt.format("Automatisch"))
        (work / "auto.fr.srt").write_text(srt.format("Automatique"))
        sys.exit(0)
    template = args[args.index("--progress-template") + 1].removeprefix("download:")
    for done in (10, 50, 100):
        print(template.replace("%(progress.downloaded_bytes)s", str(done)).replace("%(progress.total_bytes)s", "100").replace("%(progress.total_bytes_estimate)s", "NA"))
    for done in (5, 20):
        print(template.replace("%(progress.downloaded_bytes)s", str(done)).replace("%(progress.total_bytes)s", "20").replace("%(progress.total_bytes_estimate)s", "NA"))
    print("[Merger] Merging formats")
    (work / "media.mp4").write_bytes(b"x" * 120)
    if "--write-subs" in args and "subs" in url:
        (work / "media.en.vtt").write_text("WEBVTT\\n\\n00:00:01.000 --> 00:00:02.000\\nHello\\n")
        (work / "media.nl.srt").write_text("1\\n00:00:01,000 --> 00:00:02,000\\nHallo\\n\\n")
        (work / "media.live_chat.json").write_text("{}")
        (work / "media.de.vtt").write_text("not a subtitle")
    if "--write-subs" in args and "langs" in url:
        for language in ("en-US", "en", "nl", "de"):
            (work / f"media.{language}.srt").write_text(srt.format(language))
    if "--sponsorblock-mark" in args:
        import json
        assert args.index("--sponsorblock-mark") < args.index("--")
        found = [
            {"category": "sponsor", "start_time": 30.0, "end_time": 90.5, "title": "Sponsor", "type": "skip"},
            {"category": "intro", "start_time": 0, "end_time": 12.25, "title": "Intro", "type": "skip"},
            {"category": "poi_highlight", "start_time": 300.0, "end_time": 301.0, "title": "Highlight", "type": "poi"},
        ]
        print("[vodloft-sponsorblock] " + json.dumps(found if "segments" in url else None))
    if "--write-info-json" in args:
        (work / "media.info.json").write_text('{"id": "x", "title": "Video"}')
    if "--remove-chapters" in args:
        import json
        chapters = [
            {"title": "Intro", "start_time": 0, "end_time": 15.5},
            {"title": "The story", "start_time": 15.5, "end_time": 600.0},
            {"title": "Sponsor: Example", "start_time": 600.0, "end_time": 660.0},
        ]
        print("[vodloft-chapters] " + json.dumps(chapters))
    if "360p" in url:
        if "throttled" in url:
            print("WARNING: [youtube] x: n challenge solving failed: Some formats may be missing.")
        print("[vodloft-video] 640 360 avc1.42001E")
    if "empty-subtitle" in url:
        # yt-dlp goes on after a subtitle it could not fetch (--ignore-errors), but still ends with an error.
        print("[info] Writing video subtitles to: " + str(work / "media.en-auto.srt"))
        print("ERROR: Did not get any data blocks")
    print("[vodloft-file] " + str(work / "media.mp4"))
    if "empty-subtitle" in url:
        sys.exit(1)
''')


@pytest.fixture
def fake_ytdlp(tmp_path):
    script = tmp_path / "fake_ytdlp.py"
    script.write_text(FAKE_YTDLP)
    return (sys.executable, str(script))


def test_ytdlp_options_report_progress_across_streams(fake_ytdlp, tmp_path):
    from downloader.ytdlp import download_ytdlp

    seen = []
    result = download_ytdlp("https://x/video", str(tmp_path / "out.mp4"), command=fake_ytdlp, progress=seen.append)
    assert (tmp_path / "out.mp4").read_bytes() == b"x" * 120
    assert result.bytes_downloaded == 120
    assert [p.bytes_downloaded for p in seen] == [10, 50, 100, 105, 120, 120]
    assert seen[3].total_bytes == 120
    assert not (tmp_path / "out.mp4.ytdlp").exists()


def test_ytdlp_errors_say_what_went_wrong(fake_ytdlp, tmp_path):
    from downloader.ytdlp import download_ytdlp

    with pytest.raises(EncryptedMediaError, match="protected by DRM"):
        download_ytdlp("https://x/drm", str(tmp_path / "a.mp4"), command=fake_ytdlp)
    with pytest.raises(MediaUnavailableError, match="Video unavailable"):
        download_ytdlp("https://x/gone", str(tmp_path / "b.mp4"), command=fake_ytdlp)
    with pytest.raises(FileTooLargeError, match="larger than the largest file allowed"):
        download_ytdlp("https://x/huge", str(tmp_path / "c.mp4"), command=fake_ytdlp)
    assert list(tmp_path.glob("*.mp4*")) == []


def test_a_stream_that_is_still_live_is_not_recorded(fake_ytdlp, tmp_path):
    from downloader.ytdlp import download_ytdlp

    started = time.monotonic()
    with pytest.raises(MediaLiveError, match="live right now"):
        download_ytdlp("https://x/stream-live", str(tmp_path / "a.mp4"), command=fake_ytdlp)
    assert time.monotonic() - started < 30
    assert list(tmp_path.glob("*.mp4*")) == []
    # A stream that has ended downloads like any video.
    assert download_ytdlp("https://x/stream-ended", str(tmp_path / "b.mp4"), command=fake_ytdlp).bytes_downloaded == 120


def test_a_throttled_360p_video_is_refused_but_a_video_that_only_has_360p_is_kept(fake_ytdlp, tmp_path):
    from downloader.errors import ThrottledError
    from downloader.ytdlp import download_ytdlp, resolve_ytdlp_source

    with pytest.raises(ThrottledError) as refused:
        download_ytdlp("https://x/360p-throttled", str(tmp_path / "a.mp4"), command=fake_ytdlp, throttle_guard=True)
    assert refused.value.height == 360
    assert list(tmp_path.glob("a.mp4*")) == []
    # Nothing held back: the video has nothing better.
    assert download_ytdlp("https://x/360p", str(tmp_path / "b.mp4"), command=fake_ytdlp, throttle_guard=True).video.height == 360
    # The try that keeps what it gets.
    assert download_ytdlp("https://x/360p-throttled", str(tmp_path / "c.mp4"), command=fake_ytdlp).video.height == 360

    def guard(preferred_format, *, audio_only=False):
        return resolve_ytdlp_source(
            "https://x", command=("yt-dlp",), preferred_format=preferred_format, audio_only=audio_only, throttle_guard=True,
        ).ytdlp_throttle_guard

    assert guard("format_1080p") and guard("format_4k")
    assert not guard("format_360p") and not guard("format_audio_only", audio_only=True) and not guard("format_hls")


def test_a_canceled_ytdlp_download_stops_it(fake_ytdlp, tmp_path):
    from downloader.errors import DownloadCanceled
    from downloader.ytdlp import download_ytdlp

    with pytest.raises(DownloadCanceled):
        download_ytdlp("https://x/video", str(tmp_path / "c.mp4"), command=fake_ytdlp, should_cancel=lambda: True)
    assert list(tmp_path.glob("c.mp4*")) == []


class ToolSource(Source):
    id = "tool"
    name = "Tool"
    domains = ("tool.example",)
    features = frozenset({Feature.PROGRAM_UPDATES})

    def __init__(self, *, due=True, fails=False):
        self.due, self.fails, self.updates = due, fails, 0

    def resolve(self, url, plan=None):
        return None

    def episode_media(self, **_kwargs):
        raise NotImplementedError

    def movie_playback(self, **_kwargs):
        raise NotImplementedError

    def program_status(self):
        return ProgramStatus(name="tool", version=f"v{self.updates}")

    def program_update_due(self):
        return self.due

    def update_program(self):
        if self.fails:
            raise RuntimeError("release server said no")
        self.updates += 1
        return self.program_status()


@pytest.fixture
def tool_sources(monkeypatch):
    monkeypatch.setattr(registry, "_sources", {})
    return registry.register(ToolSource()), registry.register(type("Plain", (ToolSource,), {
        "id": "plain", "name": "Plain", "features": frozenset(),
    })())


@pytest.fixture
def client(tool_sources, monkeypatch):
    from backend.api.endpoints.sources import router as source_router_module

    @contextmanager
    def db_session():
        yield None

    monkeypatch.setattr(source_router_module, "db_session", db_session)
    app = FastAPI()
    app.include_router(source_router_module.router, prefix="/api/v1")
    app.add_exception_handler(SourceRequestError, source_request_error_handler)
    with TestClient(app) as test_client:
        yield test_client


def test_the_program_endpoints(client, tool_sources):
    tool, _ = tool_sources
    assert client.get("/api/v1/sources/tool/program").json()["version"] == "v0"
    assert client.post("/api/v1/sources/tool/program/update").json()["version"] == "v1"
    tool.fails = True
    failed = client.post("/api/v1/sources/tool/program/update")
    assert failed.status_code == 502
    assert "release server said no" in failed.json()["detail"]

    assert client.get("/api/v1/sources/plain/program").status_code == 404
    assert client.get("/api/v1/sources/nope/program").status_code == 404


def test_the_weekly_update_only_updates_sources_that_are_due(tool_sources):
    from task_manager.tasks.workers.update_source_programs.service import run_update_source_programs

    tool, _ = tool_sources
    assert run_update_source_programs().summary == "Updated tool v1"
    tool.due = False
    assert run_update_source_programs().summary == "Everything is up to date"
    tool.due, tool.fails = True, True
    with pytest.raises(RuntimeError, match="Could not update Tool"):
        run_update_source_programs()


def test_ytdlp_writes_each_uploaded_subtitle_as_srt(fake_ytdlp, tmp_path):
    from downloader.ytdlp import download_ytdlp

    keep = tmp_path / "keep"
    keep.mkdir()
    result = download_ytdlp("https://x/subs", str(tmp_path / "out.mp4"), command=fake_ytdlp, subtitles_dir=keep)
    languages = {subtitle.language: subtitle.path for subtitle in result.subtitles}
    assert sorted(languages) == ["en", "nl"]
    assert open(languages["en"], encoding="utf-8").read() == "1\n00:00:01,000 --> 00:00:02,000\nHello\n\n"
    assert "Hallo" in open(languages["nl"], encoding="utf-8").read()


def test_ytdlp_keeps_the_listed_languages_in_order_and_adds_auto_generated_tracks(fake_ytdlp, tmp_path):
    from downloader.plan import YtdlpSubtitles
    from downloader.ytdlp import download_ytdlp

    def run(subtitles, name):
        keep = tmp_path / name
        keep.mkdir()
        result = download_ytdlp("https://x/langs", str(tmp_path / f"{name}.mp4"), command=fake_ytdlp, subtitles_dir=keep, subtitles=subtitles)
        return [(item.language, item.auto_generated, open(item.path, encoding="utf-8").read().splitlines()[2]) for item in result.subtitles]

    # The language itself beats a regional variant, and the list's order is kept.
    assert run(YtdlpSubtitles(languages=("nl", "en")), "listed") == [("nl", False, "nl"), ("en", False, "en")]
    assert run(YtdlpSubtitles(languages=("fr", "en", "nl"), first_only=True), "first") == [("en", False, "en")]
    assert {item[0] for item in run(YtdlpSubtitles(), "every")} == {"en-US", "en", "nl", "de"}
    assert run(YtdlpSubtitles(languages=("nl",), auto_generated="always"), "always") == [
        ("nl", False, "nl"), ("nl", True, "Automatisch"),
    ]


def test_subtitle_options_ask_yt_dlp_for_the_listed_languages():
    from downloader.plan import YtdlpSubtitles
    from downloader.ytdlp import ytdlp_subtitle_options

    every = ytdlp_subtitle_options(YtdlpSubtitles())
    assert every[every.index("--sub-langs") + 1] == "all,-live_chat" and "--write-auto-subs" not in every
    listed = ytdlp_subtitle_options(YtdlpSubtitles(languages=("en", "pt-BR"), auto_generated="fallback"))
    assert listed[listed.index("--sub-langs") + 1] == "en(-[A-Za-z0-9]+)*,pt\\-BR(-[A-Za-z0-9]+)*"
    assert "--write-auto-subs" in listed
    # Always fetches auto-generated subtitles in a run of their own.
    assert "--write-auto-subs" not in ytdlp_subtitle_options(YtdlpSubtitles(languages=("en",), auto_generated="always"))


def test_a_subtitle_ytdlp_could_not_fetch_does_not_fail_the_download(fake_ytdlp, tmp_path):
    from downloader.ytdlp import download_ytdlp

    keep = tmp_path / "keep"
    keep.mkdir()
    result = download_ytdlp("https://x/empty-subtitle", str(tmp_path / "out.mp4"), command=fake_ytdlp, subtitles_dir=keep)
    assert result.bytes_downloaded == 120
    assert result.subtitles == ()


def test_ytdlp_without_a_subtitle_folder_asks_for_no_subtitles(fake_ytdlp, tmp_path):
    from downloader.ytdlp import download_ytdlp

    result = download_ytdlp("https://x/subs", str(tmp_path / "out.mp4"), command=fake_ytdlp)
    assert result.subtitles == ()


class _Head:
    def __init__(self, status: int):
        self.status = status
        self.urls: list[str] = []

    def __call__(self, url, **_kwargs):
        self.urls.append(url)
        return type("Response", (), {"status_code": self.status})()


@pytest.mark.parametrize("still", ["hqdefault.jpg", "sddefault.jpg", "mqdefault.jpg", "hqdefault.jpg?sqp=abc"])
def test_widest_still_uses_maxresdefault_when_youtube_has_it(monkeypatch, still):
    from sources.ytdlp import thumbnails
    head = _Head(200)
    monkeypatch.setattr(thumbnails, "_head", head)
    assert thumbnails.widest_still(f"https://i.ytimg.com/vi/dQw4w9WgXcQ/{still}") == "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg"


def test_widest_still_keeps_the_still_when_youtube_has_no_maxresdefault(monkeypatch):
    from sources.ytdlp import thumbnails
    monkeypatch.setattr(thumbnails, "_head", _Head(404))
    assert thumbnails.widest_still("https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg") == "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"


def test_widest_still_keeps_the_still_when_youtube_is_unreachable(monkeypatch):
    from sources.ytdlp import thumbnails

    def offline(*_args, **_kwargs):
        raise thumbnails.requests.ConnectionError("offline")

    monkeypatch.setattr(thumbnails, "_head", offline)
    assert thumbnails.widest_still("https://i.ytimg.com/vi_webp/dQw4w9WgXcQ/sddefault.webp") == "https://i.ytimg.com/vi_webp/dQw4w9WgXcQ/sddefault.webp"


def test_widest_stills_checks_many_stills_and_keeps_their_order(monkeypatch):
    from sources.ytdlp import thumbnails

    def head(url, **_kwargs):
        # Only the even videos have a maxresdefault still.
        return type("Response", (), {"status_code": 200 if int(url.split("/")[-2][-2:]) % 2 == 0 else 404})()

    monkeypatch.setattr(thumbnails, "_head", head)
    stills = [f"https://i.ytimg.com/vi/video0000{number:02d}/hqdefault.jpg" for number in range(40)]

    assert thumbnails.widest_stills([*stills, None, "https://example.com/a.jpg"]) == [
        still.replace("hqdefault", "maxresdefault") if number % 2 == 0 else still for number, still in enumerate(stills)
    ] + [None, "https://example.com/a.jpg"]


@pytest.mark.parametrize("url", [None, "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg", "https://yt3.ggpht.com/avatar=s900", "https://example.com/hqdefault.jpg"])
def test_widest_still_leaves_other_urls_alone(monkeypatch, url):
    from sources.ytdlp import thumbnails
    head = _Head(200)
    monkeypatch.setattr(thumbnails, "_head", head)
    assert thumbnails.widest_still(url) == url
    assert head.urls == []


def test_sponsorblock_choices_map_to_yt_dlp_options():
    from downloader.plan import YtdlpSponsorBlock
    from downloader.ytdlp import ytdlp_sponsorblock_options

    assert ytdlp_sponsorblock_options(YtdlpSponsorBlock()) == ()
    assert ytdlp_sponsorblock_options(YtdlpSponsorBlock(chapter=("intro",), cut=("sponsor", "selfpromo"))) == (
        "--sponsorblock-mark", "intro", "--sponsorblock-remove", "sponsor,selfpromo",
    )
    # Only chapters: nothing is cut.
    assert ytdlp_sponsorblock_options(YtdlpSponsorBlock(chapter=("outro", "poi_highlight"))) == (
        "--sponsorblock-mark", "outro,poi_highlight",
    )
    # Only cuts: nothing is marked.
    assert ytdlp_sponsorblock_options(YtdlpSponsorBlock(cut=("sponsor",))) == ("--sponsorblock-remove", "sponsor")


def test_the_highlight_and_viewer_chapters_cannot_be_cut_out():
    from downloader.plan import YtdlpSponsorBlock

    for category in ("poi_highlight", "chapter"):
        with pytest.raises(DownloadError):
            YtdlpSponsorBlock(cut=(category,))
    assert YtdlpSponsorBlock(chapter=("poi_highlight", "chapter"), cut=("hook",)).enabled


def test_your_own_options_come_before_vodlofts_own():
    from downloader.plan import YtdlpSponsorBlock
    from downloader.ytdlp import resolve_ytdlp_source

    source = resolve_ytdlp_source(
        "https://www.youtube.com/watch?v=x", command=("yt-dlp",), preferred_format="format_1080p", audio_only=False,
        sponsorblock=YtdlpSponsorBlock(cut=("sponsor",)), custom_options=("--concurrent-fragments", "4"),
    )
    command = source.ytdlp_command
    assert command[:3] == ("yt-dlp", "--concurrent-fragments", "4")
    assert command.index("-f") > command.index("--concurrent-fragments")
    assert command[-2:] == ("--sponsorblock-remove", "sponsor")
    assert source.ytdlp_sponsorblock == YtdlpSponsorBlock(cut=("sponsor",))


def test_ytdlp_reports_the_sponsorblock_segments_it_found(fake_ytdlp, tmp_path):
    from downloader.models import SponsorSegment
    from downloader.plan import YtdlpSponsorBlock
    from downloader.ytdlp import download_ytdlp

    sponsorblock = YtdlpSponsorBlock(chapter=("intro",), cut=("sponsor",))
    result = download_ytdlp(
        "https://x/segments", str(tmp_path / "out.mp4"), command=(*fake_ytdlp, "--sponsorblock-mark", "intro,poi_highlight"),
        sponsorblock=sponsorblock,
    )
    assert result.sponsorblock == (
        SponsorSegment("intro", 0.0, 12.25, "chapter"),
        SponsorSegment("sponsor", 30.0, 90.5, "cut"),
        SponsorSegment("poi_highlight", 300.0, 301.0, "chapter"),
    )
    # SponsorBlock had nothing for this video.
    empty = download_ytdlp(
        "https://x/plain", str(tmp_path / "plain.mp4"), command=(*fake_ytdlp, "--sponsorblock-mark", "intro,poi_highlight"),
        sponsorblock=sponsorblock,
    )
    assert empty.sponsorblock == ()
    # Not asked: not known.
    assert download_ytdlp("https://x/segments", str(tmp_path / "off.mp4"), command=fake_ytdlp).sponsorblock is None


def test_chapter_choices_map_to_yt_dlp_options():
    from downloader.plan import YtdlpChapters
    from downloader.ytdlp import resolve_ytdlp_source, ytdlp_chapter_options

    assert ytdlp_chapter_options(YtdlpChapters()) == ()
    assert ytdlp_chapter_options(YtdlpChapters(keep=True, cut=("^Intro$", "(?i)sponsor"))) == (
        "--embed-chapters", "--remove-chapters", "^Intro$", "--remove-chapters", "(?i)sponsor",
    )
    with pytest.raises(DownloadError):
        YtdlpChapters(cut=("(",))
    # An HLS bundle keeps the site's files as they are, and a part does not line up with the chapters.
    for format_, section in (("format_hls", None), ("format_1080p", (10.0, 20.0))):
        source = resolve_ytdlp_source(
            "https://www.youtube.com/watch?v=x", command=("yt-dlp",), preferred_format=format_, audio_only=False,
            chapters=YtdlpChapters(keep=True, cut=("Intro",)), section=section,
        )
        assert "--embed-chapters" not in source.ytdlp_command and "--remove-chapters" not in source.ytdlp_command
        # An HLS bundle still keeps its chapters, in its master playlist.
        assert source.ytdlp_chapters == YtdlpChapters(keep=format_ == "format_hls")


def test_ytdlp_reports_the_chapters_it_cut_out(fake_ytdlp, tmp_path):
    from downloader.models import CutChapter
    from downloader.plan import YtdlpChapters
    from downloader.ytdlp import download_ytdlp

    chapters = YtdlpChapters(cut=("^Intro$", "(?i)^sponsor"))
    result = download_ytdlp(
        "https://x/video", str(tmp_path / "out.mp4"), command=(*fake_ytdlp, "--remove-chapters", "^Intro$"),
        chapters=chapters,
    )
    assert result.cut_chapters == (CutChapter("Intro", 0.0, 15.5), CutChapter("Sponsor: Example", 600.0, 660.0))
    # Not asked: not known.
    assert download_ytdlp("https://x/video", str(tmp_path / "off.mp4"), command=fake_ytdlp).cut_chapters is None


def test_ytdlp_writes_the_info_file_when_asked(fake_ytdlp, tmp_path):
    from downloader.ytdlp import download_ytdlp

    keep = tmp_path / "keep"
    keep.mkdir()
    result = download_ytdlp("https://x/video", str(tmp_path / "out.mp4"), command=fake_ytdlp, info_json_dir=keep)
    assert result.info_json == str(keep / "media.info.json")
    assert (keep / "media.info.json").read_text() == '{"id": "x", "title": "Video"}'
    assert download_ytdlp("https://x/video", str(tmp_path / "off.mp4"), command=fake_ytdlp).info_json is None


def test_a_link_that_is_no_page_of_its_site_is_not_looked_up(lookups):
    answers, asked = lookups
    # yt-dlp's generic extractor would follow it to YouTube's recommended videos.
    answers["https://www.youtube.com/watch?v="] = {"_type": "playlist", "id": "recommended", "extractor_key": "YoutubeTab"}
    source = YtDlpSource()

    assert source.resolve("https://www.youtube.com/watch?v=") is None
    assert source.resolve("https://youtu.be/") is None
    assert not asked


@pytest.mark.parametrize(("message", "drm"), [
    ("ERROR: [youtube] aB3dRm_x9Qk: Sign in to confirm you're not a bot", False),
    ("ERROR: [youtube] x-DRM-y9Qk: HTTP Error 429: Too Many Requests", False),
    ("ERROR: [generic] Unable to download webpage: https://drm.example/video", False),
    ("ERROR: [site] 1: This video is DRM protected", True),
    ("ERROR: [youtube] aB3dRm_x9Qk: This video is DRM protected", True),
    ("ERROR: The requested site is known to use DRM protection. It will NOT be supported.", True),
])
def test_only_ytdlps_own_words_say_a_video_has_drm(message, drm):
    from downloader.ytdlp import is_drm_message

    assert is_drm_message(message) is drm


class _Answer:
    def __init__(self, status: int, text: str) -> None:
        self.status_code, self.text = status, text


def test_a_sites_page_turned_away_is_asked_for_again_as_a_browser_and_learnt_apart_from_ytdlp(monkeypatch, ytdlp_dir):
    """Bandcamp turns some servers away unless they come as Firefox, and shows them its challenge page instead."""
    from sources.ytdlp import impersonation, site_pages

    asked: list[str | None] = []
    page = '<title>Music | Tycho</title><meta property="og:title" content="Tycho &amp; Friends">'

    def plain(url, **kwargs):
        asked.append(None)
        return _Answer(403, "Forbidden")

    def as_browser(url, impersonate, **kwargs):
        asked.append(impersonate)
        return _Answer(200, page if impersonate == "firefox" else "<html><title>Client Challenge</title></html>")

    monkeypatch.setattr(site_pages.requests, "get", plain)
    monkeypatch.setattr(site_pages.browser_requests, "get", as_browser)

    assert site_pages.shared(site_pages.fetch("https://tycho.bandcamp.com/music")) == {"title": "Tycho & Friends"}
    assert asked == [None, "chrome", "firefox"]
    # The next page is asked for as Firefox at once, while yt-dlp's runs on the Site keep their own way.
    asked.clear()
    site_pages.fetch("https://tycho.bandcamp.com/music")
    assert asked == ["firefox"]
    assert impersonation.reach("bandcamp") == ()
