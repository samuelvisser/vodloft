"""Folders that renamed files left empty are removed, and nothing that holds a file ever is."""
from __future__ import annotations

import os
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from downloader.storage import empty_folders
from downloader.storage.empty_folders import remove_emptied_folders

from test_profile_moves import library  # noqa: F401  (fixture)
from test_collection_asset_reconciliation import _active, _target, writer  # noqa: F401  (fixture)


@pytest.fixture
def root(tmp_path):
    root = (tmp_path / "downloads").resolve()
    root.mkdir()
    return root


def _folder(root: Path, *parts: str) -> Path:
    folder = root.joinpath(*parts)
    folder.mkdir(parents=True)
    return folder


def test_an_empty_folder_and_its_empty_parents_are_removed_up_to_the_root(root):
    episode = _folder(root, "Video", "show-slug", "2015-12-23 - ep-46")

    removed = remove_emptied_folders([episode], root=root)

    assert removed == [episode, episode.parent, episode.parent.parent]
    assert root.is_dir() and list(root.iterdir()) == []


@pytest.mark.parametrize("leftover", ["notes.txt", ".hidden", ".DS_Store", "Thumbs.db", "._episode.mp4"])
def test_a_folder_with_any_file_left_stays_with_its_parents(root, leftover):
    episode = _folder(root, "show-slug", "episode")
    (episode / leftover).write_text("the user's own")

    assert remove_emptied_folders([episode], root=root) == []
    assert (episode / leftover).read_text() == "the user's own"


def test_a_leftover_higher_up_stops_the_walk_there(root):
    episode = _folder(root, "show-slug", "episode")
    (root / "show-slug" / "poster.jpg").write_bytes(b"custom")

    assert remove_emptied_folders([episode], root=root) == [episode]
    assert (root / "show-slug" / "poster.jpg").read_bytes() == b"custom"


def test_a_folder_holding_an_empty_folder_or_a_link_stays(root):
    with_folder = _folder(root, "a", "episode")
    (with_folder / "extras").mkdir()
    with_link = _folder(root, "b", "episode")
    (with_link / "link").symlink_to(root / "nowhere")

    assert remove_emptied_folders([with_folder, with_link], root=root) == []
    assert (with_folder / "extras").is_dir() and (with_link / "link").is_symlink()


def test_only_the_named_folders_and_their_parents_are_tried(root):
    episode = _folder(root, "show-slug", "episode")
    untouched = _folder(root, "other-show", "empty")

    remove_emptied_folders([episode], root=root)

    assert untouched.is_dir()


def test_the_root_and_everything_outside_it_stay(root):
    outside = root.parent / "outside"
    outside.mkdir()

    assert remove_emptied_folders([root, outside, root.parent, root / ".." / "outside"], root=root) == []
    assert root.is_dir() and outside.is_dir()


def test_a_sibling_whose_name_starts_like_the_root_is_outside(root):
    sibling = root.parent / (root.name + "-backup")
    sibling.mkdir()

    assert remove_emptied_folders([sibling], root=root) == []
    assert sibling.is_dir()


def test_kept_paths_and_the_folders_holding_them_stay_even_when_empty(root):
    old = _folder(root, "Video", "old")
    new = _folder(root, "Video", "new")
    own = _folder(root, ".vodloft-quick-downloads")

    removed = remove_emptied_folders([old, new, own], root=root, keep=[new / "episode.mp4", own])

    assert removed == [old]
    assert new.is_dir() and own.is_dir() and (root / "Video").is_dir()


def test_a_linked_folder_is_not_followed_or_removed(root):
    elsewhere = root.parent / "elsewhere"
    (elsewhere / "episode").mkdir(parents=True)
    (root / "show").symlink_to(elsewhere, target_is_directory=True)
    inside = _folder(root, "real")
    (root / "alias").symlink_to(inside, target_is_directory=True)

    assert remove_emptied_folders([root / "show" / "episode", root / "show", root / "alias"], root=root) == []
    assert (elsewhere / "episode").is_dir() and (root / "show").is_symlink() and (root / "alias").is_symlink()


def test_a_root_that_is_a_link_missing_relative_or_the_filesystem_root_removes_nothing(root):
    episode = _folder(root, "show", "episode")
    alias = root.parent / "alias"
    alias.symlink_to(root, target_is_directory=True)

    assert remove_emptied_folders([alias / "show" / "episode"], root=alias) == []
    assert remove_emptied_folders([episode], root=root.parent / "missing") == []
    assert remove_emptied_folders([episode], root=Path("downloads")) == []
    assert remove_emptied_folders([episode], root=Path(root.anchor)) == []
    assert episode.is_dir()


def test_a_file_or_a_missing_path_is_left_alone(root):
    file = root / "show.mp4"
    file.write_bytes(b"media")

    assert remove_emptied_folders([file, root / "gone" / "deeper"], root=root) == []
    assert file.read_bytes() == b"media"


def test_nothing_but_rmdir_can_remove_anything(root, monkeypatch):
    """The guard of last resort: with every check passed, a folder with contents still cannot go."""
    episode = _folder(root, "show", "episode")
    (episode / "keep.txt").write_text("keep")
    monkeypatch.setattr(empty_folders, "_may_try", lambda *_: True)
    monkeypatch.setattr(empty_folders, "cleanup_os_meta_files", lambda _folder: False)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("only os.rmdir may remove")

    for module, name in ((shutil, "rmtree"), (os, "unlink"), (os, "remove"), (os, "removedirs"), (Path, "unlink")):
        monkeypatch.setattr(module, name, forbidden)

    assert remove_emptied_folders([episode], root=root) == []
    assert (episode / "keep.txt").read_text() == "keep"


def test_the_module_never_deletes_files_or_whole_trees():
    source = Path(empty_folders.__file__).read_text()
    code = source.split('"""', 2)[2]

    for forbidden in ("rmtree", "unlink", "os.remove", "removedirs", "shutil", "walk", "iterdir", "scandir"):
        assert forbidden not in code


def _rename(library, template: str):  # noqa: F811
    from task_manager.tasks.workers.rename_collection_profile_files.service import (
        run_rename_collection_profile_files,
    )

    session, collection, source, _target_profile, _episodes, _downloads, root = library
    source.output_template = template
    session.commit()
    result = run_rename_collection_profile_files(collection_id=collection.id, local_media_profile_id=source.id)
    session.expire_all()
    return result, root


def test_a_profile_rename_removes_the_folders_it_emptied(library):  # noqa: F811
    result, root = _rename(library, "/downloads/Old/Renamed {{ collection }}/{{ title }}/{{ title }}.ext")

    assert result.data["files_renamed"] == 4
    assert not (root / "Old" / "Show").exists()
    assert (root / "Old" / "Renamed show" / "Episode 1" / "Episode 1.mp4").read_bytes() == b"Episode 1"


def test_a_profile_rename_keeps_a_folder_that_still_holds_a_file_of_the_user(library):  # noqa: F811
    root = library[-1]
    (root / "Old" / "Show" / ".notes").write_text("mine")

    result, root = _rename(library, "/downloads/New/{{ collection }}/{{ title }}.ext")

    assert result.data["files_renamed"] == 4
    assert (root / "Old" / "Show" / ".notes").read_text() == "mine"
    assert sorted(path.name for path in (root / "Old" / "Show").iterdir()) == [".notes"]


def test_a_rename_that_is_rolled_back_removes_no_folder(library, monkeypatch):  # noqa: F811
    from backend.services import download_relocation

    def fail(*_args, **_kwargs):
        raise RuntimeError("database is gone")

    monkeypatch.setattr(download_relocation, "run_write_transaction", fail)
    session, collection, source, _target_profile, _episodes, downloads, root = library
    moves = [
        download_relocation.plan_download_relocation(
            download, Path(download.file_path), root / "New" / Path(download.file_path).name,
        )
        for download in downloads
    ]

    with pytest.raises(RuntimeError):
        download_relocation.relocate_downloads(moves)

    assert sorted(path.name for path in (root / "Old" / "Show").iterdir()) == [
        "Episode 1.mp4", "Episode 2.mp4", "Episode 3.mp4", "Episode 4.mp4",
    ]


def test_old_artwork_takes_its_emptied_folder_with_it(writer, monkeypatch):  # noqa: F811
    from config import get_settings
    from task_manager.tasks.workers.reconcile_collection_assets import service

    download_root = writer.plan.download_root.resolve()
    monkeypatch.setattr(get_settings().download_settings, "download_root", download_root)
    service._refresh_asset(writer.plan, _active)
    old = _target(writer)
    writer.current_root = old.parent.parent / "renamed collection"
    service._refresh_asset(replace(writer.plan, directory=writer.current_root), _active)
    writer.media_paths = [str(writer.current_root / "episode.mp4")]

    service._cleanup_old_roots(1, 1, writer.current_root, download_root, _active)

    assert not old.parent.exists()
    assert _target(writer).exists() and download_root.is_dir()


def test_old_artwork_leaves_a_folder_that_holds_something_else(writer, monkeypatch):  # noqa: F811
    from config import get_settings
    from task_manager.tasks.workers.reconcile_collection_assets import service

    download_root = writer.plan.download_root.resolve()
    monkeypatch.setattr(get_settings().download_settings, "download_root", download_root)
    service._refresh_asset(writer.plan, _active)
    old = _target(writer)
    (old.parent / "fanart-custom.jpg").write_bytes(b"mine")
    writer.current_root = old.parent.parent / "renamed collection"
    service._refresh_asset(replace(writer.plan, directory=writer.current_root), _active)
    writer.media_paths = [str(writer.current_root / "episode.mp4")]

    service._cleanup_old_roots(1, 1, writer.current_root, download_root, _active)

    assert not old.exists()
    assert (old.parent / "fanart-custom.jpg").read_bytes() == b"mine"


def _redownloaded_elsewhere(tmp_path, monkeypatch):
    from config import get_settings
    from downloader.storage.identity import inspect_artifact
    from downloader.storage.replacement import OwnedFile, PreviousDownload

    download_root = tmp_path.resolve()
    monkeypatch.setattr(get_settings().download_settings, "download_root", download_root)
    old = download_root / "Show" / "Old name" / "Episode.mp4"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old media")
    sidecar = old.with_suffix(".nfo")
    sidecar.write_bytes(b"<old />")
    new = download_root / "Show" / "New name" / "Episode.mp4"
    new.parent.mkdir()
    new.write_bytes(b"new media")
    previous = PreviousDownload(
        OwnedFile(old, inspect_artifact(old)), (OwnedFile(sidecar, inspect_artifact(sidecar)),),
    )
    execution = SimpleNamespace(result=SimpleNamespace(path=str(new)), assets=())
    return previous, execution, old, new


def test_a_redownload_under_a_new_name_removes_the_folder_it_emptied(tmp_path, monkeypatch):
    from task_manager.tasks import download_adapter

    previous, execution, old, new = _redownloaded_elsewhere(tmp_path, monkeypatch)

    download_adapter._retire_previous_after_commit(1, previous, execution)

    assert not old.parent.exists()
    assert new.read_bytes() == b"new media"


def test_a_redownload_keeps_the_old_folder_when_something_else_is_in_it(tmp_path, monkeypatch):
    from task_manager.tasks import download_adapter

    previous, execution, old, new = _redownloaded_elsewhere(tmp_path, monkeypatch)
    (old.parent / "my notes.txt").write_text("mine")

    download_adapter._retire_previous_after_commit(1, previous, execution)

    assert [path.name for path in old.parent.iterdir()] == ["my notes.txt"]


def _index_data(folder: Path) -> Path:
    """What DSM leaves beside two media files it indexed."""
    index = folder / "@eaDir"
    (index / "Episode.mp4").mkdir(parents=True)
    (index / "Episode.mp4" / "SYNOVIDEO_VIDEO_SCREENSHOT.jpg").write_bytes(b"thumb")
    (index / "Episode.mp4" / "SYNOINDEX_MEDIA_INFO").write_bytes(b"info")
    (index / "Episode.nfo@SynoEAStream").write_bytes(b"attributes")
    (index / "Episode.jpg@SynoResource").write_bytes(b"resource")
    return index


def test_a_folder_holding_only_synology_index_data_is_removed(root):
    episode = _folder(root, "show-slug", "episode")
    _index_data(episode)
    _index_data(episode.parent)

    removed = remove_emptied_folders([episode], root=root)

    assert removed == [episode, episode.parent]
    assert list(root.iterdir()) == []


def test_index_data_beside_any_other_file_stays(root):
    episode = _folder(root, "show-slug", "episode")
    index = _index_data(episode)
    (episode / "notes.txt").write_text("mine")

    assert remove_emptied_folders([episode], root=root) == []
    assert (index / "Episode.mp4" / "SYNOINDEX_MEDIA_INFO").read_bytes() == b"info"


def _unexpected_file(index: Path) -> None:
    (index / "holiday.mp4").write_bytes(b"mine")


def _unexpected_file_in_a_media_folder(index: Path) -> None:
    (index / "Episode.mp4" / "cover.jpg").write_bytes(b"mine")


def _attribute_name_one_level_down(index: Path) -> None:
    (index / "Episode.mp4" / "mine@SynoResource").write_bytes(b"mine")


def _folder_one_level_too_deep(index: Path) -> None:
    (index / "Episode.mp4" / "SYNO_deeper").mkdir()


def _link_to_a_file(index: Path) -> None:
    target = index.parent.parent / "target.mp4"
    target.write_bytes(b"mine")
    (index / "SYNO_link").symlink_to(target)


def _link_to_a_folder(index: Path) -> None:
    target = index.parent.parent / "target"
    target.mkdir()
    (target / "SYNO_keep").write_bytes(b"mine")
    (index / "Linked.mp4").symlink_to(target, target_is_directory=True)


def _named_pipe(index: Path) -> None:
    os.mkfifo(index / "SYNO_pipe")


@pytest.mark.parametrize("spoil", [
    _unexpected_file, _unexpected_file_in_a_media_folder, _attribute_name_one_level_down,
    _folder_one_level_too_deep, _link_to_a_file, _link_to_a_folder, _named_pipe,
])
def test_index_data_holding_anything_synology_does_not_write_is_left_whole(root, spoil):
    episode = _folder(root, "show-slug", "episode")
    index = _index_data(episode)
    spoil(index)
    before = sorted(path.relative_to(root) for path in root.rglob("*"))

    assert remove_emptied_folders([episode], root=root) == []
    assert sorted(path.relative_to(root) for path in root.rglob("*")) == before
    assert (index / "Episode.mp4" / "SYNOVIDEO_VIDEO_SCREENSHOT.jpg").read_bytes() == b"thumb"


def test_an_index_folder_that_is_a_link_is_not_followed(root):
    episode = _folder(root, "show-slug", "episode")
    elsewhere = _index_data(_folder(root, "elsewhere"))
    (episode / "@eaDir").symlink_to(elsewhere, target_is_directory=True)

    assert remove_emptied_folders([episode], root=root) == []
    assert (elsewhere / "Episode.mp4" / "SYNOINDEX_MEDIA_INFO").read_bytes() == b"info"


@pytest.mark.parametrize("name", ["@eadir", "eaDir", "@eaDir2", ".@eaDir"])
def test_only_the_exact_index_folder_name_counts(root, name):
    episode = _folder(root, "show-slug", "episode")
    _index_data(episode).rename(episode / name)

    assert remove_emptied_folders([episode], root=root) == []
    assert (episode / name / "Episode.mp4" / "SYNOINDEX_MEDIA_INFO").exists()


def test_index_data_is_only_removed_from_folders_the_cleanup_may_remove(root):
    kept = _folder(root, "Video")
    _index_data(kept)
    _index_data(root)

    assert remove_emptied_folders([kept, root], root=root, keep=[kept / "new" / "episode.mp4"]) == []
    assert (kept / "@eaDir").is_dir() and (root / "@eaDir").is_dir()


DS_STORE = b"\x00\x00\x00\x01Bud1" + b"\x00" * 24
APPLE_DOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00" + b"\x00" * 24
WINDOWS_DATABASE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 24


def _os_metadata(folder: Path) -> None:
    """Everything macOS, Windows and a Synology NAS leave in a folder they showed."""
    (folder / ".DS_Store").write_bytes(DS_STORE)
    (folder / "._Episode.mp4").write_bytes(APPLE_DOUBLE)
    (folder / "Thumbs.db").write_bytes(WINDOWS_DATABASE)
    (folder / "ehthumbs.db").write_bytes(WINDOWS_DATABASE)
    (folder / "ehthumbs_vista.db").write_bytes(WINDOWS_DATABASE)
    (folder / ".AppleDouble").mkdir()
    (folder / ".AppleDouble" / ".Parent").write_bytes(APPLE_DOUBLE)
    (folder / ".AppleDouble" / "Episode.mp4").write_bytes(APPLE_DOUBLE)
    _index_data(folder)


@pytest.mark.parametrize("name, content", [
    (".DS_Store", DS_STORE),
    ("._Episode.mp4", APPLE_DOUBLE),
    ("Thumbs.db", WINDOWS_DATABASE),
    ("ehthumbs.db", WINDOWS_DATABASE),
    ("ehthumbs_vista.db", WINDOWS_DATABASE),
])
def test_a_folder_holding_only_one_os_metadata_file_is_removed(root, name, content):
    episode = _folder(root, "show-slug", "episode")
    (episode / name).write_bytes(content)

    assert remove_emptied_folders([episode], root=root) == [episode, episode.parent]


def test_a_folder_holding_every_kind_of_os_metadata_together_is_removed(root):
    episode = _folder(root, "show-slug", "episode")
    _os_metadata(episode)
    (episode.parent / ".DS_Store").write_bytes(DS_STORE)

    assert remove_emptied_folders([episode], root=root) == [episode, episode.parent]
    assert list(root.iterdir()) == []


@pytest.mark.parametrize("name, content", [
    ("notes.txt", b"mine"),
    (".hidden", b"mine"),
    ("Episode.mp4", b"media"),
    ("Episode.mp4", DS_STORE),
    ("._", APPLE_DOUBLE),
    ("desktop.ini", b"[.ShellClassInfo]"),
    (".directory", b"[Desktop Entry]"),
    ("thumbs.db", WINDOWS_DATABASE),
    (".DS_store", DS_STORE),
])
def test_os_metadata_beside_any_other_file_is_left_whole(root, name, content):
    episode = _folder(root, "show-slug", "episode")
    _os_metadata(episode)
    (episode / name).write_bytes(content)
    before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    assert remove_emptied_folders([episode], root=root) == []
    assert {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()} == before


@pytest.mark.parametrize("name", [".DS_Store", "._Episode.mp4", "Thumbs.db", "ehthumbs.db"])
def test_a_file_with_a_metadata_name_but_not_its_header_is_the_users(root, name):
    episode = _folder(root, "show-slug", "episode")
    (episode / ".DS_Store").write_bytes(DS_STORE)
    (episode / name).write_bytes(b"something of the user's own, under that name")

    assert remove_emptied_folders([episode], root=root) == []
    assert (episode / name).read_bytes() == b"something of the user's own, under that name"


def _replace(path: Path, make) -> None:
    path.unlink()
    make(path)


@pytest.mark.parametrize("make", [
    lambda folder: _replace(folder / ".DS_Store", Path.mkdir),
    lambda folder: _replace(folder / "Thumbs.db", lambda path: path.symlink_to(path.parent.parent / "target.db")),
    lambda folder: _replace(folder / "._Episode.mp4", os.mkfifo),
    lambda folder: (folder / ".AppleDouble" / "Episode.mp4").write_bytes(b"mine"),
    lambda folder: (folder / ".AppleDouble" / "inner").mkdir(),
    lambda folder: (folder / "#recycle").mkdir(),
    lambda folder: (folder / ".Trashes").mkdir(),
    lambda folder: (folder / ".Spotlight-V100").mkdir(),
])
def test_anything_that_only_looks_like_os_metadata_keeps_the_whole_folder(root, make):
    episode = _folder(root, "show-slug", "episode")
    (episode.parent / "target.db").write_bytes(WINDOWS_DATABASE)
    _os_metadata(episode)
    make(episode)
    before = sorted(path.relative_to(root) for path in root.rglob("*"))

    assert remove_emptied_folders([episode], root=root) == []
    assert sorted(path.relative_to(root) for path in root.rglob("*")) == before
    assert (episode.parent / "target.db").read_bytes() == WINDOWS_DATABASE


def test_os_metadata_is_left_alone_when_the_folder_is_already_empty_or_kept(root):
    from downloader.storage.os_metadata import cleanup_os_meta_files

    empty = _folder(root, "empty")
    kept = _folder(root, "Video")
    (kept / ".DS_Store").write_bytes(DS_STORE)

    assert cleanup_os_meta_files(empty) is False
    assert remove_emptied_folders([kept], root=root, keep=[kept / "new" / "episode.mp4"]) == []
    assert (kept / ".DS_Store").read_bytes() == DS_STORE
