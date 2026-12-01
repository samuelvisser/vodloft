from __future__ import annotations

import os
from collections import namedtuple
from types import SimpleNamespace

import pytest
from conftest import available_artifact
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

Partition = namedtuple("Partition", "device mountpoint fstype opts")
Usage = namedtuple("Usage", "total used free")
TIB = 1024 ** 4


def _new_session() -> tuple[Session, object]:
    import backend.db.models  # noqa: F401
    from backend.db import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine), engine


@pytest.fixture
def two_disks(tmp_path, monkeypatch):
    """A download folder on a local disk with a read-only NAS share mounted inside it at nas/."""
    from backend.services import disk_space
    from config import get_settings

    root = tmp_path / "downloads"
    nas = root / "nas"
    nas.mkdir(parents=True)
    monkeypatch.setattr(get_settings().download_settings, "download_root", root)
    monkeypatch.setattr(disk_space.psutil, "disk_partitions", lambda all: [
        Partition("/dev/sda1", "/", "ext4", "rw"),
        Partition("/dev/sdb1", str(root.resolve()), "ext4", "rw,relatime"),
        Partition("nas:/media", str(nas.resolve()), "nfs4", "ro,relatime"),
        Partition("tmpfs", str(tmp_path / "elsewhere"), "tmpfs", "rw"),
    ])
    devices = {str(root.resolve()): 1, str(nas.resolve()): 2}
    monkeypatch.setattr(disk_space, "os", SimpleNamespace(
        sep=os.sep,
        W_OK=os.W_OK,
        access=os.access,
        stat=lambda path: SimpleNamespace(st_dev=devices[str(path)]),
    ))
    usages = {str(root.resolve()): Usage(8 * TIB, 6 * TIB, 2 * TIB), str(nas.resolve()): Usage(10 * TIB, 1 * TIB, 9 * TIB)}
    monkeypatch.setattr(disk_space.shutil, "disk_usage", lambda path: usages[str(path)])
    return root.resolve()


def test_every_disk_under_the_download_folder_has_its_own_room(two_disks) -> None:
    from backend.db.models import Movie, MovieMediaDownload, VideoLocalMediaProfile
    from backend.services.disk_space import DiskSpaceLevel, download_disks
    from backend.types.media_types import MediaType

    def movie(slug: str) -> Movie:
        return Movie(
            source_key="dailywire", uuid=f"{slug}-movie", type=MediaType.MOVIE.value, slug=slug, title=slug,
            extended_title=slug, author_name="Director", mature_rating="PG", description=None, duration=60,
        )

    local = VideoLocalMediaProfile(
        slug="local", name="Local movies", output_template="/downloads/movies/{{ title }}.ext",
        preferred_format="format_1080p",
    )
    on_nas = VideoLocalMediaProfile(
        slug="nas", name="NAS movies", output_template="{% set folder = title %}/downloads/nas/{{ folder }}/{{ title }}.ext",
        preferred_format="format_1080p",
    )
    session, engine = _new_session()
    try:
        session.add_all([
            MovieMediaDownload(
                media=movie("one"), local_media_profile=local, file_path=str(two_disks / "movies" / "one.mp4"),
                **(available_artifact() | {"artifact_size_bytes": 1 * TIB}),
            ),
            MovieMediaDownload(
                media=movie("two"), local_media_profile=on_nas, file_path=str(two_disks / "nas" / "two" / "two.mp4"),
                **(available_artifact() | {"artifact_size_bytes": TIB // 2}),
            ),
        ])
        session.commit()

        local_disk, nas_disk = download_disks(session)
    finally:
        session.close()
        engine.dispose()

    assert (local_disk.path, local_disk.total_bytes, local_disk.free_bytes) == ("/downloads", 8 * TIB, 2 * TIB)
    assert (local_disk.vodloft_bytes, local_disk.other_bytes) == (1 * TIB, 5 * TIB)
    assert (local_disk.level, local_disk.network, local_disk.writable) == (DiskSpaceLevel.OK, False, True)
    assert local_disk.profile_names == ["Local movies"]

    assert (nas_disk.path, nas_disk.vodloft_bytes, nas_disk.other_bytes) == ("/downloads/nas", TIB // 2, TIB // 2)
    assert (nas_disk.network, nas_disk.writable) == (True, False)
    assert nas_disk.profile_names == ["NAS movies"]


def test_a_disk_with_little_room_left_runs_low_then_almost_full(two_disks, monkeypatch) -> None:
    from backend.services import disk_space

    session, engine = _new_session()
    try:
        for free, level in ((int(0.09 * 8 * TIB), "low"), (int(0.04 * 8 * TIB), "critical")):
            monkeypatch.setattr(disk_space.shutil, "disk_usage", lambda path, free=free: Usage(8 * TIB, 8 * TIB - free, free))
            assert disk_space.download_disks(session)[0].level == level
    finally:
        session.close()
        engine.dispose()


def test_a_disk_gets_an_estimate_of_when_it_is_full_once_it_has_two_weeks_of_downloads(two_disks) -> None:
    from datetime import datetime, timedelta, timezone

    from backend.db.models import Movie, MovieMediaDownload, VideoLocalMediaProfile
    from backend.services.disk_space import DiskForecast, disk_forecasts
    from backend.types.media_types import MediaType

    profile = VideoLocalMediaProfile(
        slug="local", name="Local movies", output_template="/downloads/movies/{{ title }}.ext",
        preferred_format="format_1080p",
    )

    def download(slug: str, days_ago: int, size: int, folder: str = "movies") -> MovieMediaDownload:
        return MovieMediaDownload(
            media=Movie(
                source_key="dailywire", uuid=f"{slug}-movie", type=MediaType.MOVIE.value, slug=slug, title=slug,
                extended_title=slug, author_name="Director", mature_rating="PG", description=None, duration=60,
            ),
            local_media_profile=profile, file_path=str(two_disks / folder / f"{slug}.mp4"),
            first_downloaded_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
            **(available_artifact() | {"artifact_size_bytes": size}),
        )

    session, engine = _new_session()
    try:
        # Ten days of history on the local disk and a NAS VODLoft never downloaded to: too little to tell.
        session.add(download("recent", 10, TIB // 10))
        session.commit()
        assert disk_forecasts(session) == []

        # A download 60 days ago gives enough history; only the last 30 days count toward the rate:
        # 0.1 TiB + 0.2 TiB in 30 days fills the 2 TiB left in 200 days.
        session.add_all([download("old", 60, 5 * TIB), download("newer", 20, TIB // 5)])
        session.commit()
        (forecast,) = disk_forecasts(session)
        assert forecast.path == "/downloads"
        assert 199 <= forecast.days_until_full <= 200
        assert isinstance(forecast, DiskForecast)
    finally:
        session.close()
        engine.dispose()


def test_a_disk_mounted_read_only_is_named(two_disks) -> None:
    from backend.services.disk_space import read_only_disks

    assert read_only_disks() == ["/downloads/nas"]
