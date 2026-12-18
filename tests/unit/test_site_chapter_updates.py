"""Chapters a Site adds or changes after VODLoft downloaded a video: kept on the video, and written into its files."""
from __future__ import annotations

import shutil
import subprocess
from datetime import datetime, timezone

import pytest
from conftest import available_artifact, use_database
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg",
)


def _chapter(title, start, end):
    from downloader.models import Chapter

    return Chapter(title, float(start), float(end))


def test_chapters_move_earlier_by_what_was_cut_before_them():
    from downloader.chapters import chapters_in_file

    site = [_chapter("Intro", 0, 60), _chapter("Talk", 60, 300), _chapter("Ads", 300, 330), _chapter("End", 330, 400)]
    # A sponsor segment inside Talk and the Ads chapter were cut: 30 s and 30 s.
    found = chapters_in_file(site, cuts=[(100, 130), (300, 330)], duration=340)

    assert found == (_chapter("Intro", 0, 60), _chapter("Talk", 60, 270), _chapter("End", 270, 340))


def test_sponsorblock_chapters_stay_and_split_the_chapter_they_lie_in():
    from downloader.chapters import chapters_in_file, marked_chapters

    # The file has a SponsorBlock chapter from 40 to 50 (published 70 to 80, after a 30 s cut at 10).
    in_file = [_chapter("Video", 0, 40), _chapter("[SponsorBlock]: Sponsor", 40, 50), _chapter("Video", 50, 170)]
    marks = marked_chapters(in_file, [(70, 80)], [(10, 40)])
    assert marks == (_chapter("[SponsorBlock]: Sponsor", 40, 50),)

    found = chapters_in_file([_chapter("One", 0, 100), _chapter("Two", 100, 200)], cuts=[(10, 40)], marks=marks, duration=170)

    assert found == (
        _chapter("One", 0, 40), _chapter("[SponsorBlock]: Sponsor", 40, 50), _chapter("One", 50, 70), _chapter("Two", 70, 170),
    )


def test_an_mp4_s_chapters_start_at_its_beginning():
    from downloader.chapters import chapters_in_file

    site = [_chapter("Later", 182, 300)]
    assert chapters_in_file(site, duration=300) == (_chapter("Later", 182, 300),)
    assert chapters_in_file(site, duration=300, lead_title="Episode") == (_chapter("Episode", 0, 182), _chapter("Later", 182, 300))


@needs_ffmpeg
@pytest.mark.parametrize("extension", ["m4a", "mp3", "mkv"])
def test_new_chapters_replace_a_file_s_chapters_and_keep_its_tags(tmp_path, extension):
    from downloader.ffmpeg import embed_metadata, media_chapters, write_chapters

    path = tmp_path / f"media.{extension}"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-t", "8", "-i", "sine", str(path)], check=True)
    embed_metadata(str(path), {"title": "Episode"})

    write_chapters(str(path), [_chapter("One = a; #b", 0, 4), _chapter("Two", 4, 8)])
    assert media_chapters(str(path)) == (_chapter("One = a; #b", 0, 4), _chapter("Two", 4, 8))
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format_tags=title", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    assert probe.stdout.strip() == "Episode"

    write_chapters(str(path), [])
    assert media_chapters(str(path)) == ()


def test_an_hls_bundle_gets_new_chapter_data(tmp_path):
    from downloader.hls_bundle import hls_asset_root, replace_hls_chapters

    master = tmp_path / "episode.m3u8"
    master.write_text(
        '#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Audio",URI="hls/audio-0/playlist.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=1,AUDIO="audio"\nhls/720p/playlist.m3u8\n'
    )
    hls_asset_root(master).mkdir()

    replace_hls_chapters(master, [_chapter("One", 0, 10)])
    lines = master.read_text().splitlines()
    assert lines[3] == '#EXT-X-SESSION-DATA:DATA-ID="com.apple.hls.chapters",URI="hls/chapters.json"'
    assert '"title": "One"' in (hls_asset_root(master) / "chapters.json").read_text()
    replace_hls_chapters(master, [_chapter("One", 0, 5), _chapter("Two", 5, 10)])
    assert master.read_text().count("com.apple.hls.chapters") == 1

    replace_hls_chapters(master, [])
    assert "com.apple.hls.chapters" not in master.read_text()
    assert not (hls_asset_root(master) / "chapters.json").exists()


@pytest.fixture
def session(tmp_path, monkeypatch):
    import backend.db.models  # noqa: F401
    from backend.db import Base
    from config import get_settings

    engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    use_database(engine)
    monkeypatch.setattr(get_settings().download_settings, "download_root", tmp_path)
    s = Session(engine)
    yield s
    s.close()
    engine.dispose()


def _episode(s, *, duration=8.0, site_chapters=None):
    from backend.db.models import Collection, Episode, Season

    collection = Collection(
        source_key="ytdlp", uuid="yt-show", slug="show", title="Show", description="",
        sharing_url="https://www.youtube.com/@show", membership_level="FREE", type="series",
        episode_identifier="date_based", author_name="Host", author_slug="host",
    )
    s.add(collection)
    s.flush()
    season = Season(collection=collection, index=1, slug="show-s1", name="One", season_number=1)
    s.add(season)
    episode = Episode(
        source_key="ytdlp", uuid="ep-1", type="episode", collection=collection, season=season, index=1,
        episode_identifier="2026-12-18", slug="abc", title="Stream", description="", duration=duration,
        publish_status="published_final", sharing_url="https://www.youtube.com/watch?v=abc",
        published_date=datetime(2026, 12, 18, tzinfo=timezone.utc), site_chapters=site_chapters,
    )
    s.add(episode)
    s.flush()
    return episode


def _download(s, episode, media, *, keep_chapters=True, profile=None, **values):
    from backend.db.models import LocalMediaProfile
    from backend.db.models.download_profile import DownloadProfile
    from backend.db.models.media_download import EpisodeMediaDownload

    local = LocalMediaProfile(
        slug="audio", name="Audio", preferred_format="format_audio_only", output_template="/downloads/{{ collection }}.ext",
        keep_chapters=keep_chapters, **{"metadata_mode": "no_metadata", "thumbnail_mode": "no_thumbnail", **(profile or {})},
    )
    s.add(local)
    s.flush()
    profile = DownloadProfile(
        collection=episode.collection, local_media_profile=local, enable_profile=True,
        download_with_countdown=False, redownload_final=False, delete_older_episodes=False,
    )
    s.add(profile)
    s.flush()
    download = EpisodeMediaDownload(
        type="episode", media_item_id=episode.id, local_media_profile_id=local.id, download_profile_id=profile.id,
        file_path=str(media), duration=8.0, **{"chapters": [], **available_artifact(media), **values},
    )
    s.add(download)
    s.commit()
    return download


def _sound(tmp_path):
    path = tmp_path / "episode.m4a"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-t", "8", "-i", "sine", str(path)], check=True)
    return path


def _plan(s, item_id):
    from backend.services.metadata_rewrite import plan_media_files

    return plan_media_files(s, [item_id]).rewrites


def _write(rewrite):
    from backend.services.metadata_rewrite import record_metadata_rewrite, rewrite_metadata

    written = rewrite_metadata(rewrite)
    assert record_metadata_rewrite(rewrite, written)
    return written


@needs_ffmpeg
def test_a_download_gets_the_chapters_its_site_added_later(session, tmp_path):
    from backend.db.models.media_download import EpisodeMediaDownload
    from downloader.ffmpeg import media_chapters

    media = _sound(tmp_path)
    site = [{"title": "Start", "start": 0.0, "end": 3.0}, {"title": "Rest", "start": 3.0, "end": 8.0}]
    episode = _episode(session, site_chapters=site)
    # Downloaded while the Site had no chapters yet.
    download = _download(session, episode, media, site_chapters=[])

    rewrites = _plan(session, episode.id)
    assert [rewrite.chapters for rewrite in rewrites] == [(_chapter("Start", 0, 3), _chapter("Rest", 3, 8))]
    assert _write(rewrites[0]).chapters

    assert media_chapters(str(media)) == (_chapter("Start", 0, 3), _chapter("Rest", 3, 8))
    session.expire_all()
    stored = session.get(EpisodeMediaDownload, download.id)
    assert stored.chapters == site and stored.site_chapters == site
    assert stored.artifact_size_bytes == media.stat().st_size
    # Nothing left to write.
    assert _plan(session, episode.id) == []


@needs_ffmpeg
def test_chapters_are_not_written_where_they_would_not_line_up(session, tmp_path):
    media = _sound(tmp_path)
    site = [{"title": "Start", "start": 0.0, "end": 3.0}, {"title": "Rest", "start": 3.0, "end": 60.0}]
    # The file is 8 s long, while the video is a minute and nothing was cut.
    episode = _episode(session, duration=60.0, site_chapters=site)
    _download(session, episode, media, site_chapters=[])

    assert _plan(session, episode.id) == []


@needs_ffmpeg
def test_a_profile_that_keeps_no_chapters_gets_none(session, tmp_path):
    media = _sound(tmp_path)
    site = [{"title": "Start", "start": 0.0, "end": 8.0}]
    episode = _episode(session, site_chapters=site)
    _download(session, episode, media, keep_chapters=False, site_chapters=[])

    assert _plan(session, episode.id) == []


@needs_ffmpeg
def test_a_download_from_before_vodloft_kept_the_site_s_chapters_is_only_written_when_they_differ(session, tmp_path):
    media = _sound(tmp_path)
    site = [{"title": "Start", "start": 0.0, "end": 8.0}]
    episode = _episode(session, site_chapters=site)
    _download(session, episode, media, chapters=site)

    # The file has them already: VODLoft only remembers what the Site has.
    rewrites = _plan(session, episode.id)
    assert [(rewrite.chapters, rewrite.site_chapters) for rewrite in rewrites] == [(None, site)]
    assert not rewrites[0].writes_media


@needs_ffmpeg
def test_new_tags_and_chapters_go_into_the_file_at_once(session, tmp_path):
    from downloader.ffmpeg import media_chapters
    from downloader.metadata import NO_METADATA

    media = _sound(tmp_path)
    site = [{"title": "Start", "start": 0.0, "end": 8.0}]
    episode = _episode(session, site_chapters=site)
    _download(session, episode, media, site_chapters=[], tags_fingerprint=NO_METADATA, profile={"metadata_mode": "embed"})

    (rewrite,) = _plan(session, episode.id)
    assert rewrite.tags and rewrite.chapters
    written = _write(rewrite)
    assert written.tags and written.chapters

    assert _tags(media)["title"] == "Stream"
    assert media_chapters(str(media)) == (_chapter("Start", 0, 8),)
    assert _plan(session, episode.id) == []


@needs_ffmpeg
def test_an_nfo_the_profile_no_longer_writes_is_removed(session, tmp_path):
    from backend.db.models.media_download import EpisodeMediaDownload, MediaDownloadAsset

    media = _sound(tmp_path)
    nfo = tmp_path / "episode.nfo"
    nfo.write_text("<episodedetails/>")
    episode = _episode(session)
    download = _download(session, episode, media, nfo_fingerprint="old")
    download.assets.append(MediaDownloadAsset(asset_key="nfo", kind="nfo", path=str(nfo), suffix=".nfo"))
    session.commit()

    (rewrite,) = _plan(session, episode.id)
    assert rewrite.removed_nfo == nfo
    assert _write(rewrite).removed_nfo
    assert not nfo.exists()
    session.expire_all()
    assert session.get(EpisodeMediaDownload, download.id).nfo_fingerprint == "none"


@needs_ffmpeg
def test_a_new_picture_becomes_the_artwork_in_and_beside_the_file(session, tmp_path, monkeypatch):
    import backend.services.metadata_rewrite as metadata_rewrite
    from backend.db.models.media_download import EpisodeMediaDownload
    from downloader.ffmpeg import picture_streams

    picture = tmp_path / "new.png"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "color=blue:s=64x64", "-frames:v", "1",
         str(picture)], check=True,
    )
    monkeypatch.setattr(metadata_rewrite, "thumbnail_location", lambda source: picture)
    media = _sound(tmp_path)
    episode = _episode(session)
    episode.thumbnail_landscape_path = "https://example.com/new.jpg"
    download = _download(
        session, episode, media, artwork_source="https://example.com/old.jpg", profile={"thumbnail_mode": "embed_and_sidecar"},
    )

    (rewrite,) = _plan(session, episode.id)
    assert rewrite.embed_artwork and rewrite.artwork_sidecar == tmp_path / "episode.jpg"
    assert _write(rewrite).artwork

    assert len(picture_streams(str(media))[0]) == 1
    assert (tmp_path / "episode.jpg").read_bytes()[:2] == b"\xff\xd8"
    session.expire_all()
    stored = session.get(EpisodeMediaDownload, download.id)
    assert stored.artwork_source == "https://example.com/new.jpg"
    assert [asset.kind for asset in stored.assets] == ["thumbnail"]
    assert _plan(session, episode.id) == []


def test_artwork_of_unknown_origin_is_only_remembered(session, tmp_path):
    media = tmp_path / "episode.m4a"
    media.write_bytes(b"sound")
    episode = _episode(session)
    episode.thumbnail_landscape_path = "https://example.com/now.jpg"
    _download(session, episode, media, profile={"thumbnail_mode": "embed"})

    (rewrite,) = _plan(session, episode.id)
    assert rewrite.artwork is None and rewrite.artwork_source == "https://example.com/now.jpg"


def test_a_refresh_marks_the_files_of_a_changed_video(session, tmp_path, monkeypatch):
    from sources import VideoDetails
    import task_manager.tasks.helpers.refreshed_metadata as refreshed_metadata

    queued = []
    monkeypatch.setattr(refreshed_metadata, "queue_task_after_commit", lambda s, **kwargs: queued.append(kwargs))
    media = tmp_path / "episode.m4a"
    media.write_bytes(b"sound")
    episode = _episode(session)
    episode.thumbnail_landscape_path = "https://example.com/old.jpg"
    download = _download(session, episode, media)

    details = VideoDetails(slug="abc", url=episode.sharing_url, title="Stream", image_url="https://example.com/new.jpg")
    assert refreshed_metadata.apply_refreshed_details(episode, details)
    assert episode.files_outdated
    assert [kwargs["def_key"] for kwargs in queued] == ["update_outdated_files"]
    # The artwork of the file was made from the picture the video had until now.
    assert download.artwork_source == "https://example.com/old.jpg"

    # Refresh info that leaves the files as they are does not mark them.
    episode.files_outdated = False
    details = VideoDetails(slug="abc", url=episode.sharing_url, title="Stream again")
    assert refreshed_metadata.apply_refreshed_details(episode, details, update_files=False)
    assert not episode.files_outdated


def test_the_background_task_updates_marked_videos(session, tmp_path, monkeypatch):
    from backend.db.models import Episode
    from task_manager.tasks.workers.update_outdated_files import service

    monkeypatch.setattr(service, "media_downloads_with_an_operation", lambda s: set())
    media = tmp_path / "episode.m4a"
    media.write_bytes(b"sound")
    episode = _episode(session)
    episode.thumbnail_landscape_path = "https://example.com/now.jpg"
    episode.files_outdated = True
    download = _download(session, episode, media, profile={"thumbnail_mode": "embed"})

    result = service.run_update_outdated_files()

    assert result.data == {"updated": 0, "failed": 0}
    session.expire_all()
    assert not session.get(Episode, episode.id).files_outdated
    assert session.get(type(download), download.id).artwork_source == "https://example.com/now.jpg"


@needs_ffmpeg
def test_refresh_info_writes_into_the_files_of_the_chosen_profile(session, tmp_path, monkeypatch):
    from task_manager.tasks.helpers import metadata_files
    from task_manager.tasks.workers.refresh_metadata import service
    from downloader.ffmpeg import media_chapters

    monkeypatch.setattr(service, "_refresh", lambda s, due, now, update_files: {})
    monkeypatch.setattr(metadata_files, "media_downloads_with_an_operation", lambda s: set())
    media = _sound(tmp_path)
    site = [{"title": "Start", "start": 0.0, "end": 8.0}]
    episode = _episode(session, site_chapters=site)
    download = _download(session, episode, media, site_chapters=[])

    other = service.refresh_episode_now(
        session, episode.id, write_files=True, local_media_profile_id=download.local_media_profile_id + 1,
    )
    assert other.files.files_updated == 0 and media_chapters(str(media)) == ()
    assert service.refresh_episode_now(session, episode.id).files is None

    result = service.refresh_episode_now(
        session, episode.id, write_files=True, local_media_profile_id=download.local_media_profile_id,
    )
    assert result.files.chapters_written == 1
    assert media_chapters(str(media)) == (_chapter("Start", 0, 8),)
    assert result.as_data()["files"]["files_updated"] == 1


def test_refresh_info_refuses_a_profile_without_files_here(session, tmp_path):
    from backend.services.errors import ServiceError
    from backend.services.metadata_refresh import check_files_to_write

    media = tmp_path / "episode.m4a"
    media.write_bytes(b"sound")
    episode = _episode(session)
    download = _download(session, episode, media)

    check_files_to_write(session, [episode.id], download.local_media_profile_id)
    check_files_to_write(session, [episode.id], None)
    with pytest.raises(ServiceError) as refused:
        check_files_to_write(session, [episode.id], download.local_media_profile_id + 1)
    assert refused.value.field == "localMediaProfileId"


def _tags(media):
    import json

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(media)],
        check=True, capture_output=True, text=True,
    )
    return {key.lower(): value for key, value in json.loads(probe.stdout)["format"].get("tags", {}).items()}


def test_a_refresh_keeps_the_site_s_chapters_on_the_video(session):
    from sources import Chapter, VideoDetails
    from task_manager.tasks.helpers.refreshed_metadata import apply_refreshed_details

    episode = _episode(session)
    details = VideoDetails(slug="abc", url=episode.sharing_url, title="Stream", chapters=(Chapter("Start", 0.0, 8.0),))

    assert apply_refreshed_details(episode, details)
    assert episode.site_chapters == [{"title": "Start", "start": 0.0, "end": 8.0}]
    # The same chapters again change nothing, and a lookup that does not say keeps them.
    assert not apply_refreshed_details(episode, details)
    assert not apply_refreshed_details(episode, VideoDetails(slug="abc", url=episode.sharing_url, title="Stream"))
    assert episode.site_chapters == [{"title": "Start", "start": 0.0, "end": 8.0}]
