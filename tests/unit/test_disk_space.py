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
    from backend.services.disk_space import download_disks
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
    assert (local_disk.network, local_disk.writable) == (False, True)
    assert local_disk.profile_names == ["Local movies"]

    assert (nas_disk.path, nas_disk.vodloft_bytes, nas_disk.other_bytes) == ("/downloads/nas", TIB // 2, TIB // 2)
    assert (nas_disk.network, nas_disk.writable) == (True, False)
    assert nas_disk.profile_names == ["NAS movies"]


@pytest.mark.parametrize(("free_share", "days", "level"), [
    (0.09, 364, "low"), (0.09, 400, "ok"), (0.09, None, "ok"), (0.11, 30, "ok"),
    (0.04, 30, "critical"), (0.04, 400, "critical"), (0.04, None, "critical"), (0.06, 30, "low"),
])
def test_a_disk_runs_low_when_it_will_be_full_soon_and_is_almost_full_below_five_percent(free_share, days, level) -> None:
    from backend.services.disk_space import _level

    total = 8 * TIB
    assert _level(total, int(free_share * total), days) == level


def test_a_disk_gets_an_estimate_from_the_episodes_of_the_last_month_that_stay(two_disks, monkeypatch) -> None:
    import itertools
    from datetime import datetime, timedelta, timezone

    from backend.db.models import (
        Collection, CollectionLocalMediaProfile, DownloadProfile, Episode, EpisodeMediaDownload, Season,
    )
    from backend.services.disk_space import DiskForecast, disk_forecasts
    from backend.types.collection_types import CollectionType, EpisodeIdentifier
    from profile_filters import filter_rows, latest, published_days, published_since

    now = datetime.now(timezone.utc)
    session, engine = _new_session()
    try:
        locals_ = [
            CollectionLocalMediaProfile(
                slug=slug, name=slug, preferred_format="format_1080p",
                output_template=f"/downloads/{slug}/{{{{ episode_title }}}}.ext",
            )
            for slug in ("all", "rolling", "kept", "rolling-with-manual", "latest", "since", "skip-recent")
        ]
        collection = Collection(
            source_key="ytdlp", uuid="show", slug="show", title="Show", description=None, membership_level="FREE",
            sharing_url="https://www.youtube.com/@show", type=CollectionType.PODCAST.value,
            episode_identifier=EpisodeIdentifier.NUMBERED.value, author_name="Host", author_slug="host",
        )
        season = Season(collection=collection, index=1, slug="show-videos", name="Videos", season_type="regular")
        session.add_all([*locals_, collection, season])
        session.flush()

        def profile(local, *filters, delete_older_episodes: bool, manual: bool = False) -> DownloadProfile:
            row = DownloadProfile(
                collection_id=collection.id, local_media_profile_id=local.id, enable_profile=True,
                filters=filter_rows(*filters), download_with_countdown=False, redownload_final=False,
                delete_older_episodes=delete_older_episodes, retention_includes_manual=manual,
            )
            session.add(row)
            session.flush()
            return row

        keeps_all = profile(locals_[0], delete_older_episodes=True)
        rolling = profile(locals_[1], published_days(7), delete_older_episodes=True)
        stays_on_disk = profile(locals_[2], published_days(7), delete_older_episodes=False)
        with_manual = profile(locals_[3], published_days(7), delete_older_episodes=True, manual=True)
        latest_few = profile(locals_[4], latest(5), delete_older_episodes=True)
        since_a_day = profile(locals_[5], published_since((now - timedelta(days=90)).date()), delete_older_episodes=True)
        skips_recent = profile(locals_[6], published_days(2, action="skip"), delete_older_episodes=True)

        indexes = itertools.count()

        def episode(slug: str, published_days_ago: int, size: int, download_profile: DownloadProfile,
                    downloaded_days_ago: int = 1, manual: bool = False) -> None:
            item = Episode(
                uuid=slug, source_key="ytdlp", collection_id=collection.id, season_id=season.id, index=next(indexes),
                episode_identifier=slug, slug=slug, source_slug=slug, publish_status="PUBLISHED",
                sharing_url=f"https://www.youtube.com/watch?v={slug}", title=slug,
                published_date=now - timedelta(days=published_days_ago),
            )
            session.add(item)
            session.flush()
            session.add(EpisodeMediaDownload(
                type="episode", media_item_id=item.id, local_media_profile_id=download_profile.local_media_profile_id,
                download_profile_id=None if manual else download_profile.id,
                file_path=str(two_disks / "show" / f"{slug}.mp4"),
                first_downloaded_at=now - timedelta(days=downloaded_days_ago),
                **(available_artifact() | {"artifact_size_bytes": size}),
            ))
            session.flush()

        # Ten days of downloads: too little to tell.
        episode("new", 5, TIB // 10, keeps_all, downloaded_days_ago=10)
        session.commit()
        assert disk_forecasts(session) == [
            DiskForecast(path="/downloads", days_until_full=None, level="ok"),
            DiskForecast(path="/downloads/nas", days_until_full=None, level="ok"),
        ]

        # Episodes published in the last month that stay: one of a profile that keeps everything, one asked for by
        # hand in a profile whose retention leaves those alone, and one a date line leaves out but the profile does not delete.
        episode("first", 60, 5 * TIB, keeps_all, downloaded_days_ago=60)
        episode("by-hand", 20, TIB // 10, rolling, manual=True)
        episode("kept", 25, TIB // 10, stays_on_disk)
        # A "published since" line and a Skip line never delete, so their profiles keep growing too.
        episode("since", 15, TIB // 10, since_a_day)
        episode("skip-recent", 10, TIB // 10, skips_recent)
        # The back catalogue downloaded this month, and the episodes a last-N-days or latest-N line deletes again, do not count.
        episode("back-catalogue", 400, 3 * TIB, keeps_all)
        episode("rolling", 3, TIB, rolling)
        episode("by-hand-rolling", 3, TIB, with_manual, manual=True)
        episode("latest", 2, TIB, latest_few)
        session.commit()

        # 0.5 TiB in 30 days fills the 2 TiB left in 120 days.
        forecast, nas = disk_forecasts(session)
        assert nas == DiskForecast(path="/downloads/nas", days_until_full=None, level="ok")
        assert forecast == DiskForecast(path="/downloads", days_until_full=forecast.days_until_full, level="ok")
        assert 119 <= forecast.days_until_full <= 120

        # Where VODLoft only downloads new files, no retention deletes: all 3.5 TiB of the month stay.
        from config import get_settings
        from config.settings.submodels import FileChanges

        monkeypatch.setattr(get_settings().download_settings, "file_changes", FileChanges.DOWNLOAD_ONLY)
        forecast, _nas = disk_forecasts(session)
        assert 17 <= forecast.days_until_full <= 18
    finally:
        session.close()
        engine.dispose()


def test_a_disk_mounted_read_only_is_named(two_disks) -> None:
    from backend.services.disk_space import read_only_disks

    assert read_only_disks() == ["/downloads/nas"]
