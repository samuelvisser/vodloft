"""Only what VODLoft wrote in the download folder changes owner when the user it runs as changes."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


def _session() -> tuple[Session, object]:
    import backend.db.models  # noqa: F401
    import task_manager.scheduler.db  # noqa: F401
    from backend.db import Base

    engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return Session(engine), engine


def _download(session, profile, slug: str, path: Path, *, sidecar: Path | None = None, imported: bool = False):
    from backend.db.models import Movie
    from backend.db.models.media_download import MediaDownloadAsset, MediaDownloadHistory, MovieMediaDownload
    from backend.types.media_download_history_types import MediaDownloadHistoryAction
    from backend.types.media_types import MediaType
    from downloader.storage.identity import inspect_artifact

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"media")
    movie = Movie(source_key="dailywire", uuid=slug, type=MediaType.MOVIE.value, slug=slug, title=slug,
                  duration=60, release_date=date(2020, 1, 1))
    session.add(movie)
    session.flush()
    identity = inspect_artifact(path)
    download = MovieMediaDownload(
        type=MediaType.MOVIE.value, media_item_id=movie.id, local_media_profile_id=profile.id,
        artifact_status="available", file_path=str(path), artifact_stat_dev=identity.stat_dev,
        artifact_stat_ino=identity.stat_ino, artifact_size_bytes=identity.size_bytes,
        artifact_fingerprint=identity.fingerprint,
    )
    session.add(download)
    session.flush()
    if sidecar is not None:
        sidecar.write_bytes(b"<movie/>")
        session.add(MediaDownloadAsset(media_download_id=download.id, asset_key="nfo", kind="nfo", path=str(sidecar), suffix=".nfo",
                                       size_bytes=8, fingerprint="x"))
    if imported:
        session.add(MediaDownloadHistory(media_download_id=download.id, action=MediaDownloadHistoryAction.IMPORTED.value))
    session.flush()


def test_only_the_files_and_folders_vodloft_wrote_change_owner(tmp_path, monkeypatch):
    from backend.db.models import VideoLocalMediaProfile
    from backend.services import download_ownership

    root = tmp_path / "downloads"
    session, engine = _session()
    try:
        profile = VideoLocalMediaProfile(slug="movies", name="Movies", preferred_format="format_1080p",
                                         output_template="/downloads/{{ title }}.ext")
        session.add(profile)
        session.flush()
        # VODLoft's own folder, all its own.
        ours = root / "Movies" / "Film (2020)"
        _download(session, profile, "film", ours / "Film (2020).mp4", sidecar=ours / "Film (2020).nfo")
        # A folder of the user's that VODLoft also writes in.
        shared = root / "Shared"
        _download(session, profile, "clip", shared / "Clip.mp4")
        (shared / "my-notes.txt").parent.mkdir(parents=True, exist_ok=True)
        (shared / "my-notes.txt").write_text("mine")
        # An adopted file and a file of the user's.
        _download(session, profile, "adopted", root / "Imported" / "Adopted.mp4", imported=True)
        (root / "other.mkv").write_bytes(b"other")
        session.commit()

        changed: list[Path] = []
        monkeypatch.setattr(download_ownership.os, "chown", lambda path, *_args, **_kwargs: changed.append(Path(path)),
                            raising=False)
        previous = os.lstat(root).st_uid
        change = download_ownership.give_downloads_to(session, root, user=1000, group=1000, previous_user=previous)

        assert sorted(path.relative_to(root).as_posix() for path in changed) == [
            "Movies", "Movies/Film (2020)", "Movies/Film (2020)/Film (2020).mp4", "Movies/Film (2020)/Film (2020).nfo",
            "Shared/Clip.mp4",
        ]
        assert (change.files, change.folders) == (3, 2)
        assert change.kept_folders == [str(shared.absolute())]
        # A file that is someone else's already is left alone.
        changed.clear()
        assert download_ownership.give_downloads_to(
            session, root, user=1000, group=1000, previous_user=previous + 1,
        ).files == 0
        assert changed == []
    finally:
        session.close()
        engine.dispose()


def test_what_vodloft_cannot_change_is_what_the_share_refuses_whoever_owns_it(tmp_path, monkeypatch):
    from backend.db.models import VideoLocalMediaProfile
    from backend.services import download_ownership

    root = tmp_path / "downloads"
    session, engine = _session()
    try:
        profile = VideoLocalMediaProfile(slug="movies", name="Movies", preferred_format="format_1080p",
                                         output_template="/downloads/{{ title }}.ext")
        session.add(profile)
        session.flush()
        private, locked, in_locked = root / "Open" / "Private.mp4", root / "Open" / "Locked.mp4", root / "Closed" / "Film.mp4"
        for slug, path in (("private", private), ("locked", locked), ("film", in_locked)):
            _download(session, profile, slug, path)
        _download(session, profile, "gone", root / "Open" / "Gone.mp4")
        (root / "Open" / "Gone.mp4").unlink()
        _download(session, profile, "adopted", root / "Closed" / "Adopted.mp4", imported=True)
        session.commit()
        # The share lets VODLoft write a file whose permissions say otherwise, and refuses one that looks open.
        private.chmod(0o400)
        locked.chmod(0o777)
        refused = {locked, in_locked.parent}
        monkeypatch.setattr(download_ownership.os, "access", lambda path, _mode: Path(path) not in refused)

        assert download_ownership.unchangeable_downloads(session, root) == [in_locked, locked]

        def refuse(*_args, **_kwargs):
            raise PermissionError(1, "Operation not permitted")

        # A share that refuses new owners does not stop the hand-over.
        monkeypatch.setattr(download_ownership.os, "chown", refuse, raising=False)
        change = download_ownership.give_downloads_to(
            session, root, user=1000, group=1000, previous_user=os.lstat(root).st_uid,
        )
        assert (change.files, change.folders) == (0, 0)
    finally:
        session.close()
        engine.dispose()


def test_home_says_which_downloads_vodloft_cannot_change_until_it_can():
    from backend.db.models import AttentionState
    from backend.services.notifications.checks import report_downloads_not_ours
    from backend.types.happenings import Happening
    from sqlalchemy import select

    session, engine = _session()
    try:
        report_downloads_not_ours(session, 2, user=1000)
        session.flush()
        state = session.scalar(select(AttentionState).where(AttentionState.kind == Happening.DOWNLOADS_NOT_OURS.value))
        assert state.title == "VODLoft can't change 2 files it downloaded" and state.resolved_at is None

        report_downloads_not_ours(session, 0, user=1000)
        assert state.resolved_at is not None
    finally:
        session.close()
        engine.dispose()
