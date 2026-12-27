from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from backend.utils.episode import EpisodeIdentifierInfo
from xml.etree.ElementTree import Element

import pytest


def _episode():
    return SimpleNamespace(
        uuid="episode-uuid",
        slug="episode-1",
        title="Episode 1",
        description="Description",
        published_date=datetime(2026, 9, 1, tzinfo=timezone.utc),
        went_live_date=None,
        created_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
        duration=1800.0,
        thumbnail_landscape_path=None,
        thumbnail_square_path=None,
        thumbnail_portrait_path=None,
        episode_identifier_info=EpisodeIdentifierInfo.from_identifier("ep.1"),
        season=None,
    )


def _profile(mode: str):
    return SimpleNamespace(
        preferred_format="format_1080p",
        video_output_mode=mode,
        scope="collection",
        collection=SimpleNamespace(episode_identifier="numbered"),
    )


def _children(parent: Element, tag: str) -> list[Element]:
    return [child for child in parent if child.tag == tag]


@pytest.mark.parametrize(
    ("mode", "primary_type", "primary_suffix", "alternate_type", "alternate_suffix"),
    [
        ("audio_hls", "audio/mp4", "/audio.m4a", "application/x-mpegURL", "/video.m3u8"),
        ("audio_mp4", "audio/mp4", "/audio.m4a", "video/mp4", "/video.mp4"),
        ("mp4", "video/mp4", "/video.mp4", None, None),
        ("mp4_hls", "video/mp4", "/video.mp4", "application/x-mpegURL", "/video.m3u8"),
    ],
)
def test_rss_video_output_modes_use_stable_vodloft_urls(
        mode,
        primary_type,
        primary_suffix,
        alternate_type,
        alternate_suffix,
):
    from backend.api.endpoints.feeds.service import _append_item

    channel = Element("channel")
    _append_item(
        channel,
        media_base_url="https://vodloft.example/feeds/rss/token",
        episode=_episode(),
        profile=_profile(mode),
        settings=_profile(mode),
    )

    item = channel.find("item")
    assert item is not None
    enclosure = item.find("enclosure")
    assert enclosure is not None
    assert enclosure.attrib["type"] == primary_type
    assert urlsplit(enclosure.attrib["url"]).path.endswith(primary_suffix)
    # Audio gives its size at 128 kbit/s and 1080p MP4 video at 3 Mbit/s; the episode is half an hour long.
    assert enclosure.attrib["length"] == ("28800000" if primary_suffix.endswith(".m4a") else "675000000")

    alternates = _children(item, "podcast:alternateEnclosure")
    if alternate_type is None:
        assert alternates == []
    else:
        assert len(alternates) == 1
        assert alternates[0].attrib["type"] == alternate_type
        # An app may pass over an MP4 video that says it is empty; an HLS stream has no size.
        assert alternates[0].attrib["length"] == ("675000000" if alternate_type == "video/mp4" else "0")
        source = _children(alternates[0], "podcast:source")[0]
        assert urlsplit(source.attrib["uri"]).path.endswith(alternate_suffix)

    assert item.find("guid").text == "episode-uuid"


def test_mp4_video_in_the_stream_cache_gives_its_own_size(monkeypatch):
    from backend.api.endpoints.feeds import service

    monkeypatch.setattr(service, "get_cached_mp4_size", lambda key: {"episode-uuid-1080p": 123_456}.get(key))
    channel = Element("channel")
    service._append_item(
        channel,
        media_base_url="https://vodloft.example/feeds/rss/token",
        episode=_episode(),
        profile=_profile("audio_mp4"),
        settings=_profile("audio_mp4"),
        joined_height=1080,
        video_height=1080,
    )

    alternate = _children(channel.find("item"), "podcast:alternateEnclosure")[0]
    assert alternate.attrib["length"] == "123456"


def test_audio_only_uses_stable_m4a_without_video_alternate():
    from backend.api.endpoints.feeds.service import _append_item

    profile = SimpleNamespace(
        preferred_format="format_audio_only",
        video_output_mode=None,
        scope="collection",
        collection=SimpleNamespace(episode_identifier="numbered"),
    )
    channel = Element("channel")
    _append_item(
        channel,
        media_base_url="https://vodloft.example/feeds/rss/token",
        episode=_episode(),
        profile=profile,
        settings=profile,
    )

    enclosure = channel.find("item/enclosure")
    assert enclosure is not None
    assert enclosure.attrib == {
        "url": "https://vodloft.example/feeds/rss/token/episodes/episode-1/audio.m4a?v=site",
        "length": "28800000",
        "type": "audio/mp4",
    }
    assert not _children(channel.find("item"), "podcast:alternateEnclosure")


def test_feed_url_does_not_encode_video_delivery_mode():
    from backend.utils.feed_urls import build_rss_feed_url

    assert build_rss_feed_url(
        "https://vodloft.example/",
        token="token",
        collection_slug="collection",
    ) == "https://vodloft.example/feeds/rss/token/collection.xml"


def test_cached_mp4_path_uses_configured_stream_cache_root(monkeypatch, tmp_path):
    import backend.services.video_cache as cached_video

    monkeypatch.setattr(
        cached_video,
        "get_settings",
        lambda: SimpleNamespace(
            download_settings=SimpleNamespace(stream_cache_folder=tmp_path)
        ),
    )

    path = cached_video._cache_path("episode-uuid")

    assert path.parent == tmp_path / "video"
    assert path.suffix == ".mp4"


def test_stream_cache_cleanup_uses_configured_sliding_retention(monkeypatch, tmp_path):
    import backend.services.video_cache as cached_video

    video_root = tmp_path / "video"
    video_root.mkdir()
    expired = video_root / "expired.mp4"
    current = video_root / "current.mp4"
    expired.write_bytes(b"expired")
    current.write_bytes(b"current")
    os.utime(expired, (900, 900))
    os.utime(current, (950, 950))

    settings = SimpleNamespace(
        download_settings=SimpleNamespace(
            stream_cache_folder=tmp_path,
            stream_cache_retention_seconds=60,
        )
    )
    monkeypatch.setattr(cached_video, "get_settings", lambda: settings)
    monkeypatch.setattr(cached_video.time, "time", lambda: 1000)

    assert cached_video._is_current(current)
    assert not cached_video._is_current(expired)
    assert cached_video.cleanup_expired_stream_cache() == 1
    assert current.exists()
    assert not expired.exists()


def test_using_a_cached_mp4_keeps_it_without_changing_what_apps_see(monkeypatch, tmp_path):
    import backend.services.video_cache as cached_video
    from backend.api.endpoints.feeds.source_tracks import joined_mp4_response

    video_root = tmp_path / "video"
    video_root.mkdir()
    joined = video_root / "joined.mp4"
    joined.write_bytes(b"joined-video")
    os.utime(joined, (900, 900))
    settings = SimpleNamespace(
        download_settings=SimpleNamespace(stream_cache_folder=tmp_path, stream_cache_retention_seconds=60),
    )
    monkeypatch.setattr(cached_video, "get_settings", lambda: settings)

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.get("/video.mp4")(lambda: joined_mp4_response(joined, filename="e.mp4"))
    client = TestClient(app)
    first = client.get("/video.mp4", headers={"Range": "bytes=0-1"})
    # An app asks for later ranges with If-Range, which only gets the range while the file keeps its ETag.
    second = client.get("/video.mp4", headers={"Range": "bytes=2-5", "If-Range": first.headers["etag"]})
    assert second.status_code == 206
    assert second.content == b"ined"
    assert first.headers["last-modified"] == second.headers["last-modified"]
    assert joined.stat().st_mtime == 900
    # Playing it keeps it in the cache for another retention period.
    monkeypatch.setattr(cached_video.time, "time", lambda: 1000)
    os.utime(joined, (990, 900))
    assert cached_video._is_current(joined)
    assert cached_video.cleanup_expired_stream_cache() == 0


def test_cached_mp4_is_prepared_once_and_reused(monkeypatch, tmp_path):
    import backend.services.video_cache as cached_video

    target = tmp_path / "episode.mp4"
    calls = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        Path(command[-1]).write_bytes(b"prepared-video")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(cached_video, "_cache_path", lambda _uuid: target)
    monkeypatch.setattr(
        cached_video,
        "get_settings",
        lambda: SimpleNamespace(
            download_settings=SimpleNamespace(
                ffmpeg_path="ffmpeg",
                stream_cache_retention_seconds=7 * 24 * 60 * 60,
                stream_cache_folder=tmp_path,
            ),
            health=SimpleNamespace(min_free_disk_mb=0),
        ),
    )
    monkeypatch.setattr(cached_video.subprocess, "run", fake_run)

    first = cached_video.prepare_cached_mp4(
        "https://stream.dailywire.test/master.m3u8",
        episode_uuid="episode-uuid",
    )
    second = cached_video.prepare_cached_mp4(
        "https://stream.dailywire.test/new-master.m3u8",
        episode_uuid="episode-uuid",
    )

    assert first == target
    assert second == target
    assert target.read_bytes() == b"prepared-video"
    assert len(calls) == 1
    assert "+faststart" in calls[0]


def test_no_new_video_is_prepared_while_the_disk_is_almost_full(monkeypatch, tmp_path):
    import shutil
    from collections import namedtuple

    import backend.services.video_cache as cached_video

    monkeypatch.setattr(cached_video, "_cache_path", lambda _uuid: tmp_path / "video" / "episode.mp4")
    monkeypatch.setattr(cached_video, "get_settings", lambda: SimpleNamespace(
        download_settings=SimpleNamespace(
            ffmpeg_path="ffmpeg", stream_cache_retention_seconds=60, stream_cache_folder=tmp_path,
        ),
        health=SimpleNamespace(min_free_disk_mb=1024),
    ))
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage(100 * 1024 ** 3, 100 * 1024 ** 3, 200 * 1024 ** 2))
    calls = []
    monkeypatch.setattr(cached_video.subprocess, "run", lambda command, **_kwargs: calls.append(command))

    with pytest.raises(cached_video.VideoCacheError) as refused:
        cached_video.prepare_cached_mp4("https://stream.dailywire.test/master.m3u8", episode_uuid="episode-uuid")
    assert refused.value.status_code == 503
    assert "almost full" in refused.value.detail
    assert calls == []


def test_rss_head_response_has_matching_length_and_no_body():
    from backend.api.endpoints.feeds.router import _rss_response

    xml = b"<?xml version='1.0'?><rss />"
    response = _rss_response(xml, head_only=True)

    assert response.status_code == 200
    assert response.body == b""
    assert response.headers["content-length"] == str(len(xml))
    assert response.headers["content-type"] == "application/rss+xml; charset=utf-8"
    assert response.headers["cache-control"] == "no-store, no-cache, must-revalidate"


def test_uncached_mp4_head_does_not_start_or_claim_download():
    from backend.api.endpoints.feeds.router import _cached_mp4_head_response

    response = _cached_mp4_head_response(None, filename="episode.mp4")

    assert response.status_code == 200
    assert response.body == b""
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["accept-ranges"] == "bytes"
    assert "content-length" not in response.headers


def test_feed_and_stable_media_routes_accept_head_requests():
    from backend.api.endpoints.feeds.router import router

    expected_paths = {
        "/feeds/rss/{token}/{collection_slug}.xml",
        "/feeds/{profile_type}/{token}/episodes/{episode_slug}",
        "/feeds/{profile_type}/{token}/episodes/{episode_slug}/audio.m4a",
        "/feeds/{profile_type}/{token}/episodes/{episode_slug}/video.mp4",
        "/feeds/{profile_type}/{token}/episodes/{episode_slug}/video.m3u8",
        "/feeds/{profile_type}/{token}/episodes/{episode_slug}/hls/{asset_path:path}",
    }
    routes = {route.path: route for route in router.routes if route.path in expected_paths}

    assert set(routes) == expected_paths
    for route in routes.values():
        assert {"GET", "HEAD"}.issubset(route.methods)


def test_hls_parts_are_served_without_checking_the_whole_download_again(monkeypatch):
    """A player asks for a part every few seconds; checking every part of the download each time made
    the picture fall behind, so a part only needs the download VODLoft already knows."""
    from backend.services import stream_episodes as service

    def download(preferred_format, status, path, day):
        return SimpleNamespace(
            local_media_profile=SimpleNamespace(preferred_format=preferred_format), artifact_status=status,
            file_path=path, downloaded_at=datetime(2026, 11, day, tzinfo=timezone.utc), updated_at=None,
        )

    downloads = [
        download("format_audio_only", "available", "/a/episode.m4a", 12),
        download("format_hls", "missing", "/b/newer.m3u8", 11),
        download("format_hls", "available", "/c/episode.m3u8", 10),
    ]
    monkeypatch.setattr(service, "_episode_downloads", lambda s, profile, episode_id: downloads)

    def reconcile(*args, **kwargs):
        raise AssertionError("a part does not check the whole download")

    monkeypatch.setattr(service, "resolve_media_download_file", reconcile)
    monkeypatch.setattr(service, "_offered_episode", lambda s, profile, slug: SimpleNamespace(id=1))
    monkeypatch.setattr(service, "episode_settings", lambda profile, episode: _profile("audio_hls"))
    from backend.db.models.stream_profile import RssStreamProfile

    assert service.get_local_hls_master(None, RssStreamProfile(), "episode-1") == Path("/c/episode.m3u8")
    downloads.pop()
    assert service.get_local_hls_master(None, RssStreamProfile(), "episode-1") is None


def test_a_part_of_a_downloaded_hls_episode_is_served_for_the_profile_type_in_its_address(monkeypatch, tmp_path):
    from contextlib import nullcontext

    from backend.api.endpoints.feeds import router as feeds

    bundle = tmp_path / "episode"
    bundle.mkdir()
    (bundle / "part-1.ts").write_bytes(b"part")
    asked = []

    def stream_profile(s, profile_type, token):
        asked.append((profile_type, token))
        return SimpleNamespace(media_kinds=("hls",))

    monkeypatch.setattr(feeds, "db_session", lambda: nullcontext(None))
    monkeypatch.setattr(feeds, "_stream_profile", stream_profile)
    def checks_the_episode_media(*args):
        raise AssertionError("a part does not check the episode's media again")

    monkeypatch.setattr(feeds, "get_stream_episode", checks_the_episode_media)
    monkeypatch.setattr(feeds, "get_local_hls_master", lambda s, profile, slug: bundle / "video.m3u8")
    monkeypatch.setattr(feeds, "hls_asset_root", lambda master: bundle)

    response = feeds.episode_hls_asset("rss", "token", "episode", "part-1.ts")

    assert asked == [("rss", "token")]
    assert (Path(response.path), response.media_type) == (bundle / "part-1.ts", "video/mp2t")



@pytest.mark.parametrize(
    ("version", "served_from_site"),
    [("site", True), (None, False), ("5-10", False)],
)
def test_an_address_that_played_from_the_site_keeps_doing_so_after_the_download_lands(
        monkeypatch, tmp_path, version, served_from_site,
):
    """An app that started the episode from the Site knows that file's index, so the address it plays keeps serving
    the Site's file; the feed's new address serves the download."""
    from contextlib import contextmanager

    from fastapi.responses import FileResponse

    import backend.api.endpoints.feeds.router as feed_router
    import backend.services.stream_episodes as stream_episodes

    downloaded = tmp_path / "episode.m4a"
    downloaded.write_bytes(b"audio")
    profile = SimpleNamespace(media_kinds=("audio",))
    episode = SimpleNamespace(publish_status="published_final", slug="episode-1", source_key="youtube")

    @contextmanager
    def fake_db_session():
        yield SimpleNamespace()

    monkeypatch.setattr(feed_router, "db_session", fake_db_session)
    monkeypatch.setattr(feed_router, "_stream_profile", lambda _s, _type, _token: profile)
    monkeypatch.setattr(feed_router, "get_stream_episode", lambda _s, _profile, _slug: episode)
    monkeypatch.setattr(feed_router, "_save_feed_state", lambda _s: None)
    monkeypatch.setattr(feed_router, "get_local_download_for_episode", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(feed_router, "_resolved_download_path", lambda _s, _download: downloaded)
    monkeypatch.setattr(feed_router, "can_stream_from_source", lambda _profile, _episode: True)
    monkeypatch.setattr(stream_episodes, "can_stream_from_source", lambda _profile, _episode: True)
    monkeypatch.setattr(feed_router, "get_source", lambda _key: SimpleNamespace(has=lambda _feature: False))
    monkeypatch.setattr(
        feed_router, "get_source_stream_url", lambda _profile, _episode, **_kwargs: "https://site.example/audio",
    )

    response = feed_router.episode_audio("rss", "token", "episode-1", SimpleNamespace(method="GET"), v=version)

    if served_from_site:
        assert response.status_code == 302
        assert response.headers["location"] == "https://site.example/audio"
    else:
        assert isinstance(response, FileResponse)
        assert Path(response.path) == downloaded
