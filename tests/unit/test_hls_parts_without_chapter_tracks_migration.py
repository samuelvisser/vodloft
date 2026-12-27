"""HLS downloads whose parts carry the chapter track yt-dlp wrote into each file lose it, so Apple's players play on
through each chapter."""
from __future__ import annotations

import asyncio
import importlib
import shutil
import subprocess

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from conftest import available_artifact, use_database

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

MIGRATION = "backend.db.background_migrations.versions.3c3460674918_hls_parts_without_chapter_tracks"
CHAPTERS = ";FFMETADATA1\n" + "".join(
    f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={start}\nEND={start + 3000}\ntitle=Chapter {start}\n" for start in (0, 3000)
)


class _Context:
    def raise_if_canceled(self):
        return None

    def update_progress(self, current, total, message=None):
        return None


@pytest.fixture
def factory():
    import backend.api.endpoints.collections.router  # noqa: F401  (loads every model first)
    from backend.db import Base

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    use_database(engine)
    yield sessionmaker(engine)
    engine.dispose()


def _with_chapters(source, tmp_path):
    chapters = tmp_path / "chapters.txt"
    chapters.write_text(CHAPTERS)
    target = source.with_name(f"chaptered-{source.name}")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(source), "-i", str(chapters), "-map", "0",
                    "-map_chapters", "1", "-c", "copy", str(target)], check=True)
    return target


def _split(source, directory):
    """Split a track into HLS parts as VODLoft did before: ffmpeg then copied the chapter track too."""
    directory.mkdir()
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-y", "-i", str(source), "-map", "0", "-c", "copy",
        "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod", "-hls_segment_type", "fmp4",
        "-hls_flags", "single_file", "-hls_segment_options", "use_editlist=0",
        "-hls_segment_filename", str(directory / "media.mp4"), str(directory / "playlist.m3u8"),
    ], check=True)


def _bundle(tmp_path):
    master = tmp_path / "episode.m3u8"
    assets = tmp_path / "episode.m3u8.assets"
    assets.mkdir()
    (assets / ".vodloft-hls-bundle").write_text("VODLoft local HLS bundle\n")
    video, audio = tmp_path / "video.mp4", tmp_path / "audio.m4a"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25", "-t", "6",
                    "-pix_fmt", "yuv420p", "-c:v", "libx264", "-g", "25", "-an", str(video)], check=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440", "-t", "6",
                    "-c:a", "aac", str(audio)], check=True)
    _split(_with_chapters(video, tmp_path), assets / "360p")
    _split(_with_chapters(audio, tmp_path), assets / "audio-0")
    master.write_text(
        "#EXTM3U\n#EXT-X-VERSION:7\n"
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Audio",DEFAULT=YES,AUTOSELECT=YES,URI="hls/audio-0/playlist.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=500000,RESOLUTION=640x360,AUDIO="audio"\nhls/360p/playlist.m3u8\n'
    )
    return master


def _download(session, master):
    from backend.db.models import Collection, Episode, LocalMediaProfile, Season
    from backend.db.models.media_download import EpisodeMediaDownload

    local = LocalMediaProfile(slug="hls", name="HLS", preferred_format="format_hls", output_template="/x/{{ episode }}.ext")
    collection = Collection(
        source_key="ytdlp", uuid="channel", slug="channel", title="Channel", description=None,
        sharing_url="https://www.youtube.com/@channel", membership_level="FREE", type="series",
        episode_identifier="numbered", author_name="A", author_slug="a",
    )
    season = Season(collection=collection, index=1, slug="channel-1", name="One")
    episode = Episode(
        source_key="ytdlp", uuid="video", type="episode", collection=collection, season=season, index=1,
        episode_identifier="ep.1", slug="video", title="Video", publish_status="published_final",
        sharing_url="https://www.youtube.com/watch?v=video",
    )
    session.add_all([local, collection, season, episode])
    session.flush()
    session.add(EpisodeMediaDownload(
        type="episode", media_item_id=episode.id, local_media_profile_id=local.id, file_path=str(master),
        **available_artifact(),
    ))
    session.commit()


def _streams(media):
    return subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(media)],
        check=True, capture_output=True, text=True,
    ).stdout.split()


def test_hls_parts_lose_the_chapter_track(factory, monkeypatch, tmp_path):
    module = importlib.import_module(MIGRATION)
    monkeypatch.setattr(module, "get_session", factory)
    master = _bundle(tmp_path)
    assets = tmp_path / "episode.m3u8.assets"
    video, audio = assets / "360p" / "media.mp4", assets / "audio-0" / "media.mp4"
    assert _streams(video) == ["video", "data"] and _streams(audio) == ["audio", "data"]
    # The part where the second chapter starts carries a piece of the chapter track.
    assert video.read_bytes().count(b"traf") > len(module._playlist(assets / "360p" / "playlist.m3u8")[2])
    sizes = {path: path.stat().st_size for path in assets.rglob("*")}
    with factory() as session:
        _download(session, master)

    asyncio.run(module.migrate(_Context()))

    # Only box names changed: every part stays where its playlist says, and still plays.
    assert _streams(video) == ["video"] and _streams(audio) == ["audio"]
    assert sizes == {path: path.stat().st_size for path in assets.rglob("*")}
    for playlist in (assets / "360p" / "playlist.m3u8", assets / "audio-0" / "playlist.m3u8"):
        media, _header, parts = module._playlist(playlist)
        with media.open("rb") as file:
            assert all(not module._part_pieces(file, offset, length, {2}) for offset, length in parts)
        probe = subprocess.run(["ffmpeg", "-v", "error", "-i", str(playlist), "-f", "null", "-"],
                               capture_output=True, text=True)
        assert probe.returncode == 0, probe.stderr

    # Running it again changes nothing.
    before = video.read_bytes(), audio.read_bytes()
    asyncio.run(module.migrate(_Context()))
    assert (video.read_bytes(), audio.read_bytes()) == before


def test_hls_parts_without_a_chapter_track_stay_as_they_are(factory, monkeypatch, tmp_path):
    module = importlib.import_module(MIGRATION)
    monkeypatch.setattr(module, "get_session", factory)
    video = tmp_path / "video.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25", "-t", "6",
                    "-pix_fmt", "yuv420p", "-c:v", "libx264", "-g", "25", "-an", str(video)], check=True)
    master = tmp_path / "episode.m3u8"
    assets = tmp_path / "episode.m3u8.assets"
    assets.mkdir()
    _split(video, assets / "360p")
    master.write_text("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=500000\nhls/360p/playlist.m3u8\n")
    before = (assets / "360p" / "media.mp4").read_bytes()
    with factory() as session:
        _download(session, master)

    asyncio.run(module.migrate(_Context()))

    assert (assets / "360p" / "media.mp4").read_bytes() == before
