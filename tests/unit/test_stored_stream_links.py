"""A feed's Site links outlive a restart of VODLoft, so an app that plays an episode from its Site goes on playing it
instead of waiting for VODLoft to look the episode up again."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest


@pytest.fixture
def stream_cache(monkeypatch, tmp_path):
    from backend.api.endpoints.feeds import upstream

    settings = SimpleNamespace(download_settings=SimpleNamespace(stream_cache_folder=str(tmp_path)))
    monkeypatch.setattr(upstream, "get_settings", lambda: settings)
    return tmp_path


def _tracks(expires_at: float):
    from sources import MediaStream, MediaTracks

    return MediaTracks(
        video=(MediaStream("https://site.example/720", headers={"User-Agent": "x"}, expires_at=expires_at, height=720),),
        audio=MediaStream("https://site.example/audio", expires_at=expires_at, codecs="mp4a.40.2"),
    )


def _cache():
    from backend.api.endpoints.feeds.upstream import StoredLinkCache, seconds_until_expiry, stored_tracks, tracks_from_stored

    def kept_for(tracks):
        return 120 if tracks is None else seconds_until_expiry(stream.expires_at for stream in (*tracks.video, tracks.audio))

    return StoredLinkCache("tracks", kept_for, encode=stored_tracks, decode=tracks_from_stored)


def _no_lookup():
    raise AssertionError("a restart must not look the episode up again")


def test_links_found_before_a_restart_are_used_after_it(stream_cache):
    tracks = _tracks(time.time() + 6 * 60 * 60)
    assert _cache().get("episode-uuid", lambda: tracks) == tracks

    # A new cache, as after a restart, has them without a lookup.
    assert _cache().get("episode-uuid", _no_lookup) == tracks


def test_a_lookup_that_found_nothing_is_tried_again_after_a_restart(stream_cache):
    assert _cache().get("episode-uuid", lambda: None) is None

    tracks = _tracks(time.time() + 6 * 60 * 60)
    assert _cache().get("episode-uuid", lambda: tracks) == tracks


def test_links_that_ran_out_during_a_restart_are_looked_up_again(stream_cache):
    # Kept until 30 minutes before they expire, which has already passed.
    _cache().get("episode-uuid", lambda: _tracks(time.time() + 20 * 60))
    fresh = _tracks(time.time() + 6 * 60 * 60)

    assert _cache().get("episode-uuid", lambda: fresh) == fresh


def test_a_stream_keyed_by_url_and_kind_survives_a_restart(stream_cache):
    from sources import MediaStream
    from backend.api.endpoints.feeds.upstream import StoredLinkCache, seconds_until_expiry, stored_stream, stream_from_stored

    def cache():
        return StoredLinkCache(
            "streams", lambda stream: seconds_until_expiry([stream.expires_at]), encode=stored_stream, decode=stream_from_stored,
        )

    stream = MediaStream("https://site.example/audio", expires_at=time.time() + 6 * 60 * 60)
    cache().get(("https://site.example/watch", True), lambda: stream)

    assert cache().get(("https://site.example/watch", True), _no_lookup) == stream


def test_an_episode_played_as_the_sites_mp4_keeps_that_file_after_a_restart(monkeypatch, stream_cache):
    from backend.api.endpoints.feeds import source_tracks

    monkeypatch.setattr(source_tracks, "get_cached_mp4_path", lambda key: stream_cache / "joined.mp4")
    monkeypatch.setattr(source_tracks, "_file_streamed", {})
    monkeypatch.setattr(source_tracks, "_file_streamed_loaded", False)
    source_tracks.note_file_streamed("episode-uuid")

    # A restart forgets what was in memory.
    monkeypatch.setattr(source_tracks, "_file_streamed", {})
    monkeypatch.setattr(source_tracks, "_file_streamed_loaded", False)

    assert source_tracks.joined_mp4("episode-uuid", 1080) is None
    assert source_tracks.joined_mp4("other-episode", 1080) == stream_cache / "joined.mp4"
