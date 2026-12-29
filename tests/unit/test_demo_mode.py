"""The public demo (VL_DEMO_MODE): it downloads nothing, refuses what reaches beyond it, and starts over."""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from backend.api.demo_refusals import demo_refusal
from config import demo as demo_config
from config import get_settings
from config.registry import reload_settings
from downloader.plan import ResolvedDownloadSource, build_download_plan
from downloader.simulated import simulate_download

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg and ffprobe make the demo's test files",
)


@pytest.fixture(scope="session")
def shared_samples(tmp_path_factory):
    return tmp_path_factory.mktemp("samples")


@pytest.fixture(autouse=True)
def own_sample_cache(shared_samples, monkeypatch):
    """The test files ffmpeg makes stay for the whole run, as the demo keeps them, but never in the real cache."""
    from downloader import simulated

    monkeypatch.setattr(simulated, "_sample_cache", lambda: shared_samples)
    return shared_samples


@pytest.fixture
def demo(monkeypatch):
    demo_config.demo_mode.cache_clear()
    monkeypatch.setenv(demo_config.DEMO_MODE_VARIABLE, "true")
    yield
    demo_config.demo_mode.cache_clear()


@pytest.fixture
def not_demo(monkeypatch):
    demo_config.demo_mode.cache_clear()
    monkeypatch.delenv(demo_config.DEMO_MODE_VARIABLE, raising=False)
    yield
    demo_config.demo_mode.cache_clear()


def _probe(path: Path) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    return json.loads(result.stdout)


def test_only_the_environment_turns_the_demo_on(monkeypatch):
    for value, expected in (("true", True), ("1", True), ("ON", True), ("false", False), ("", False)):
        demo_config.demo_mode.cache_clear()
        monkeypatch.setenv(demo_config.DEMO_MODE_VARIABLE, value)
        assert demo_config.demo_mode() is expected
    demo_config.demo_mode.cache_clear()


def test_the_demo_starts_over_on_the_next_whole_hour():
    from datetime import datetime, timezone

    now = datetime(2026, 12, 20, 13, 42, 7, tzinfo=timezone.utc)
    assert demo_config.next_reset(now) == datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
    assert demo_config.next_reset(now.replace(minute=0, second=0)) == datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(("method", "path"), [
    ("PUT", "/settings"),
    ("POST", "/auth/password"),
    ("POST", "/users"),
    ("PATCH", "/users/3"),
    ("PUT", "/users/settings"),
    ("PUT", "/sources/authentication/youtube/cookies"),
    ("PUT", "/sources/authentication/twitch/account"),
    ("PUT", "/sources/ytdlp/api/key"),
    ("POST", "/sources/ytdlp/program/update"),
    ("POST", "/notifications/destinations"),
    ("POST", "/notifications/destinations/4/test"),
    ("POST", "/push/subscribe"),
    ("POST", "/onboarding/start-fresh"),
    ("PUT", "/sources/ytdlp/ytdlp-options"),
    ("POST", "/imports/ytdl-sub/upload"),
    ("POST", "/imports/ytdl-sub/upload/from-folder"),
    ("POST", "/push/lookup"),
    ("GET", "/logs"),
    # Something the demo does not know is refused, whatever it is.
    ("POST", "/something-new"),
    ("DELETE", "/sources/sites/youtube/../../settings"),
])
def test_the_demo_refuses_what_reaches_beyond_it(method: str, path: str):
    assert demo_refusal(method, path)


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/settings"),
    ("POST", "/settings/cron/verify_downloads/run"),
    ("GET", "/users"),
    ("POST", "/collections"),
    ("POST", "/quick-downloads"),
    ("POST", "/videos/1/downloads"),
    ("PUT", "/notifications/rules/2"),
    ("POST", "/auth/login"),
    ("POST", "/sources/ytdlp-options/check"),
    ("DELETE", "/sources/sites/vimeo"),
])
def test_the_demo_allows_everything_else(method: str, path: str):
    assert demo_refusal(method, path) is None


def _api_routes():
    from fastapi.routing import APIRoute

    from backend.app import create_app
    from backend.api.versions import CURRENT_API_PREFIX

    def walk(routes, prefix=""):
        for route in routes:
            if hasattr(route, "original_router"):
                yield from walk(route.original_router.routes, prefix + route.include_context.prefix)
            elif isinstance(route, APIRoute):
                yield prefix + route.path, route.methods

    for path, methods in walk(create_app().routes):
        if path.startswith(CURRENT_API_PREFIX + "/"):
            yield path.removeprefix(CURRENT_API_PREFIX), methods


def test_every_change_the_api_takes_is_decided_for_the_demo():
    """The demo refuses what it does not know. A new route that changes something is refused there until it is
    added to what visitors may do, or refused with its own reason, in backend.api.demo_refusals."""
    from backend.api.demo_refusals import _NOT_IN_DEMO

    undecided = sorted(
        f"{method} {path}" for path, methods in _api_routes() for method in methods - {"GET", "HEAD", "OPTIONS"}
        if demo_refusal(method, path) == _NOT_IN_DEMO
    )
    assert undecided == []


def _ytdlp_source(**changes) -> ResolvedDownloadSource:
    return ResolvedDownloadSource(**{
        "url": "https://example.com/watch", "format_downloaded": "up to 1080p", "use_hls": False,
        "remux_to_mp4": False, "extension": "mp4", "audio_only": False,
        "ytdlp_command": ("yt-dlp", "-f", "bv*+ba"), **changes,
    })


def test_a_download_outside_the_demo_is_real(not_demo):
    from backend.services.demo import simulated_in_demo

    source = _ytdlp_source()
    assert simulated_in_demo(source) is source


def test_a_download_in_the_demo_is_simulated_in_its_own_format(demo, tmp_path):
    from backend.services.demo import simulated_in_demo

    source = simulated_in_demo(_ytdlp_source(extension="mkv"))
    assert source.simulated
    assert source.ytdlp_command == ()
    # yt-dlp is still asked which format the download would pick.
    assert source.simulated_ytdlp_command == ("yt-dlp", "-f", "bv*+ba")
    assert source.extension == "mkv"
    # A simulated download plans like any other, without yt-dlp's subtitles or info file.
    build_download_plan(source=source, requested_destination=tmp_path / "video.mkv", download_mode="temporary", temporary_root=tmp_path)


def test_a_simulated_download_can_not_also_run_another_program(tmp_path):
    from downloader import DownloadError

    with pytest.raises(DownloadError):
        build_download_plan(
            source=_ytdlp_source(simulated=True), requested_destination=tmp_path / "video.mp4",
            download_mode="temporary", temporary_root=tmp_path,
        )


@needs_ffmpeg
@pytest.mark.parametrize(("extension", "audio_only", "codecs"), [
    ("mp4", False, {"h264", "aac"}),
    ("webm", False, {"vp8", "opus"}),
    ("m4a", True, {"aac"}),
    ("mp3", True, {"mp3"}),
])
def test_a_simulated_download_ends_with_a_file_that_plays(tmp_path, extension, audio_only, codecs):
    progress = []
    destination = tmp_path / f"video.{extension}"
    result = simulate_download(
        "https://example.com/watch", str(destination), extension=extension, audio_only=audio_only,
        transfer_seconds=0.05, progress=progress.append, should_cancel=lambda: False,
    )
    assert result.path == str(destination)
    assert result.bytes_downloaded == destination.stat().st_size
    assert progress[-1].bytes_downloaded == progress[-1].total_bytes == result.bytes_downloaded
    details = _probe(destination)
    assert {stream["codec_name"] for stream in details["streams"]} == codecs
    assert float(details["format"]["duration"]) == pytest.approx(30, abs=1)
    assert sorted(path.name for path in tmp_path.iterdir()) == [destination.name]


@needs_ffmpeg
def test_a_test_file_is_made_once_and_copied_after_that(tmp_path, monkeypatch):
    from downloader import simulated

    monkeypatch.setattr(simulated, "_sample_cache", lambda: tmp_path / "samples")
    made = []
    write_sample = simulated.write_sample
    monkeypatch.setattr(simulated, "write_sample", lambda *args, **kwargs: (made.append(args), write_sample(*args, **kwargs)))
    for name in ("first.mp4", "second.mp4"):
        simulate_download("https://example.com/watch", str(tmp_path / name), extension="mp4", audio_only=False, transfer_seconds=0.01)
    assert len(made) == 1
    assert (tmp_path / "first.mp4").read_bytes() == (tmp_path / "second.mp4").read_bytes()


def test_a_test_file_needs_a_plain_extension(tmp_path):
    with pytest.raises(ValueError):
        simulate_download("https://example.com/watch", str(tmp_path / "video"), extension="../mp4", audio_only=False, transfer_seconds=0.01)


@needs_ffmpeg
def test_a_simulated_hls_bundle_is_complete(tmp_path):
    from downloader import missing_hls_bundle_files

    master = tmp_path / "video.m3u8"
    simulate_download("https://example.com/watch", str(master), extension="m3u8", audio_only=False, transfer_seconds=0.05)
    assert missing_hls_bundle_files(master) == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["video.m3u8", "video.m3u8.assets"]


@needs_ffmpeg
def test_a_canceled_simulated_download_leaves_nothing(tmp_path):
    from downloader import DownloadCanceled

    destination = tmp_path / "video.mp4"
    with pytest.raises(DownloadCanceled):
        simulate_download(
            "https://example.com/watch", str(destination), extension="mp4", audio_only=False,
            transfer_seconds=1, should_cancel=lambda: destination.with_suffix(".mp4.simulated").exists(),
        )
    assert list(tmp_path.iterdir()) == []


def _fake_ytdlp(tmp_path: Path, *, picked: dict | None = None, error: str | None = None) -> tuple[str, ...]:
    """A stand-in for yt-dlp that answers what it would pick, or fails as yt-dlp does, only when run with
    --simulate."""
    script = tmp_path / "fake-yt-dlp.py"
    script.write_text(
        "import json, sys\n"
        "if '--simulate' not in sys.argv:\n"
        "    sys.exit('downloaded for real')\n"
        f"error = {error!r}\n"
        "if error:\n"
        "    print(error)\n"
        "    sys.exit(1)\n"
        f"print('[vodloft-picked] ' + json.dumps({picked!r}))\n",
        encoding="utf-8",
    )
    return (sys.executable, str(script))


def test_a_simulated_download_learns_from_ytdlp_what_it_would_pick(tmp_path):
    from downloader.ytdlp import ytdlp_picked_format

    command = _fake_ytdlp(tmp_path, picked={
        "width": 1920, "height": 1080, "vcodec": "avc1.640028", "filesize": None,
        "requested_formats": [{"filesize": 90_000_000}, {"filesize_approx": 10_000_000}],
    })
    picked = ytdlp_picked_format("https://example.com/watch", command=command)
    assert (picked.width, picked.height, picked.size) == (1920, 1080, 100_000_000)
    assert picked.video == (1080, "h264")


def test_a_simulated_download_fails_as_the_real_one_would(tmp_path):
    from downloader import MediaUnavailableError

    destination = tmp_path / "video.mp4"
    with pytest.raises(MediaUnavailableError):
        simulate_download(
            "https://example.com/watch", str(destination), extension="mp4", audio_only=False, transfer_seconds=0.05,
            ytdlp_command=_fake_ytdlp(tmp_path, error="ERROR: [example] watch: Private video"),
        )
    assert sorted(path.name for path in tmp_path.iterdir()) == ["fake-yt-dlp.py"]


@needs_ffmpeg
def test_a_simulated_download_has_the_shape_of_what_ytdlp_would_pick(tmp_path):
    progress = []
    destination = tmp_path / "video.mp4"
    result = simulate_download(
        "https://example.com/watch", str(destination), extension="mp4", audio_only=False, transfer_seconds=0.05,
        progress=progress.append,
        ytdlp_command=_fake_ytdlp(tmp_path, picked={
            "width": 360, "height": 640, "vcodec": "vp09.00.40.08", "filesize": 50_000_000,
        }),
    )
    # A portrait video.
    video = next(stream for stream in _probe(destination)["streams"] if stream["codec_type"] == "video")
    assert (video["width"], video["height"]) == (360, 640)
    assert progress[-1].total_bytes == 50_000_000
    assert result.video == (360, "vp9")
    assert result.bytes_downloaded == destination.stat().st_size


@pytest.mark.parametrize(("width", "height", "size"), [
    (None, None, (640, 360)),
    (1280, 720, (1280, 720)),
    (3840, 2160, (1920, 1080)),
    (2160, 3840, (1080, 1920)),
    (853, 480, (852, 480)),
])
def test_a_test_video_is_no_larger_than_1080p(width, height, size):
    from downloader.simulated import sample_size

    assert sample_size(width, height) == size


def test_the_demo_never_lets_ytdlp_download(demo):
    from sources import ytdlp_runner

    assert "--simulate" in ytdlp_runner.command()
    assert ytdlp_runner.in_process({"quiet": True}) == {"quiet": True, "simulate": True}


def test_ytdlp_downloads_outside_the_demo(not_demo):
    from sources import ytdlp_runner

    assert "--simulate" not in ytdlp_runner.command()
    assert ytdlp_runner.in_process({"quiet": True}) == {"quiet": True}


def test_the_demo_leaves_ytdlp_generic_extractor_out(demo):
    from sources import ytdlp_runner

    command = ytdlp_runner.command()
    assert command[command.index("--use-extractors") + 1] == ytdlp_runner.DEMO_EXTRACTORS


# Extractors that take a link with any server in it but never ask that server: lbry:// and at:// links go to
# Odysee's and Bluesky's own APIs, an rtmp:// link is only passed on, which --simulate never does, a blob: link is
# refused, and anvato:, nexx:, radiocanada: and audius: links name a video at their own service's API.
_ANY_SERVER_BUT_ASKS_ITS_OWN = {"lbry", "Bluesky", "Rtmp", "Blob", "Anvato", "Nexx", "radiocanada", "audius:track"}


def test_the_demo_uses_no_extractor_that_asks_any_server():
    """yt-dlp's tests show the links each extractor takes. With the server in them replaced, no extractor the demo
    uses may still take them: it would ask a server a visitor chose, maybe one on the demo's own network."""
    import re
    from urllib.parse import urlsplit, urlunsplit

    from yt_dlp.extractor import gen_extractor_classes

    from sources.ytdlp_runner import DEMO_EXTRACTORS

    excluded = [name[1:] for name in DEMO_EXTRACTORS.split(",") if name.startswith("-")]
    asks_any_server = set()
    for extractor in gen_extractor_classes():
        if any(re.fullmatch(name, extractor.IE_NAME, re.IGNORECASE) for name in excluded):
            continue
        for test in extractor.get_testcases(include_onlymatching=True):
            url = test.get("url") or ""
            if "://" in url and urlsplit(url).hostname:
                probes = [urlunsplit(urlsplit(url)._replace(netloc="10.0.0.1"))]
            elif prefixed := re.fullmatch(r"([a-z]+):([^:/]+):(.+)", url):
                probes = [f"{prefixed[1]}:10.0.0.1:{prefixed[3]}"]
            else:
                continue
            if any(extractor.suitable(probe) for probe in probes):
                asks_any_server.add(extractor.IE_NAME)
    assert asks_any_server <= _ANY_SERVER_BUT_ASKS_ITS_OWN


def test_ytdlp_keeps_its_generic_extractor_outside_the_demo(not_demo):
    from sources import ytdlp_runner

    assert "--use-extractors" not in ytdlp_runner.command()


def test_the_demo_reads_no_page_for_a_player(demo, monkeypatch):
    from sources.ytdlp import embedded

    monkeypatch.setattr(embedded, "_page", lambda url: pytest.fail("the demo read a page"))
    assert embedded.embedded_link("http://192.168.1.1/") is None


@pytest.fixture
def demo_install(demo, tmp_path, monkeypatch):
    """A demo with its own config and download folders."""
    config, downloads = tmp_path / "config", tmp_path / "downloads"
    config.mkdir()
    downloads.mkdir()
    (config / "config.yml").write_text("logLevel: INFO\n", encoding="utf-8")
    # config.yml is read from where VODLoft found it when it started, so the folders come from the environment.
    monkeypatch.setenv("VL_DOWNLOAD_SETTINGS__DOWNLOAD_ROOT", str(downloads))
    monkeypatch.setenv("VL_DOWNLOAD_SETTINGS__TEMPORARY_DOWNLOAD_ROOT", str(tmp_path / "temporary"))
    monkeypatch.setenv("VL_DOWNLOAD_SETTINGS__LOCK_ROOT", str(config / "locks"))
    monkeypatch.setenv("VL_CONFIG_FILE", str(config / "config.yml"))
    monkeypatch.setenv("VL_DATABASE_PATH", str(config / "vodloft.db"))
    monkeypatch.delenv("VL_DATABASE_URL", raising=False)
    reload_settings()
    assert get_settings().download_settings.download_root == downloads
    yield config, downloads
    monkeypatch.undo()
    reload_settings()


def _write_database(path: Path, value: str) -> None:
    with sqlite3.connect(path) as database:
        database.execute("CREATE TABLE IF NOT EXISTS visits (what TEXT)")
        database.execute("DELETE FROM visits")
        database.execute("INSERT INTO visits VALUES (?)", (value,))


def _read_database(path: Path) -> list[str]:
    with sqlite3.connect(path) as database:
        return [row[0] for row in database.execute("SELECT what FROM visits")]


def test_the_demo_starts_over_from_its_saved_state(demo_install):
    from backend.demo_start import restore_start, save_start

    config, downloads = demo_install
    _write_database(config / "vodloft.db", "start")
    (config / "thumbnails").mkdir()
    (config / "thumbnails" / "show.jpg").write_bytes(b"artwork")
    (config / "logs").mkdir()
    (downloads / "Show").mkdir()
    (downloads / "Show" / "episode.mp4").write_bytes(b"video")
    save_start()

    # A visitor changes everything.
    _write_database(config / "vodloft.db", "visitor")
    (config / "vodloft.db-wal").write_bytes(b"")
    (config / "thumbnails" / "show.jpg").write_bytes(b"other artwork")
    (config / "cookies").mkdir()
    (config / "logs" / "vodloft.log").write_text("what happened", encoding="utf-8")
    (downloads / "Show" / "episode.mp4").unlink()
    (downloads / "Other").mkdir()
    (downloads / "Other" / "video.mp4").write_bytes(b"other video")

    restore_start()

    assert _read_database(config / "vodloft.db") == ["start"]
    assert not (config / "vodloft.db-wal").exists()
    assert (config / "thumbnails" / "show.jpg").read_bytes() == b"artwork"
    assert not (config / "cookies").exists()
    assert (config / "config.yml").is_file()
    # The demo's own logs stay.
    assert (config / "logs" / "vodloft.log").read_text(encoding="utf-8") == "what happened"
    assert sorted(path.relative_to(downloads).as_posix() for path in downloads.rglob("*")) == ["Show", "Show/episode.mp4"]


def test_a_demo_saved_before_it_had_a_database_starts_new(demo_install):
    from backend.demo_start import restore_start, save_start

    config, _downloads = demo_install
    save_start()
    _write_database(config / "vodloft.db", "visitor")
    restore_start()
    assert not (config / "vodloft.db").exists()


def test_the_demo_needs_a_starting_state(demo_install):
    from backend.demo_start import DemoError, restore_start

    with pytest.raises(DemoError):
        restore_start()


def test_the_demo_never_empties_a_download_folder_that_holds_its_config(demo_install, monkeypatch):
    from backend.demo_start import DemoError, save_start

    config, _downloads = demo_install
    monkeypatch.setenv("VL_DOWNLOAD_SETTINGS__DOWNLOAD_ROOT", str(config.parent))
    reload_settings()
    with pytest.raises(DemoError):
        save_start()


def _saved_revisions(config: Path) -> tuple[str | None, str | None]:
    with sqlite3.connect(config / "demo-start" / "database.db") as database:
        return database.execute(
            "SELECT alembic_version_num, background_migration_version FROM settings ORDER BY id LIMIT 1"
        ).fetchone()


def test_an_update_migrates_the_starting_state_once(demo_install):
    from backend.db.background_migrations import get_background_migration_head_revision
    from backend.db.migrations import get_head_revision
    from backend.demo_start import save_start, upgrade_start

    config, _downloads = demo_install
    # A starting state saved by a VODLoft before this one: here, one from before it had any database at all.
    save_start()
    assert not (config / "demo-start" / "database.db").exists()

    assert upgrade_start() is True
    assert _saved_revisions(config) == (get_head_revision(), get_background_migration_head_revision())

    saved = (config / "demo-start" / "database.db").stat().st_mtime_ns
    assert upgrade_start() is False
    assert (config / "demo-start" / "database.db").stat().st_mtime_ns == saved


def test_the_demo_empties_its_other_folders_wherever_they_are(demo_install, tmp_path, monkeypatch):
    from backend.demo_start import restore_start, save_start

    config, _downloads = demo_install
    save_start()
    elsewhere = tmp_path / "elsewhere"
    for name in ("thumbnails", "cache", "quick"):
        (elsewhere / name).mkdir(parents=True)
        (elsewhere / name / "left-by-a-visitor.jpg").write_bytes(b"picture")
    monkeypatch.setenv("VL_DOWNLOAD_SETTINGS__THUMBNAIL_ROOT", str(elsewhere / "thumbnails"))
    monkeypatch.setenv("VL_DOWNLOAD_SETTINGS__STREAM_CACHE_ROOT", str(elsewhere / "cache"))
    monkeypatch.setenv("VL_DOWNLOAD_SETTINGS__QUICK_DOWNLOAD_ROOT", str(elsewhere / "quick"))
    reload_settings()

    restore_start()

    assert sorted(path.name for path in elsewhere.rglob("*") if path.is_file()) == []


@pytest.fixture
def small_fetch_limit():
    from downloader import budget

    budget.limit_fetched_bytes(1000, "The demo fetched enough")
    yield
    budget.limit_fetched_bytes(None)


def test_the_demo_stops_fetching_at_its_limit(small_fetch_limit):
    from downloader import budget

    budget.spend(600)
    with pytest.raises(budget.FetchLimitReached, match="fetched enough"):
        budget.spend(600)
    budget.spend(400)
    with pytest.raises(budget.FetchLimitReached):
        budget.spend(1)


@needs_ffmpeg
def test_a_test_file_counts_toward_the_limit(small_fetch_limit, tmp_path):
    from downloader import budget

    destination = tmp_path / "video.mp4"
    with pytest.raises(budget.FetchLimitReached):
        simulate_download("https://example.com/watch", str(destination), extension="mp4", audio_only=False, transfer_seconds=0.01)
    assert not destination.exists()


def test_without_a_limit_nothing_is_counted():
    from downloader import budget

    budget.limit_fetched_bytes(None)
    budget.spend(10 ** 15)


def test_the_demo_app_limits_what_it_fetches(demo, monkeypatch):
    from config.demo import FETCH_LIMIT_BYTES
    from downloader import budget
    from backend.app import create_app

    try:
        create_app()
        assert budget._limit == FETCH_LIMIT_BYTES
    finally:
        budget.limit_fetched_bytes(None)


@pytest.fixture
def profile_session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from backend.db.core import Base
    import backend.api.endpoints.videos.router  # noqa: F401  (loads every model first)
    from conftest import use_database

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    use_database(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


_DEMO_TEMPLATE = "/downloads/videos/{{ title }} [{{ slug }}].ext"


def _video_profile(name: str, template: str, quality: str = "format_1080p"):
    from backend.api.models.video_local_media_profile import VideoLocalMediaProfileAPICreate

    return VideoLocalMediaProfileAPICreate(name=name, preferred_format=quality, output_template=template)


def test_the_demo_keeps_every_output_path(profile_session, monkeypatch):
    from backend.api.endpoints.video_local_media_profiles.service import (
        create_video_local_media_profile, update_video_local_media_profile,
    )
    from backend.api.models.video_local_media_profile import VideoLocalMediaProfileAPIUpdate
    from backend.services.errors import ServiceError

    first = create_video_local_media_profile(profile_session, _video_profile("Videos", _DEMO_TEMPLATE))
    demo_config.demo_mode.cache_clear()
    monkeypatch.setenv(demo_config.DEMO_MODE_VARIABLE, "true")
    try:
        # A new profile needs an output path of its own.
        with pytest.raises(ServiceError, match="Where files end up") as refused:
            create_video_local_media_profile(profile_session, _video_profile("Elsewhere", "/downloads/mine/{{ title }} [{{ slug }}].ext"))
        assert refused.value.field == "outputTemplate"
        # A profile keeps its own, while the rest of it can change.
        changed = update_video_local_media_profile(profile_session, first.slug, VideoLocalMediaProfileAPIUpdate(
            name="Renamed", preferred_format="format_720p", output_template=_DEMO_TEMPLATE,
        ))
        assert changed.name == "Renamed"
        with pytest.raises(ServiceError, match="Where files end up") as refused:
            update_video_local_media_profile(profile_session, changed.slug, VideoLocalMediaProfileAPIUpdate(
                name="Renamed", preferred_format="format_720p", output_template=_DEMO_TEMPLATE,
                filename_restriction_mode="restricted",
            ))
        assert refused.value.field == "filenameRestrictionMode"
        with pytest.raises(ServiceError, match="Where files end up"):
            update_video_local_media_profile(profile_session, changed.slug, VideoLocalMediaProfileAPIUpdate(
                name="Renamed", preferred_format="format_720p", output_template="/downloads/other/{{ title }} [{{ slug }}].ext",
            ))
    finally:
        demo_config.demo_mode.cache_clear()


def test_the_demo_keeps_when_each_collection_is_checked(demo):
    from types import SimpleNamespace

    from backend.services.demo import keep_schedule_in_demo
    from backend.services.errors import ServiceError
    from backend.types.collection_types import CheckFrequency

    usual = SimpleNamespace(check_frequency=CheckFrequency.DEFAULT, check_cron=None)
    keep_schedule_in_demo(usual, CheckFrequency.DEFAULT, None)
    keep_schedule_in_demo(usual, None, None)
    for frequency in (CheckFrequency.LESS_OFTEN, CheckFrequency.OWN):
        with pytest.raises(ServiceError, match="checks and runs its tasks") as refused:
            keep_schedule_in_demo(usual, frequency, "* * * * *")
        assert refused.value.field == "checkFrequency"
    own = SimpleNamespace(check_frequency=CheckFrequency.OWN, check_cron="0 * * * *")
    keep_schedule_in_demo(own, CheckFrequency.OWN, "0 * * * *")
    with pytest.raises(ServiceError) as refused:
        keep_schedule_in_demo(own, CheckFrequency.OWN, "* * * * *")
    assert refused.value.field == "checkCron"


def test_the_demo_bulk_edit_keeps_when_collections_are_checked(demo):
    from pydantic import ValidationError

    from backend.api.models.collection import CollectionBulkChangesIn

    CollectionBulkChangesIn(episode_order="newest_first")
    with pytest.raises(ValidationError, match="checks and runs its tasks"):
        CollectionBulkChangesIn(check_frequency="less_often")


def test_the_ui_gets_the_words_the_demo_refuses_with(demo, monkeypatch):
    from backend.api.models.config_public import PublicDemo
    from backend.types.demo_locks import DEMO_LOCKS
    from config.demo import next_reset

    locks = PublicDemo(next_reset=next_reset(), locks=DEMO_LOCKS).model_dump(by_alias=True)["locks"]
    assert locks["settings"] == demo_refusal("PUT", "/settings")
    assert locks["signIns"] == demo_refusal("POST", "/sources/authentication/cookies")
    assert locks["outputPaths"] == DEMO_LOCKS.output_paths
