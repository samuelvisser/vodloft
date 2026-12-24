"""How much room the disks under the download folder have left."""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path

import psutil
from sqlalchemy import and_, func, not_, or_, select, true
from sqlalchemy.orm import Session

from backend.db.datetime_types import utc_datetime
from backend.db.models import (
    DownloadProfile, DownloadProfileFilter, Episode, EpisodeMediaDownload, LocalMediaProfileBase, MediaDownloadBase,
)
from backend.types.download_profile_types import DATE_FIELDS, EpisodeFilterAction
from backend.services.storage_used import is_physical_download, storage_size_bytes_sum
from backend.services.download_options import file_changes
from config import get_settings

DOWNLOADS_FOLDER = "/downloads"
# A disk runs low when less than this share of it is free and it will be full within this time at the rate its library
# grows, and is almost full below the second share however slowly it fills. Without an estimate it never runs low.
_LOW_SHARE, _LOW_WITHIN_DAYS = 0.10, 365
_CRITICAL_SHARE = 0.05
# How far back new episodes count toward the growth rate, and how much history a disk needs before it gets an estimate.
_RATE_WINDOW = timedelta(days=30)
_MINIMUM_HISTORY = timedelta(days=14)
# Tags that only set a variable up or comment, which a template may start with before its path.
_SETUP_TAGS = re.compile(r"\{%-?\s*set\b.*?%\}|\{#.*?#\}", re.DOTALL)
# File systems that reach another computer over the network.
_NETWORK_FILE_SYSTEMS = frozenset({
    "nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "sshfs", "afpfs", "fuse.rclone", "9p", "davfs", "fuse.davfs2",
})


class DiskSpaceLevel(str, Enum):
    OK = "ok"
    LOW = "low"
    CRITICAL = "critical"


@dataclass(frozen=True)
class DownloadDisk:
    """One disk the download folder writes to, named by the folder it is mounted on."""

    path: str
    total_bytes: int
    free_bytes: int
    vodloft_bytes: int
    other_bytes: int
    network: bool
    writable: bool
    profile_names: list[str]


def _partitions() -> list:
    try:
        return psutil.disk_partitions(all=True)
    except OSError:
        return []


def _partition_of(folder: Path, partitions: list):
    """The mounted file system a folder is on: the one mounted deepest above it."""
    holding = [partition for partition in partitions if folder.is_relative_to(Path(partition.mountpoint))]
    return max(holding, key=lambda partition: len(Path(partition.mountpoint).parts), default=None)


def _mount_points(root: Path, partitions: list) -> list[Path]:
    """The download folder and every folder inside it that another disk is mounted on, one per disk."""
    candidates = [root]
    for partition in partitions:
        mount = Path(partition.mountpoint)
        if mount != root and mount.is_relative_to(root):
            candidates.append(mount)
    seen: set[int] = set()
    mounts: list[Path] = []
    for mount in sorted(set(candidates), key=lambda path: (len(path.parts), str(path))):
        try:
            device = os.stat(mount).st_dev
        except OSError:
            continue
        if device not in seen:
            seen.add(device)
            mounts.append(mount)
    return mounts


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _inside(folder: Path):
    return MediaDownloadBase.file_path.like(_escape_like(str(folder).rstrip(os.sep) + os.sep) + "%", escape="\\")


def _deepest(folder: Path, mounts: list[Path]) -> Path | None:
    holding = [mount for mount in mounts if folder.is_relative_to(mount)]
    return max(holding, key=lambda mount: len(mount.parts), default=None)


def _profile_folder(root: Path, output_template: str) -> Path:
    """The folder a profile's output template always saves in: the part before its first variable."""
    fixed = _SETUP_TAGS.sub("", output_template).split("{", 1)[0]
    folder = fixed.rsplit("/", 1)[0]
    if folder.startswith(DOWNLOADS_FOLDER):
        folder = folder[len(DOWNLOADS_FOLDER):]
    return (root / folder.lstrip("/")).resolve()


def _on_disk(mount: Path, mounts: list[Path]):
    """The downloads whose file is on this disk and not on a disk mounted deeper inside it."""
    deeper = [other for other in mounts if other != mount and other.is_relative_to(mount)]
    return and_(_inside(mount), *(not_(_inside(other)) for other in deeper))


def _display_path(root: Path, mount: Path) -> str:
    relative = mount.relative_to(root).as_posix()
    return DOWNLOADS_FOLDER if relative == "." else f"{DOWNLOADS_FOLDER}/{relative}"


def _writable(mount: Path, partition) -> bool:
    """Whether VODLoft can save files on a disk: it is not mounted read-only and the folder lets it write."""
    options = set(partition.opts.split(",")) if partition else set()
    return "ro" not in options and os.access(mount, os.W_OK)


def read_only_disks() -> list[str]:
    """The disks under the download folder VODLoft cannot save downloads on, by the folder they are mounted on."""
    root = Path(get_settings().download_settings.download_root).resolve()
    partitions = _partitions()
    return [
        _display_path(root, mount) for mount in _mount_points(root, partitions)
        if not _writable(mount, _partition_of(mount, partitions))
    ]


def _level(total: int, free: int, days_until_full: int | None) -> DiskSpaceLevel:
    share = free / total if total else 1
    if share < _CRITICAL_SHARE:
        return DiskSpaceLevel.CRITICAL
    if share < _LOW_SHARE and days_until_full is not None and days_until_full < _LOW_WITHIN_DAYS:
        return DiskSpaceLevel.LOW
    return DiskSpaceLevel.OK


def download_disks(s: Session) -> list[DownloadDisk]:
    """Every disk under the download folder with its free space and how much of it VODLoft's downloads take.

    A download, and a Local Media Profile by the folder its output template always saves in, counts toward the deepest
    disk it is on. The download folder's own disk comes first.
    """
    root = Path(get_settings().download_settings.download_root).resolve()
    partitions = _partitions()
    mounts = _mount_points(root, partitions)
    profiles_by_mount: dict[Path, list[str]] = {}
    for name, output_template in s.execute(
        select(LocalMediaProfileBase.name, LocalMediaProfileBase.output_template).order_by(LocalMediaProfileBase.name)
    ):
        mount = _deepest(_profile_folder(root, output_template), mounts)
        if mount is not None:
            profiles_by_mount.setdefault(mount, []).append(name)
    disks: list[DownloadDisk] = []
    for mount in mounts:
        try:
            usage = shutil.disk_usage(mount)
        except OSError:
            continue
        vodloft = int(s.scalar(select(storage_size_bytes_sum()).where(_on_disk(mount, mounts))) or 0)
        partition = _partition_of(mount, partitions)
        disks.append(DownloadDisk(
            path=_display_path(root, mount),
            total_bytes=usage.total,
            free_bytes=usage.free,
            vodloft_bytes=vodloft,
            other_bytes=max(0, usage.total - usage.free - vodloft),
            network=bool(partition) and partition.fstype in _NETWORK_FILE_SYSTEMS,
            writable=_writable(mount, partition),
            profile_names=profiles_by_mount.get(mount, []),
        ))
    return disks


@dataclass(frozen=True)
class DiskForecast:
    """When a disk under the download folder will be full at the rate VODLoft's library on it keeps growing, when that
    can be told, and whether it runs low or is almost full."""

    path: str
    days_until_full: int | None
    level: DiskSpaceLevel


def _keeps_growing():
    """Episode downloads that stay and add up: those no Download Profile's retention deletes again.

    A profile that deletes older episodes with a rolling date line, an Only line of the last N days or the latest N
    episodes, swaps an old episode out for each new one, so its downloads, and the manual downloads its retention
    includes, stay about the same size. "Published since" and Skip or Keep lines never delete, so those keep growing.
    Where VODLoft may not delete files (Download only), no retention deletes, so everything keeps growing.
    """
    if not file_changes().deletes:
        return true()
    replaced = select(DownloadProfile.id).where(
        DownloadProfile.collection_id == Episode.collection_id,
        DownloadProfile.local_media_profile_id == EpisodeMediaDownload.local_media_profile_id,
        DownloadProfile.delete_older_episodes.is_(True),
        or_(EpisodeMediaDownload.download_profile_id.is_not(None), DownloadProfile.retention_includes_manual.is_(True)),
        select(DownloadProfileFilter.id).where(
            DownloadProfileFilter.download_profile_id == DownloadProfile.id,
            DownloadProfileFilter.action == EpisodeFilterAction.ONLY.value,
            DownloadProfileFilter.field.in_([field.value for field in DATE_FIELDS]),
            or_(DownloadProfileFilter.days.is_not(None), DownloadProfileFilter.count.is_not(None)),
        ).exists(),
    ).exists()
    return not_(replaced)


def _days_until_full(s: Session, mount: Path, mounts: list[Path], free: int, now: datetime) -> int | None:
    first_download = s.scalar(
        select(func.min(MediaDownloadBase.first_downloaded_at)).where(_on_disk(mount, mounts), is_physical_download())
    )
    if first_download is None or now - utc_datetime(first_download, assume_naive_utc=True) < _MINIMUM_HISTORY:
        return None
    published = func.coalesce(Episode.published_date, Episode.went_live_date)
    added = int(s.scalar(
        select(storage_size_bytes_sum())
        .select_from(EpisodeMediaDownload)
        .join(Episode, Episode.id == EpisodeMediaDownload.media_item_id)
        .where(_on_disk(mount, mounts), published >= now - _RATE_WINDOW, _keeps_growing())
    ) or 0)
    if added <= 0:
        return None
    return int(free / (added / (_RATE_WINDOW / timedelta(days=1))))


def disk_forecasts(s: Session) -> list[DiskForecast]:
    """Every disk under the download folder with its level and, when it can be told, when it will be full.

    The rate is what the episodes published in the last 30 days take on the disk: the steady growth of the collections.
    What a collection downloads of its back catalogue, files taken in by an import, media added by hand and downloads
    a profile's retention deletes again are one-offs or replace themselves, so they do not count. A disk VODLoft has
    not downloaded to for 14 days, or without such episodes, gets no estimate.
    """
    root = Path(get_settings().download_settings.download_root).resolve()
    mounts = _mount_points(root, _partitions())
    now = datetime.now(timezone.utc)
    forecasts: list[DiskForecast] = []
    for mount in mounts:
        try:
            usage = shutil.disk_usage(mount)
        except OSError:
            continue
        days = _days_until_full(s, mount, mounts, usage.free, now)
        forecasts.append(DiskForecast(
            path=_display_path(root, mount), days_until_full=days, level=_level(usage.total, usage.free, days),
        ))
    return forecasts
