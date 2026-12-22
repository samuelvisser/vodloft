"""Give the files VODLoft wrote in the download folder to the user it runs as now.

VODLoft's container ran as root before it had a user of its own, and the user can change PUID. The files VODLoft wrote
as that earlier user then belong to someone VODLoft no longer is, and it cannot rename or delete them. The container's
entrypoint, which runs as root, calls ``give_downloads_to`` once after such a change.

Only what VODLoft wrote itself changes owner: the files of its downloads, their sidecars and HLS bundles, and the
collection artwork it saved, each only while it still belongs to the earlier user. A download an import adopted keeps
its owner, and so does anything else in the download folder. A folder changes owner only when everything in it is
VODLoft's, so a folder the user made, which may hold VODLoft's folders and other things, stays the user's.
"""
from __future__ import annotations

import logging
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from backend.db.models import CollectionLocalAsset
from backend.db.models.media_download import MediaDownloadAsset, MediaDownloadBase, MediaDownloadHistory
from backend.types.media_download_history_types import MediaDownloadHistoryAction
from downloader import hls_asset_root

logger = logging.getLogger(__name__)

# What VODLoft keeps beside its files while it works, such as a sidecar on its way to its name.
_OWN_WORK_PREFIX = ".vodloft-"


@dataclass
class OwnershipChange:
    files: int = 0
    folders: int = 0
    failed: list[str] = field(default_factory=list)
    """What could not be changed, such as on a share that does not allow it, and the user cannot change either."""
    kept_folders: list[str] = field(default_factory=list)
    """Folders that hold VODLoft's files and something else, and so keep their owner."""


def _written_files(session: Session) -> set[Path]:
    """Every file VODLoft wrote that its database knows of; not the files an import adopted."""
    adopted = exists().where(
        MediaDownloadHistory.media_download_id == MediaDownloadBase.id,
        MediaDownloadHistory.action == MediaDownloadHistoryAction.IMPORTED.value,
    )
    downloads = select(MediaDownloadBase.id, MediaDownloadBase.file_path).where(
        MediaDownloadBase.file_path.is_not(None), ~adopted,
    )
    paths: set[Path] = set()
    ids = []
    for download_id, file_path in session.execute(downloads):
        ids.append(download_id)
        paths.add(Path(file_path))
    for start in range(0, len(ids), 500):
        paths.update(Path(path) for path in session.scalars(
            select(MediaDownloadAsset.path).where(MediaDownloadAsset.media_download_id.in_(ids[start:start + 500]))
        ))
    paths.update(Path(path) for path in session.scalars(select(CollectionLocalAsset.file_path)))
    return paths


def _bundle_files(path: Path) -> list[Path]:
    """The folder of an HLS bundle and everything in it, which VODLoft wrote with its playlist."""
    root = hls_asset_root(path)
    if path.suffix.lower() != ".m3u8" or not root.is_dir():
        return []
    found = [root]
    for folder, folders, files in os.walk(root):
        found.extend(Path(folder) / name for name in [*folders, *files])
    return found


def _may_write(stat: os.stat_result, user: int, group: int) -> bool:
    if stat.st_uid == user:
        return bool(stat.st_mode & 0o200)
    if stat.st_gid == group:
        return bool(stat.st_mode & 0o020)
    return bool(stat.st_mode & 0o002)


def _can_change(path: Path, user: int, group: int) -> bool:
    """Whether ``user`` can rewrite, rename and delete the file ``path``, or save and delete in the folder ``path``,
    although it belongs to someone else, as on a share that is open to everyone. A share that keeps its own owners
    is not a problem then."""
    try:
        own, folder = os.lstat(path), os.stat(path.parent)
    except OSError:
        return False
    if stat.S_ISDIR(own.st_mode):
        return _may_write(own, user, group)
    sticky = bool(folder.st_mode & stat.S_ISVTX) and user not in (own.st_uid, folder.st_uid)
    return _may_write(own, user, group) and _may_write(folder, user, group) and not sticky


def give_downloads_to(
    session: Session, download_root: Path, *, user: int, group: int, previous_user: int,
) -> OwnershipChange:
    """Give what VODLoft wrote in ``download_root`` as ``previous_user`` to ``user`` and ``group``."""
    root = download_root.absolute()
    change = OwnershipChange()
    owned: set[Path] = set()
    for path in _written_files(session):
        path = path.absolute()
        if root not in path.parents:
            continue
        owned.add(path)
        owned.update(_bundle_files(path))

    def give(path: Path) -> bool:
        try:
            if os.lstat(path).st_uid != previous_user:
                return False
            os.chown(path, user, group, follow_symlinks=False)
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            if not _can_change(path, user, group):
                change.failed.append(f"{path}: {exc}")
            return False

    for path in sorted(owned):
        if give(path):
            change.files += 1

    # The folders the files are in, deepest first, so a folder's own folders are settled before it.
    folders = {parent for path in owned for parent in path.parents if root in parent.parents}
    ours: set[Path] = set()
    for folder in sorted(folders, key=lambda path: len(path.parts), reverse=True):
        try:
            entries = [Path(entry.path) for entry in os.scandir(folder)]
        except OSError:
            continue
        if all(entry in owned or entry in ours or entry.name.startswith(_OWN_WORK_PREFIX) for entry in entries):
            ours.add(folder)
            if give(folder):
                change.folders += 1
        else:
            try:
                if os.lstat(folder).st_uid == previous_user:
                    change.kept_folders.append(str(folder))
            except OSError:
                pass
    return change
