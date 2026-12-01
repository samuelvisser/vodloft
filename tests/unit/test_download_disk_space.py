from __future__ import annotations

import shutil
from collections import namedtuple
from pathlib import Path

import pytest

from downloader.capacity import DownloadResources
from downloader.errors import DownloadCanceled
from downloader.lifecycle import DownloadTracker
from downloader.models import DownloadResult
from downloader.plan import ResolvedDownloadSource, build_download_plan
from downloader.storage import space
from downloader.storage.space import space_shortage, wait_for_free_space

_Usage = namedtuple("_Usage", "total used free")
_GB = 1024 ** 3


def _free(*values: int):
    """A disk_usage that reports each free value in turn, then keeps the last."""
    left = list(values)

    def usage(_path):
        free = left.pop(0) if len(left) > 1 else left[0]
        return _Usage(100 * _GB, 100 * _GB - free, free)
    return usage


def test_a_disk_with_too_little_room_is_short(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", _free(2 * _GB))
    shortage = space_shortage((tmp_path / "not" / "made" / "yet",), needed_bytes=3 * _GB)
    assert shortage is not None
    assert shortage.path == tmp_path
    assert (shortage.free_bytes, shortage.needed_bytes) == (2 * _GB, 3 * _GB)
    assert space_shortage((tmp_path,), needed_bytes=2 * _GB) is None


def test_nothing_to_keep_free_never_waits(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", _free(0))
    assert space_shortage((tmp_path,), needed_bytes=0) is None


def test_one_disk_is_measured_once(tmp_path, monkeypatch):
    measured = []
    monkeypatch.setattr(shutil, "disk_usage", lambda path: measured.append(path) or _Usage(10 * _GB, 0, 10 * _GB))
    (tmp_path / "temp").mkdir()
    (tmp_path / "library").mkdir()
    assert space_shortage((tmp_path / "temp", tmp_path / "library"), needed_bytes=_GB) is None
    assert len(measured) == 1


def test_a_disk_that_cannot_be_read_does_not_hold_downloads(tmp_path, monkeypatch):
    def unreadable(_path):
        raise OSError("gone")
    monkeypatch.setattr(shutil, "disk_usage", unreadable)
    assert space_shortage((tmp_path,), needed_bytes=_GB) is None


def test_waits_until_there_is_room(tmp_path, monkeypatch):
    monkeypatch.setattr(space, "_CHECK_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(shutil, "disk_usage", _free(_GB // 2, _GB // 2, 2 * _GB))
    heard = []
    wait_for_free_space((tmp_path,), needed_bytes=_GB, waiting=heard.append)
    assert [value is not None for value in heard] == [True, False]
    assert heard[0].free_bytes == _GB // 2


def test_waiting_for_room_can_be_canceled(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", _free(0))
    with pytest.raises(DownloadCanceled):
        wait_for_free_space((tmp_path,), needed_bytes=_GB, should_cancel=lambda: True)


def test_a_download_waits_for_room_before_it_starts(tmp_path, monkeypatch):
    from downloader import coordinator

    monkeypatch.setattr(space, "_CHECK_EVERY_SECONDS", 0.01)
    # The file (1 GB) and the space to keep free (1 GB) need 2 GB: first there is 1.5 GB, then 3 GB.
    monkeypatch.setattr(shutil, "disk_usage", _free(_GB + _GB // 2, 3 * _GB))
    started = []

    def download(_url, destination, **_kwargs):
        started.append(True)
        Path(destination).write_bytes(b"media")
        return DownloadResult(destination, 5)
    monkeypatch.setattr(coordinator, "download_file", download)
    reasons = []
    original = DownloadTracker.wait
    monkeypatch.setattr(
        DownloadTracker, "wait",
        lambda self, activity, reason, until=None: reasons.append(reason) or original(self, activity, reason, until),
    )
    with DownloadTracker() as tracker:
        value = build_download_plan(
            source=ResolvedDownloadSource("https://media.test/media.mp4", "1080p", False, False, "mp4", False, expected_bytes=_GB),
            requested_destination=tmp_path / "library" / "Example.mp4",
            download_mode="temporary", temporary_root=tmp_path / "temp", attempt_id=tracker.attempt_id,
            keep_free_bytes=_GB,
        )
        execution = coordinator.execute_download_plan(value, tracker=tracker, resources=DownloadResources())
        assert Path(execution.result.path).read_bytes() == b"media"
        execution.cleanup_workspace()
    assert "disk_space" in reasons
    assert reasons[reasons.index("disk_space") + 1] is None
    assert started == [True]
