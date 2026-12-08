"""The playlists of HLS downloads made from separate tracks declare the bitrate of their busiest part,
which Apple's players hold them to, and their downloads remember the rewritten file."""
from __future__ import annotations

import asyncio
import importlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from conftest import available_artifact, use_database

MIGRATION = "backend.db.background_migrations.versions.afa7547028ce_hls_playlists_declare_their_busiest_parts"

# The averages of the video and the audio, as downloads used to declare them.
YOUTUBE = """#EXTM3U
#EXT-X-VERSION:7
#EXT-X-INDEPENDENT-SEGMENTS
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Audio",DEFAULT=YES,AUTOSELECT=YES,URI="hls/audio-0/playlist.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subtitles",NAME="en",LANGUAGE="en",DEFAULT=YES,AUTOSELECT=YES,FORCED=NO,URI="hls/subtitles-0/playlist.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=773000,CODECS="avc1.640028,mp4a.40.2",RESOLUTION=1920x1080,AUDIO="audio",SUBTITLES="subtitles"
hls/1080p/playlist.m3u8
"""
# The Daily Wire's own values, which are no less than what its parts take.
DAILY_WIRE = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=5000000,AVERAGE-BANDWIDTH=2000000,RESOLUTION=1280x720
hls/720p/playlist.m3u8
"""


def _playlist(path, parts):
    """A byte-range playlist of parts, each with its length in seconds and its size."""
    path.parent.mkdir(parents=True)
    lines = ["#EXTM3U", '#EXT-X-MAP:URI="media.mp4",BYTERANGE="800@0"']
    offset = 800
    for seconds, size in parts:
        lines += [f"#EXTINF:{seconds},", f"#EXT-X-BYTERANGE:{size}@{offset}", "media.mp4"]
        offset += size
    path.write_text("\n".join([*lines, "#EXT-X-ENDLIST"]) + "\n")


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


def _downloads(session, paths) -> list[int]:
    from backend.db.models import Collection, Episode, LocalMediaProfile, Season
    from backend.db.models.media_download import EpisodeMediaDownload

    local = LocalMediaProfile(slug="hls", name="HLS", preferred_format="format_hls", output_template="/x/{{ episode }}.ext")
    collection = Collection(
        source_key="dailywire", uuid="show", slug="show", title="Show", description=None,
        sharing_url="https://www.dailywire.com/show/show", membership_level="FREE", type="series",
        episode_identifier="numbered", author_name="A", author_slug="a",
    )
    season = Season(collection=collection, index=1, slug="show-1", name="One")
    session.add_all([local, collection, season])
    session.flush()
    ids = []
    for index, path in enumerate(paths, start=1):
        episode = Episode(
            source_key="dailywire", uuid=str(path), type="episode", collection=collection, season=season, index=index,
            episode_identifier=f"ep.{index}", slug=f"ep-{index}", title=str(index), publish_status="published_final",
            sharing_url=f"https://www.dailywire.com/episode/{index}",
        )
        session.add(episode)
        session.flush()
        download = EpisodeMediaDownload(
            type="episode", media_item_id=episode.id, local_media_profile_id=local.id, file_path=str(path),
            **available_artifact(),
        )
        session.add(download)
        session.flush()
        ids.append(download.id)
    session.commit()
    return ids


def test_playlists_declare_their_busiest_parts(factory, monkeypatch, tmp_path):
    from backend.db.models.media_download import EpisodeMediaDownload

    module = importlib.import_module(MIGRATION)
    monkeypatch.setattr(module, "get_session", factory)
    youtube, daily_wire = tmp_path / "youtube.m3u8", tmp_path / "daily-wire.m3u8"
    youtube.write_text(YOUTUBE)
    daily_wire.write_text(DAILY_WIRE)
    # A busy start of 4 Mbit/s and a still picture after it; audio of 128 kbit/s at most.
    _playlist(tmp_path / "youtube.m3u8.assets" / "1080p" / "playlist.m3u8", [(12, 6_000_000), (12, 300_000), (12, 300_000)])
    _playlist(tmp_path / "youtube.m3u8.assets" / "audio-0" / "playlist.m3u8", [(6, 96_000), (6, 96_000), (6, 90_000)])
    _playlist(tmp_path / "daily-wire.m3u8.assets" / "720p" / "playlist.m3u8", [(6, 3_000_000), (6, 1_000_000)])
    with factory() as session:
        youtube_id, _daily_wire_id = _downloads(session, [youtube, daily_wire])

    asyncio.run(module.migrate(_Context()))

    repaired = YOUTUBE.replace("BANDWIDTH=773000,", "BANDWIDTH=4128000,AVERAGE-BANDWIDTH=1592001,")
    assert youtube.read_text() == repaired
    assert daily_wire.read_text() == DAILY_WIRE
    with factory() as session:
        download = session.get(EpisodeMediaDownload, youtube_id)
        assert download.artifact_size_bytes == youtube.stat().st_size
        assert download.artifact_stat_ino == str(youtube.stat().st_ino)

    # Running it again changes nothing.
    asyncio.run(module.migrate(_Context()))
    assert youtube.read_text() == repaired


def test_a_playlist_outside_its_bundle_is_left_as_it_is(factory, monkeypatch, tmp_path):
    module = importlib.import_module(MIGRATION)
    monkeypatch.setattr(module, "get_session", factory)
    master = tmp_path / "episode.m3u8"
    text = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nhls/../../elsewhere/playlist.m3u8\n"
    master.write_text(text)
    _playlist(tmp_path / "elsewhere" / "playlist.m3u8", [(6, 3_000_000)])
    with factory() as session:
        _downloads(session, [master])

    asyncio.run(module.migrate(_Context()))

    assert master.read_text() == text
