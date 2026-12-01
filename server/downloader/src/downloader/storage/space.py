"""Free space on the disks a download writes to, and holding a download until there is room.

A download that runs out of space fails halfway and leaves nothing behind but a failed attempt, so a download only
starts once every disk it writes to has room for the file and the space VODLoft keeps free there.
"""
from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from ..errors import DownloadCanceled, DownloadError
from .filesystem import _existing_ancestor

logger = logging.getLogger(__name__)

_CHECK_EVERY_SECONDS = 30.0


class InsufficientSpaceError(DownloadError):
    """A disk does not have room for the files and the space to keep free there."""


@dataclass(frozen=True)
class SpaceShortage:
    path: Path
    """The folder on the disk that has too little room."""
    free_bytes: int
    needed_bytes: int


def space_shortage(paths: Iterable[str | Path], *, needed_bytes: int) -> SpaceShortage | None:
    """The first disk under ``paths`` with less than ``needed_bytes`` free, or None when each has room.

    A folder that does not exist yet is measured where it will be made. A disk that cannot be read counts as
    having room: the download then fails on its own if it really cannot write there.
    """
    if needed_bytes <= 0:
        return None
    seen: set[int] = set()
    for path in paths:
        existing = _existing_ancestor(Path(path).absolute())
        try:
            device = existing.stat().st_dev
            if device in seen:
                continue
            seen.add(device)
            free = shutil.disk_usage(existing).free
        except OSError:
            logger.warning("Could not check the free space in '%s'", path, exc_info=True)
            continue
        if free < needed_bytes:
            return SpaceShortage(existing, free, needed_bytes)
    return None


def wait_for_free_space(
    paths: Iterable[str | Path],
    *,
    needed_bytes: int,
    should_cancel: Callable[[], bool] | None = None,
    waiting: Callable[[SpaceShortage | None], None] | None = None,
) -> None:
    """Hold a download until each disk under ``paths`` has ``needed_bytes`` free.

    ``waiting`` hears the shortage once when the hold starts, and None once it ends.
    """
    paths = tuple(paths)
    announced = False
    while True:
        shortage = space_shortage(paths, needed_bytes=needed_bytes)
        if shortage is None:
            if announced and waiting:
                waiting(None)
            return
        if not announced:
            logger.info(
                "Waiting for room in '%s': %s bytes free, %s needed", shortage.path, shortage.free_bytes,
                shortage.needed_bytes,
            )
            if waiting:
                waiting(shortage)
            announced = True
        deadline = time.monotonic() + _CHECK_EVERY_SECONDS
        while time.monotonic() < deadline:
            if should_cancel and should_cancel():
                raise DownloadCanceled("Canceled while waiting for free disk space")
            time.sleep(min(1.0, max(0.05, deadline - time.monotonic())))


def _bytes_of(path: Path) -> int:
    if path.is_dir():
        return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
    return path.stat().st_size


def move_shortage(
    moves: Iterable[tuple[str | Path, str | Path]], *, keep_free_bytes: int,
) -> SpaceShortage | None:
    """The first disk that files moving onto it from another disk do not fit on, with ``keep_free_bytes`` left over.

    A file that stays on its disk is renamed and takes no room. One that goes to another disk is copied there in full
    before the old one goes, so every file moving onto a disk needs room there at the same time.
    """
    incoming: dict[int, tuple[Path, int]] = {}
    for source, destination in moves:
        source, destination = Path(source).absolute(), Path(destination).absolute()
        target = _existing_ancestor(destination.parent)
        try:
            device = target.stat().st_dev
            if source.stat().st_dev == device:
                continue
            size = _bytes_of(source)
        except OSError:
            continue
        held = incoming.get(device, (target, 0))
        incoming[device] = (held[0], held[1] + size)
    for target, size in incoming.values():
        shortage = space_shortage((target,), needed_bytes=size + keep_free_bytes)
        if shortage is not None:
            return shortage
    return None
