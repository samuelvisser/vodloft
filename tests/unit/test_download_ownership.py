"""Only what VODLoft wrote in the download folder changes owner when the user it runs as changes."""
from __future__ import annotations

import os
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import use_database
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
    return download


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


def _state(session, kind="downloads_not_ours"):
    from backend.db.models import AttentionState
    from sqlalchemy import select

    session.rollback()
    session.expire_all()
    return session.scalar(select(AttentionState).where(
        AttentionState.kind == kind, AttentionState.resolved_at.is_(None),
    ))


def _refused_paths(session) -> list[str]:
    return [file["path"] for file in _state(session).data["files"]]


def _movie_profile(session):
    from backend.db.models import VideoLocalMediaProfile

    profile = VideoLocalMediaProfile(slug="movies", name="Movies", preferred_format="format_1080p",
                                     output_template="/downloads/{{ title }}.ext")
    session.add(profile)
    session.flush()
    return profile


def test_home_says_which_downloads_vodloft_cannot_change_until_it_can(tmp_path, monkeypatch):
    from backend.db.core import run_write_transaction
    from backend.services import download_ownership
    from backend.services.notifications.checks import run_checks

    session, engine = _session()
    use_database(engine)
    # The checks beside it ask GitHub and the disks.
    monkeypatch.setattr("backend.services.notifications.checks.latest_release", lambda: None)
    monkeypatch.setattr("backend.services.notifications.checks.sources_with_problems", list)
    try:
        found = [tmp_path / "one.mp4", tmp_path / "two.mp4"]
        for path in found:
            path.write_bytes(b"media")
        refused = set(found)
        monkeypatch.setattr(download_ownership.os, "access", lambda path, _mode: Path(path) not in refused)
        run_write_transaction(lambda w: download_ownership.report_unchangeable(
            w, [download_ownership.RefusedFile.look_at(path) for path in found],
        ))
        assert _state(session).title == "VODLoft can't change 2 files it downloaded"

        refused.discard(found[0])
        run_checks(include_slow=True)
        assert _state(session) is not None
        refused.clear()
        run_checks(include_slow=True)
        assert _state(session) is None

        run_write_transaction(lambda w: download_ownership.report_unchangeable(
            w, [download_ownership.RefusedFile.look_at(tmp_path / f"{number}.mp4") for number in range(1000)],
        ))
        assert _state(session).title == "VODLoft can't change more than 200 files it downloaded"
        assert len(_state(session).data["files"]) == 201
    finally:
        session.close()
        engine.dispose()


def test_a_refusal_is_a_problem_for_what_vodloft_downloaded_and_a_tip_for_an_adopted_file(tmp_path, monkeypatch):
    from backend.db.models.media_download import MediaDownloadHistory
    from backend.services import download_ownership
    from backend.services.notifications.checks import downloads_changeable_check
    from backend.db.core import run_write_transaction
    from backend.types.media_download_history_types import MediaDownloadHistoryAction

    session, engine = _session()
    use_database(engine)
    try:
        profile = _movie_profile(session)
        ours, adopted = tmp_path / "Ours.mp4", tmp_path / "Adopted.mp4"
        ours_id = _download(session, profile, "ours", ours).id
        adopted_id = _download(session, profile, "adopted", adopted, imported=True).id
        session.commit()

        # It failed for a reason that has nothing to do with what VODLoft may change.
        assert download_ownership.refused_change({ours_id: [ours]}, RuntimeError("ffmpeg failed")) is None
        assert _state(session) is None
        # A share that refuses what it said it allows.
        refusal = download_ownership.refused_change(
            {ours_id: [ours]}, PermissionError(13, "Permission denied", str(ours)), action="delete",
        )
        assert str(refusal) == f"VODLoft has no permission to delete {ours}. It may belong to another user."
        assert _refused_paths(session) == [str(ours)]
        assert download_ownership.changeable_again() == [False]

        monkeypatch.setattr(download_ownership.os, "access", lambda *_args: False)
        refusal = download_ownership.refused_change({adopted_id: [adopted]}, action="delete")
        assert str(refusal) == (
            f"VODLoft has no permission to delete {adopted}. VODLoft adopted this file instead of downloading it, so it "
            "may belong to another user or be read-only."
        )
        assert _refused_paths(session) == [str(ours)]
        assert _state(session, "adopted_not_ours").title == "VODLoft can't change 1 file it adopted"
        run_write_transaction(lambda w: downloads_changeable_check(w, [True]))
        assert _state(session, "adopted_not_ours") is None and _state(session) is not None

        # Once VODLoft downloaded it again, the file is its own.
        session.add(MediaDownloadHistory(media_download_id=adopted_id, action=MediaDownloadHistoryAction.COMPLETED.value))
        session.commit()
        download_ownership.refused_change({adopted_id: [adopted]})
        assert _refused_paths(session) == [str(adopted), str(ours)]
        assert _state(session, "adopted_not_ours") is None
    finally:
        session.close()
        engine.dispose()


def test_adopted_files_are_checked_right_away(tmp_path, monkeypatch):
    from backend.db.models.media_download import MediaDownloadAsset
    from backend.services import download_ownership
    from backend.services.attention import FOREVER, put_off

    session, engine = _session()
    use_database(engine)
    try:
        profile = _movie_profile(session)
        fine, closed = tmp_path / "Fine.mp4", tmp_path / "Closed.mp4"
        subtitles, playlist = tmp_path / "Closed.en.srt", tmp_path / "Bundle.m3u8"
        segment = download_ownership.hls_asset_root(playlist) / "1.ts"
        _download(session, profile, "fine", fine, imported=True)
        download = _download(session, profile, "closed", closed, imported=True)
        download.assets.append(MediaDownloadAsset(asset_key="subtitles-en", kind="subtitle", path=str(subtitles), suffix=".en.srt"))
        bundle_id = _download(session, profile, "bundle", playlist, imported=True).id
        for path in (subtitles, segment):
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"media")
        session.commit()
        refused = {closed, subtitles, segment}
        monkeypatch.setattr(download_ownership.os, "access", lambda path, _mode: Path(path) not in refused)

        download_ownership.check_adopted([fine])
        assert _state(session, "adopted_not_ours") is None
        download_ownership.check_adopted([fine, closed, playlist])
        state = _state(session, "adopted_not_ours")
        assert state.title == "VODLoft can't change 3 files it adopted"
        # The files of an HLS bundle are named by their folder.
        assert state.data["access"]["bundles"] == [str(segment.parent)]
        assert state.data["access"]["paths"] == sorted([str(closed), str(subtitles)])
        assert _state(session) is None
        assert {file["downloadId"] for file in state.data["files"]} == {download.id, bundle_id}
        assert download_ownership.changeable_again() == []

        # A tip that was dismissed comes back for other files, not for the same ones.
        for path, stays_away in ((closed, True), (fine, False)):
            refused.add(path)
            put_off(session, state.id, FOREVER)
            session.commit()
            download_ownership.check_adopted([path])
            state = _state(session, "adopted_not_ours")
            assert (state.put_off_until is not None) == stays_away
        refused.clear()
        assert download_ownership.changeable_again() == [True]
    finally:
        session.close()
        engine.dispose()


def test_a_refused_move_or_metadata_update_is_told_on_home(tmp_path, monkeypatch):
    from backend.services import download_ownership, download_relocation
    from backend.services.metadata_rewrite import MetadataRewrite, MetadataRewritePlan
    from downloader.storage.relocation import PathMove
    from task_manager.tasks.helpers import metadata_files

    session, engine = _session()
    use_database(engine)
    try:
        profile = _movie_profile(session)
        moved, tagged = tmp_path / "Moved.mp4", tmp_path / "Tagged.mp4"
        moved_id = _download(session, profile, "moved", moved).id
        tagged_id = _download(session, profile, "tagged", tagged).id
        session.commit()

        def refuse(*_args, **_kwargs):
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(download_ownership.os, "access", lambda *_args: False)
        monkeypatch.setattr(download_relocation.RelocationTransaction, "execute", refuse)
        monkeypatch.setattr(metadata_files, "rewrite_metadata", refuse)

        target = tmp_path / "New.mp4"
        with pytest.raises(download_ownership.FilesRefusedError, match="no permission to move"):
            download_relocation.relocate_downloads([download_relocation.DownloadRelocation(
                download_id=moved_id, source=moved, destination=target, paths=(PathMove(moved, target),), assets=(),
            )])
        assert _refused_paths(session) == [str(moved)]
        counts = metadata_files.write_planned_files(MetadataRewritePlan(rewrites=[MetadataRewrite(
            download_id=tagged_id, media_path=tagged, tags={}, cleared_tags=(), nfo=None, nfo_path=None,
        )]))
        assert counts.failed_downloads == [tagged_id]
        assert (counts.files_failed, counts.files_refused) == (0, 1)
        assert _refused_paths(session) == [str(tagged), str(moved)]
    finally:
        session.close()
        engine.dispose()


def test_the_access_steps_name_exactly_the_refused_files_and_the_folders_vodloft_needs(tmp_path, monkeypatch):
    from backend.services import download_ownership

    open_folder, closed_folder = tmp_path / "open", tmp_path / "closed"
    files = [open_folder / "one.mp4", closed_folder / "two.mp4", closed_folder / "three.mp4"]
    for path in files:
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"media")
    monkeypatch.setattr(download_ownership.os, "access", lambda path, _mode: Path(path) == open_folder)
    monkeypatch.setattr(download_ownership.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(download_ownership.os, "getegid", lambda: 1001)
    refused = [download_ownership.RefusedFile.look_at(path) for path in files]
    assert [download_ownership.RefusedFile.from_data(file.as_data()) for file in refused] == refused

    access = download_ownership.file_access(refused)
    assert access["user"] == "1000:1001"
    assert access["paths"] == sorted(str(path) for path in [*files, closed_folder])
    assert download_ownership.file_access(refused, delete=True)["paths"] == sorted(str(path) for path in files)
    owned = [replace(file, owner="1026:100") for file in refused]
    assert download_ownership.file_access(owned)["owner"] == "1026:100"
    # VODLoft cannot run as root, nor as several owners.
    assert download_ownership.file_access([replace(file, owner="0:0") for file in refused])["owner"] is None
    assert download_ownership.file_access([owned[0], replace(owned[1], owner="1027:100")])["owner"] is None


def test_outside_a_container_vodloft_can_join_the_group_that_has_all_of_the_files(tmp_path, monkeypatch):
    from backend.services import download_ownership

    path = tmp_path / "one.mp4"
    path.write_bytes(b"media")
    folder_group = tmp_path.stat().st_gid
    monkeypatch.setattr(download_ownership, "_in_container", lambda: False)
    monkeypatch.setattr(download_ownership.grp, "getgrgid", lambda gid: SimpleNamespace(gr_name=f"group{gid}"))
    monkeypatch.setattr(download_ownership.pwd, "getpwuid", lambda _uid: SimpleNamespace(pw_name="vodloft"))
    file = replace(download_ownership.RefusedFile.look_at(path), owner="1026:100", folder_too=False)
    other = replace(file, owner="1027:100")

    assert download_ownership.file_access([file, other])["group"] == {"name": "group100", "user": "vodloft"}
    # Not root's group, not two groups, and not when the folder VODLoft needs is another group's.
    assert "group" not in download_ownership.file_access([replace(file, owner="1026:0")])
    assert "group" not in download_ownership.file_access([file, replace(file, owner="1026:101")])
    assert folder_group != 100
    assert "group" not in download_ownership.file_access([replace(file, folder_too=True)])
    assert "group" not in download_ownership.file_access([file], delete=True)
    monkeypatch.setattr(download_ownership, "_in_container", lambda: True)
    assert "group" not in download_ownership.file_access([file])


@pytest.fixture
def files_left_alone(monkeypatch):
    """VODLoft set to leave downloaded files as they are."""
    from config import get_settings

    monkeypatch.setattr(get_settings().download_settings, "change_downloaded_files", False)


def test_where_vodloft_leaves_files_alone_it_never_deletes_one_and_home_lists_them(tmp_path, files_left_alone):
    from backend.services import download_ownership
    from backend.services.notifications.checks import left_files_check
    from backend.db.core import run_write_transaction
    from task_manager.tasks.media_download_operations import ArtifactRemoval, delete_download_files

    session, engine = _session()
    use_database(engine)
    try:
        profile = _movie_profile(session)
        media, nfo = tmp_path / "Film.mp4", tmp_path / "Film.nfo"
        download_id = _download(session, profile, "film", media, sidecar=nfo).id
        session.commit()
        removal = ArtifactRemoval(str(media), (str(nfo),))

        with pytest.raises(download_ownership.FilesRefusedError) as refused:
            delete_download_files(download_id, removal)
        assert str(refused.value) == f"VODLoft doesn't change downloaded files, so delete 2 files, such as {media} yourself."
        assert refused.value.access["deletes"] == [download_id]
        assert refused.value.access["paths"] == sorted([str(media), str(nfo)])
        # It did not even try.
        assert media.exists() and nfo.exists()
        state = _state(session, "files_to_delete")
        assert state.title == "2 files for you to delete"
        assert state.data["access"]["deletes"] == [download_id]
        # Nothing says VODLoft lacks access: it needs none.
        assert _state(session) is None

        # The user deleted one; the list follows once Home looks again.
        nfo.unlink()
        run_write_transaction(lambda w: left_files_check(w, download_ownership.left_files_still_there()))
        assert [file["path"] for file in _state(session, "files_to_delete").data["files"]] == [str(media)]
        # Once they are all gone, deleting the download in VODLoft goes through, and Home says no more.
        media.unlink()
        delete_download_files(download_id, removal)
        assert _state(session, "files_to_delete") is None
    finally:
        session.close()
        engine.dispose()


def test_files_that_are_no_longer_a_downloads_need_no_delete_in_vodloft(tmp_path, files_left_alone):
    from backend.services import download_ownership

    session, engine = _session()
    use_database(engine)
    try:
        old = tmp_path / "Old.mp4"
        old.write_bytes(b"media")
        refusal = download_ownership.left_to_delete([(None, old)])
        assert refusal.access["deletes"] == []
        refusal = download_ownership.left_to_delete([(7, old)], then="Then download it again.", tell_home=False)
        assert refusal.access["then"] == "Then download it again."
        assert download_ownership.left_to_delete([(None, tmp_path / "Gone.mp4")], tell_home=False) is None
    finally:
        session.close()
        engine.dispose()


def test_where_vodloft_leaves_files_alone_nothing_moves_or_is_rewritten(tmp_path, files_left_alone):
    from backend.services import download_relocation
    from backend.services.download_options import effective_download_mode
    from backend.services.metadata_rewrite import MetadataRewrite, MetadataRewritePlan
    from config.settings.submodels import DownloadMode
    from downloader.storage.relocation import PathMove
    from task_manager.tasks.helpers import metadata_files

    session, engine = _session()
    use_database(engine)
    try:
        profile = _movie_profile(session)
        profile.download_mode = "direct"
        media = tmp_path / "Film.mp4"
        download_id = _download(session, profile, "film", media).id
        session.commit()

        assert effective_download_mode(profile) is DownloadMode.TEMPORARY
        target = tmp_path / "New" / "Film.mp4"
        assert download_relocation.relocate_downloads([download_relocation.DownloadRelocation(
            download_id=download_id, source=media, destination=target, paths=(PathMove(media, target),), assets=(),
        )]) == (0, 1)
        assert media.exists() and not target.exists()

        before = media.read_bytes()
        counts = metadata_files.write_planned_files(MetadataRewritePlan(rewrites=[MetadataRewrite(
            download_id=download_id, media_path=media, tags={"title": "New"}, cleared_tags=(), nfo=None, nfo_path=None,
        )]))
        assert (counts.files_left, counts.files_updated, counts.files_failed) == (1, 0, 0)
        # Not written, so it stays outdated, for when VODLoft may change files again.
        assert counts.failed_downloads == [download_id]
        assert media.read_bytes() == before
        assert "left 1 file(s) as they are" in counts.summary()
    finally:
        session.close()
        engine.dispose()


def test_setting_vodloft_to_leave_files_alone_ends_what_home_says_about_access(tmp_path, monkeypatch):
    from config import get_settings
    from backend.db.core import run_write_transaction
    from backend.services import download_ownership

    session, engine = _session()
    use_database(engine)
    try:
        profile = _movie_profile(session)
        media = tmp_path / "Film.mp4"
        download_id = _download(session, profile, "film", media).id
        session.commit()
        monkeypatch.setattr(download_ownership.os, "access", lambda *_args: False)
        download_ownership.refused_change({download_id: [media]})
        assert _state(session) is not None

        monkeypatch.setattr(get_settings().download_settings, "change_downloaded_files", False)
        run_write_transaction(download_ownership.files_left_alone_changed)
        assert _state(session) is None
        # Nor does adopting a file it may not change say so.
        download_ownership.check_adopted([media])
        assert _state(session, "adopted_not_ours") is None
    finally:
        session.close()
        engine.dispose()


def test_a_preview_shows_no_files_moving_where_vodloft_leaves_them_alone(files_left_alone):
    from backend.services.change_preview import ChangePreview, Effects, MovedFile, MovedPart, ProfileFilesChange, RenamedFiles
    from sources import Names

    preview = ChangePreview(effects=Effects(
        moved=[MovedPart("Shorts", Names("short", "shorts"), 2, "Season 2", ["A"], files_moved=1,
                         files=[MovedFile("A", "/a.mp4", "/b.mp4")])],
        renamed=[RenamedFiles("Show", 1, [MovedFile("B", "/c.mp4", "/d.mp4")])],
        profile_files=[ProfileFilesChange("Videos", 1, 1)],
    ), no_room="No room")
    # The videos still move to their new season in VODLoft; their files stay where they are.
    assert preview.effects.moved[0].count == 2
    assert (preview.effects.moved[0].files_moved, preview.effects.moved[0].files) == (0, [])
    assert (preview.effects.renamed, preview.effects.profile_files, preview.no_room) == ([], [], None)
