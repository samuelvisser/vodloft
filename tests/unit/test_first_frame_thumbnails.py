"""Thumbnails VODLoft makes from the first frame of a video that has no picture."""
from __future__ import annotations

import subprocess

import pytest

from sources import registry
from sources.ytdlp import thumbnails

from test_ytdlp_collections import ListedSource, _collection, _video, session  # noqa: F401


class _Head:
    def __init__(self, status: int):
        self.status = status
        self.urls: list[str] = []

    def __call__(self, url, **_kwargs):
        self.urls.append(url)
        return type("Response", (), {"status_code": self.status})()


class FramingSource(ListedSource):
    """Takes a frame of every video whose picture is missing, and records what it was asked."""

    def __init__(self):
        super().__init__()
        self.asked: list[tuple[str, str | None]] = []

    def own_picture(self, url, image_url, *, locked=False):
        self.asked.append((url, image_url))
        if locked:
            return None
        return b"jpeg" if image_url is None or "placeholder" in image_url else None


@pytest.fixture
def framing(monkeypatch):
    monkeypatch.setattr(registry, "_sources", dict(registry._sources))
    return registry.register(FramingSource())


@pytest.fixture
def thumbnail_root(monkeypatch, tmp_path):
    from config import get_settings

    monkeypatch.setattr(get_settings().download_settings, "thumbnail_root", tmp_path / ".vodloft-thumbnails")
    return tmp_path / ".vodloft-thumbnails"


def test_the_thumbnail_folder_is_next_to_the_config_file(tmp_path, monkeypatch):
    from config.settings.submodels import DownloadSettings

    monkeypatch.setenv("VL_CONFIG_FILE", str(tmp_path / "config" / "config.yml"))
    settings = DownloadSettings(download_root=tmp_path / "downloads")
    assert settings.thumbnail_root == tmp_path / "config" / "thumbnails"


@pytest.mark.parametrize("status, missing", [(404, True), (410, True), (200, False), (403, False), (405, False)])
@pytest.mark.parametrize("picture", [
    "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
    "https://pbs.twimg.com/amplify_video_thumb/1790637589910654976/img/jyhLQQZkq-lJJ9fN.jpg?name=orig",
])
def test_a_picture_is_missing_when_its_site_does_not_serve_it(monkeypatch, picture, status, missing):
    head = _Head(status)
    monkeypatch.setattr(thumbnails, "_head", head)
    assert thumbnails.still_missing(picture) is missing
    assert head.urls == [picture]


def test_no_picture_is_missing_and_a_picture_of_vodloft_is_not_asked_about(monkeypatch):
    head = _Head(404)
    monkeypatch.setattr(thumbnails, "_head", head)
    assert thumbnails.still_missing(None) is True
    assert thumbnails.still_missing("thumbnails/abc.jpg") is False
    assert head.urls == []


def test_first_frame_downloads_the_first_seconds_and_keeps_a_frame(monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(thumbnails.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []

    def run(command, **_kwargs):
        calls.append(command)
        if len(calls) == 1:
            Path(command[command.index("-o") + 1]).write_bytes(b"clip")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        assert Path(command[command.index("-i") + 1]).read_bytes() == b"clip"
        return subprocess.CompletedProcess(command, 0, stdout=b"jpeg", stderr=b"")

    monkeypatch.setattr(thumbnails.subprocess, "run", run)
    assert thumbnails.first_frame("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == b"jpeg"
    download, frame = calls
    assert download[download.index("--download-sections") + 1] == "*0-4"
    assert download[-2:] == ["--", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"]
    assert frame[0] == "/usr/bin/ffmpeg" and frame[-1] == "pipe:1"


def test_first_frame_gives_up_when_the_download_fails(monkeypatch):
    monkeypatch.setattr(thumbnails.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        thumbnails.subprocess, "run",
        lambda command, **_kwargs: subprocess.CompletedProcess(command, 1, stdout="", stderr="ERROR: HTTP Error 403: Forbidden"),
    )
    assert thumbnails.first_frame("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is None


def test_the_ytdlp_source_takes_no_frame_when_the_still_is_there(monkeypatch):
    from sources.ytdlp import YtDlpSource

    monkeypatch.setattr(thumbnails, "still_missing", lambda url: False)
    monkeypatch.setattr(thumbnails, "first_frame", lambda url, reach=(): pytest.fail("no frame should be taken"))
    assert YtDlpSource().own_picture("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg") is None


def test_new_episodes_without_a_picture_get_their_first_frame(framing, session, thumbnail_root):  # noqa: F811
    from backend.db.models import Episode
    from backend.services.thumbnails import newest_media_item_id, keep_own_pictures
    from task_manager.tasks.helpers.listed_collections import index_listed_collection

    collection = _collection(session, source_key="listed")
    missing = _video("a", 2023)
    missing = type(missing)(**{**missing.__dict__, "image_url": "https://i.ytimg.com/vi/a/placeholder.jpg"})
    framing.videos = [missing, _video("b", 2023, 2)]
    newest = newest_media_item_id(session)
    index_listed_collection(session, collection_id=collection.id, source=framing)
    session.commit()

    ids = [episode.id for episode in session.query(Episode).filter(Episode.id > newest)]
    checks: list[tuple[int, int]] = []
    assert keep_own_pictures(ids, checking=lambda checked, total: checks.append((checked, total))) == 1
    # It says how far the check is before each episode.
    assert checks == [(0, 2), (1, 2)]

    a, b = session.query(Episode).order_by(Episode.index).all()
    assert a.thumbnail_landscape_path == a.background_image_path == f"thumbnails/{a.uuid}.jpg"
    assert (thumbnail_root / f"{a.uuid}.jpg").read_bytes() == b"jpeg"
    assert b.thumbnail_landscape_path == "https://i.ytimg.com/vi/b/hq.jpg"

    # A frame VODLoft made is not looked at again.
    framing.asked.clear()
    assert keep_own_pictures(ids) == 0
    assert [url for url, _ in framing.asked] == ["https://www.youtube.com/watch?v=b"]


def test_a_refresh_keeps_a_frame_vodloft_made(framing, session, thumbnail_root):  # noqa: F811
    from backend.db.models import Episode
    from sources import ItemRefresh
    from task_manager.tasks.helpers.listed_collections import index_listed_collection, refresh_listed_collection

    collection = _collection(session, source_key="listed")
    framing.videos = [_video("a", 2023)]
    index_listed_collection(session, collection_id=collection.id, source=framing)
    episode = session.query(Episode).one()
    episode.thumbnail_landscape_path = episode.background_image_path = "thumbnails/a.jpg"
    session.commit()

    framing.refresh_items = lambda url, items: ItemRefresh(
        details={"a": type(framing.videos[0])(**{**framing.videos[0].__dict__, "title": "Renamed"})}, removed=frozenset(),
    )
    refresh_listed_collection(session, collection_id=collection.id, source=framing)
    episode = session.query(Episode).one()
    assert episode.title == "Renamed"
    assert episode.thumbnail_landscape_path == "thumbnails/a.jpg"


@pytest.mark.parametrize("name", ["../secret.jpg", "a.png", "a/b.jpg", ".jpg"])
def test_only_thumbnail_names_are_served(thumbnail_root, name):
    from backend.services.thumbnails import thumbnail_file

    thumbnail_root.mkdir()
    (thumbnail_root / "a.png").write_bytes(b"x")
    assert thumbnail_file(name) is None


def test_a_saved_thumbnail_is_served(thumbnail_root):
    from backend.services.thumbnails import thumbnail_file

    thumbnail_root.mkdir()
    (thumbnail_root / "abc-123.jpg").write_bytes(b"jpeg")
    assert thumbnail_file("abc-123.jpg") == thumbnail_root / "abc-123.jpg"


def test_a_frame_vodloft_made_is_the_thumbnail_a_download_takes(thumbnail_root):
    from types import SimpleNamespace

    from backend.services.download_metadata import select_thumbnail

    thumbnail_root.mkdir()
    (thumbnail_root / "abc-123.jpg").write_bytes(b"jpeg")
    made = SimpleNamespace(
        thumbnail_square_path=None, thumbnail_portrait_path=None,
        thumbnail_landscape_path="thumbnails/abc-123.jpg", background_image_path="thumbnails/abc-123.jpg",
    )
    assert select_thumbnail(made) == thumbnail_root / "abc-123.jpg"
    # A frame that is gone is no thumbnail.
    gone = SimpleNamespace(**{**made.__dict__, "thumbnail_landscape_path": "thumbnails/gone.jpg", "background_image_path": None})
    assert select_thumbnail(gone) is None


def test_a_locked_video_gets_no_frame(monkeypatch):
    from sources.ytdlp import YtDlpSource

    monkeypatch.setattr(thumbnails, "first_frame", lambda url, reach=(): pytest.fail("a locked video can't be downloaded"))
    assert YtDlpSource().own_picture("https://www.youtube.com/watch?v=dQw4w9WgXcQ", None, locked=True) is None


def test_a_picture_whose_link_expires_is_kept(monkeypatch):
    # Patreon signs the links to its pictures, so VODLoft keeps a copy, also of a locked post's picture.
    from sources.ytdlp import YtDlpSource

    monkeypatch.setattr(thumbnails, "as_jpeg", lambda url: b"kept:" + url.encode())
    picture = "https://c10.patreonusercontent.com/4/patreon-media/p/post/1/a.png?token-hash=x"
    assert YtDlpSource().own_picture("https://www.patreon.com/posts/a-1", picture, locked=True) == b"kept:" + picture.encode()
    # Other sites' pictures stay where they are.
    monkeypatch.setattr(thumbnails, "still_missing", lambda url: False)
    assert YtDlpSource().own_picture("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://i.ytimg.com/vi/x/hq.jpg") is None


@pytest.mark.parametrize("url", [
    "https://www.instagram.com/reel/C6fZy9yPp6H/", "https://www.facebook.com/watch/?v=1",
    "https://www.tiktok.com/@someone/video/1", "https://x.com/BenShapiroShow/status/2055365412368359520",
])
def test_a_picture_only_its_site_shows_is_kept(monkeypatch, url):
    # Instagram and Facebook only let their own pages show their pictures, TikTok's links expire, and Firefox blocks
    # X's as a tracker's.
    from sources.ytdlp import YtDlpSource

    monkeypatch.setattr(thumbnails, "as_jpeg", lambda picture: b"kept")
    assert YtDlpSource().own_picture(url, "https://cdn.example/a.jpg?oe=1") == b"kept"


def test_a_picture_that_cant_be_kept_any_more_gives_way_to_a_frame(monkeypatch):
    from sources.ytdlp import YtDlpSource

    monkeypatch.setattr(thumbnails, "as_jpeg", lambda picture: None)
    monkeypatch.setattr(thumbnails, "first_frame", lambda url, reach=(): b"frame")
    url = "https://www.instagram.com/reel/C6fZy9yPp6H/"
    assert YtDlpSource().own_picture(url, "https://cdn.example/a.jpg?oe=1") == b"frame"
    assert YtDlpSource().own_picture(url, "https://cdn.example/a.jpg?oe=1", locked=True) is None


def test_a_picture_is_read_over_the_web_only(monkeypatch):
    monkeypatch.setattr(thumbnails.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []

    def run(command, **_kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=b"jpeg", stderr=b"")

    monkeypatch.setattr(thumbnails.subprocess, "run", run)
    assert thumbnails.as_jpeg("file:///config/settings.yml") is None
    assert thumbnails.as_jpeg("-i") is None
    assert calls == []
    assert thumbnails.as_jpeg("https://example.com/poster.webp") == b"jpeg"
    [command] = calls
    assert command[command.index("-protocol_whitelist") + 1] == "http,https,tcp,tls"
    assert command.index("-protocol_whitelist") < command.index("-i")


def test_the_broken_pictures_migration_asks_about_every_picture_but_youtubes_stills(session):  # noqa: F811
    from importlib import import_module

    from backend.db.models import Video

    migration = import_module("backend.db.background_migrations.versions.fae52d0e0c2d_frames_for_broken_pictures")
    pictures = {
        "x": "https://pbs.twimg.com/amplify_video_thumb/1/img/a.jpg?name=orig",
        "youtube": "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg",
        "youtube-webp": "https://i.ytimg.com/vi_webp/dQw4w9WgXcQ/maxresdefault.webp",
        "own": "thumbnails/abc.jpg",
        "none": None,
    }
    videos = {
        slug: Video(
            uuid=f"uuid-{slug}", type="video", source_key="ytdlp", slug=slug, title=slug, duration=0,
            sharing_url=f"https://example.com/{slug}", thumbnail_landscape_path=picture,
        )
        for slug, picture in pictures.items()
    }
    session.add_all(videos.values())
    session.commit()

    assert migration._item_ids() == [videos["x"].id]


def test_the_copy_migration_takes_the_pictures_of_sites_that_copy_them(session):  # noqa: F811
    from importlib import import_module

    from backend.db.models import Site, Video

    migration = import_module("backend.db.background_migrations.versions.b826553105af_copy_site_pictures")
    for key in ("twitter", "youtube"):
        session.add(Site(key=key, name=key))
    videos = {
        slug: Video(
            uuid=f"uuid-{slug}", type="video", source_key="ytdlp", slug=slug, title=slug, duration=0,
            sharing_url=f"https://example.com/{slug}", site_key=site, thumbnail_landscape_path=picture,
        )
        for slug, site, picture in (
            ("x", "twitter", "https://pbs.twimg.com/amplify_video_thumb/1/img/a.jpg?name=orig"),
            ("x-kept", "twitter", "thumbnails/abc.jpg"),
            ("youtube", "youtube", "https://i.ytimg.com/vi/dQw4w9WgXcQ/maxresdefault.jpg"),
        )
    }
    session.add_all(videos.values())
    session.commit()

    assert migration._item_ids() == [videos["x"].id]
