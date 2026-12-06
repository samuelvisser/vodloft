"""Remove the data an operating system or a NAS left in a folder that VODLoft's files have left.

A NAS or a desktop that browses the download folder writes data of its own beside the files it shows:
thumbnails, media information, view settings, extended attributes. When the files move away that data
stays behind, and the folder never becomes empty. This is the only place where the cleanup of emptied
folders deletes files, so it accepts exactly what those systems write and nothing else:

- ``.DS_Store``: macOS Finder's view settings, recognised by its ``Bud1`` header.
- ``._<name>`` files and the ``.AppleDouble`` folder: the extended attributes macOS writes on a share
  that cannot store them, recognised by the AppleDouble header in every file.
- ``Thumbs.db``, ``ehthumbs.db`` and ``ehthumbs_vista.db``: Windows' thumbnail caches, recognised by the
  header of the database format they are stored in.
- ``@eaDir``: a Synology NAS's index data. It holds only files DSM names (``SYNO…``, ``…@SynoEAStream``,
  ``…@SynoResource``) and one level of folders, one per media file, that again hold only ``SYNO…`` files.

Nothing is deleted unless the folder would be empty afterwards: every entry in it must be one of the
above, and every file must have the name and the header its system writes. Everything is checked before
anything is deleted, and checked again as it is deleted. One entry that does not fit, such as a file
with another name or header, a link, a mount or a folder one level too deep, and nothing is removed.
Entries are reached through the opened folders rather than by path, so a folder swapped for a link in
the meantime is not followed.
"""
from __future__ import annotations

import logging
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_DS_STORE = b"\x00\x00\x00\x01Bud1"
_APPLE_DOUBLE = b"\x00\x05\x16\x07"
_WINDOWS_DATABASE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ANY_HEADER = b""

_OPEN_FOLDER = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_OPEN_FILE = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
_SUPPORTED = (
    hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_NONBLOCK")
    and {os.open, os.stat, os.unlink, os.rmdir} <= os.supports_dir_fd
    and os.listdir in os.supports_fd
)


@dataclass(frozen=True)
class _Accepts:
    """What one folder may hold: for a file name the header it must start with, for a folder name its rules."""

    file: Callable[[str], bytes | None]
    folder: Callable[[str], _Accepts | None] = lambda _name: None


_SYNOLOGY_MEDIA = _Accepts(file=lambda name: _ANY_HEADER if name.startswith("SYNO") else None)
_SYNOLOGY_INDEX = _Accepts(
    file=lambda name: (
        _ANY_HEADER if name.startswith("SYNO") or name.endswith(("@SynoEAStream", "@SynoResource")) else None
    ),
    folder=lambda _name: _SYNOLOGY_MEDIA,
)
_APPLE_DOUBLE_FOLDER = _Accepts(file=lambda _name: _APPLE_DOUBLE)

_TOP_FILES = {
    ".DS_Store": _DS_STORE,
    "Thumbs.db": _WINDOWS_DATABASE,
    "ehthumbs.db": _WINDOWS_DATABASE,
    "ehthumbs_vista.db": _WINDOWS_DATABASE,
}
_TOP_FOLDERS = {"@eaDir": _SYNOLOGY_INDEX, ".AppleDouble": _APPLE_DOUBLE_FOLDER}
_EMPTIED_FOLDER = _Accepts(
    file=lambda name: _TOP_FILES.get(name, _APPLE_DOUBLE if name.startswith("._") and len(name) > 2 else None),
    folder=_TOP_FOLDERS.get,
)


def cleanup_os_meta_files(folder: Path) -> bool:
    """Delete everything in ``folder`` when all of it is OS metadata, so the folder is left empty.

    Returns whether anything was deleted. The folder itself stays: removing it is the caller's job.
    """
    if not _SUPPORTED:
        return False
    try:
        opened = os.open(folder, _OPEN_FOLDER)
    except OSError:
        return False
    try:
        names = sorted(os.listdir(opened))
        device = os.fstat(opened).st_dev
        if not names or not _holds_only(opened, device, _EMPTIED_FOLDER, delete=False):
            return False
        if sorted(os.listdir(opened)) != names:
            return False
        _holds_only(opened, device, _EMPTIED_FOLDER, delete=True)
    except OSError:
        logger.warning("Could not remove the OS metadata in %s", folder, exc_info=True)
        return False
    finally:
        os.close(opened)
    logger.info("Removed the OS metadata left in %s: %s", folder, ", ".join(names))
    return True


def _holds_only(folder: int, device: int, accepts: _Accepts, *, delete: bool) -> bool:
    """Whether the opened folder holds only what ``accepts`` allows; with ``delete``, delete it all or raise."""
    for name in os.listdir(folder):
        if not _entry(folder, name, device, accepts, delete=delete):
            if delete:
                raise OSError(f"{name} is not OS metadata")
            return False
    return True


def _entry(folder: int, name: str, device: int, accepts: _Accepts, *, delete: bool) -> bool:
    status = os.stat(name, dir_fd=folder, follow_symlinks=False)
    if status.st_dev != device:
        return False
    if stat.S_ISREG(status.st_mode):
        header = accepts.file(name)
        if header is None or not _starts_with(folder, name, status, header):
            return False
        if delete:
            os.unlink(name, dir_fd=folder)
        return True
    if stat.S_ISDIR(status.st_mode):
        inner = accepts.folder(name)
        if inner is None:
            return False
        try:
            child = os.open(name, _OPEN_FOLDER, dir_fd=folder)
        except OSError:
            if delete:
                raise
            return False
        try:
            if not _same(os.fstat(child), status) or not _holds_only(child, device, inner, delete=delete):
                return False
        finally:
            os.close(child)
        if delete:
            os.rmdir(name, dir_fd=folder)
        return True
    return False


def _starts_with(folder: int, name: str, status: os.stat_result, header: bytes) -> bool:
    """Whether the file is still the one ``status`` describes, and starts with ``header``."""
    if not header:
        return True
    try:
        opened = os.open(name, _OPEN_FILE, dir_fd=folder)
    except OSError:
        return False
    try:
        current = os.fstat(opened)
        return stat.S_ISREG(current.st_mode) and _same(current, status) and os.read(opened, len(header)) == header
    finally:
        os.close(opened)


def _same(current: os.stat_result, status: os.stat_result) -> bool:
    return (current.st_dev, current.st_ino) == (status.st_dev, status.st_ino)
