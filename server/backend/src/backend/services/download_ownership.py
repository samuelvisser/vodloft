"""Give the files VODLoft wrote in the download folder to the user it runs as now.

VODLoft's container ran as root before it had a user of its own, and the user can change PUID. The files VODLoft wrote
as that earlier user then belong to someone VODLoft no longer is, and it cannot rename or delete them. The container's
entrypoint, which runs as root, calls ``give_downloads_to`` after such a change. A share may keep its own owners, so
``unchangeable_downloads``, which runs as the new user, then finds what that user still cannot change.

Later nothing looks at every file. Work that is refused a change to a download calls ``refused_change``, and Home
then says so about those files until ``changeable_again`` finds that VODLoft can change them all.

Where VODLoft may not change files at all (``changes_downloaded_files``), it never tries: ``left_to_delete`` names the
files it would have deleted, for the user to delete, and Home lists them until they are gone.

Only what VODLoft wrote itself changes owner: the files of its downloads, their sidecars and HLS bundles, and the
collection artwork it saved, each only while it still belongs to the earlier user. A download an import adopted keeps
its owner, and so does anything else in the download folder. A folder changes owner only when everything in it is
VODLoft's, so a folder the user made, which may hold VODLoft's folders and other things, stays the user's.
"""
from __future__ import annotations

import grp
import logging
import os
import pwd
import stat
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, aliased

from backend.db.core import get_session, write_when_changed
from backend.db.models import AttentionState, CollectionLocalAsset
from backend.db.models.media_download import MediaDownloadAsset, MediaDownloadBase, MediaDownloadHistory
from backend.services.attention import open_data, open_state, resolve_state
from backend.services.download_options import changes_downloaded_files
from backend.types.happenings import Happening
from backend.types.media_download_history_types import MediaDownloadHistoryAction
from downloader import hls_asset_root

logger = logging.getLogger(__name__)

# What VODLoft keeps beside its files while it works, such as a sidecar on its way to its name.
_OWN_WORK_PREFIX = ".vodloft-"

_SUBJECT = "downloads"
# How many of the files it cannot change Home remembers. One more is kept, to know that there are more.
_REMEMBERED = 200


@dataclass
class OwnershipChange:
    files: int = 0
    folders: int = 0
    kept_folders: list[str] = field(default_factory=list)
    """Folders that hold VODLoft's files and something else, and so keep their owner."""


def _adopted():
    """Whether a download's file was adopted, and not downloaded again by VODLoft since."""
    imported, completed = aliased(MediaDownloadHistory), aliased(MediaDownloadHistory)
    return exists().where(
        imported.media_download_id == MediaDownloadBase.id,
        imported.action == MediaDownloadHistoryAction.IMPORTED.value,
        ~exists().where(
            completed.media_download_id == imported.media_download_id,
            completed.action == MediaDownloadHistoryAction.COMPLETED.value,
            completed.id > imported.id,
        ),
    )


def _written_files(session: Session) -> set[Path]:
    """Every file VODLoft wrote that its database knows of; not the files it adopted."""
    downloads = select(MediaDownloadBase.id, MediaDownloadBase.file_path).where(
        MediaDownloadBase.file_path.is_not(None), ~_adopted(),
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


def _written_paths(session: Session, root: Path) -> set[Path]:
    """Every file in ``root`` VODLoft wrote, with what is in its HLS bundles."""
    paths: set[Path] = set()
    for path in _written_files(session):
        path = path.absolute()
        if root in path.parents:
            paths.add(path)
            paths.update(_bundle_files(path))
    return paths


def can_change(path: Path) -> bool:
    """Whether this process may rewrite, rename and delete ``path``; what is no longer there needs no change.

    It asks the system rather than reading the permissions: a share decides itself what a user may do, which can be
    more or less than the permissions it shows.
    """
    try:
        own = os.lstat(path)
        folder = os.stat(path.parent)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    # In a sticky folder, only the owner of a file or of the folder may rename or delete it.
    if folder.st_mode & stat.S_ISVTX and os.geteuid() not in (0, own.st_uid, folder.st_uid):
        return False
    return os.access(path, os.W_OK) and os.access(path.parent, os.W_OK | os.X_OK)


def _can_change_all(path: Path) -> bool:
    """``can_change`` for a file, or for a folder and everything in it."""
    return can_change(path) and all(
        can_change(Path(folder) / name) for folder, folders, files in os.walk(path) for name in [*folders, *files]
    )


def unchangeable_downloads(session: Session, download_root: Path) -> list[Path]:
    """What VODLoft wrote in ``download_root`` that the user this runs as cannot change, whoever owns it."""
    return [path for path in sorted(_written_paths(session, download_root.absolute())) if not can_change(path)]


@dataclass(frozen=True)
class RefusedFile:
    """A file VODLoft may not change, or an HLS bundle's folder with something in it that it may not, with what is
    needed to give it access."""

    path: Path
    owner: str | None
    """The user and group it belongs to, as "1000:1000"; None when it could not be read."""
    folder_too: bool
    """Whether VODLoft needs access to its folder as well, without which it cannot rename or delete the file."""
    at: datetime
    """When VODLoft last ran into it."""
    download_id: int | None = None
    """The download it belongs to, unless it was found in a check of what is in the download folder."""
    bundle: bool = False
    """Whether it is a folder that is wholly the download's, with everything in it."""

    @classmethod
    def look_at(cls, path: Path, download_id: int | None = None) -> RefusedFile:
        try:
            found = os.lstat(path)
            owner = f"{found.st_uid}:{found.st_gid}"
        except OSError:
            owner = None
        # A share can refuse what it says it allows. Then the folder can be what it refuses.
        folder_too = _can_change_all(path) or not os.access(path.parent, os.W_OK | os.X_OK)
        return cls(path, owner, folder_too, datetime.now(UTC), download_id, path.is_dir())

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> RefusedFile:
        return cls(
            Path(data["path"]), data["owner"], data["folderToo"], datetime.fromisoformat(data["at"]), data["downloadId"],
            data["bundle"],
        )

    def as_data(self) -> dict[str, Any]:
        return {
            "path": str(self.path), "owner": self.owner, "folderToo": self.folder_too, "at": self.at.isoformat(),
            "downloadId": self.download_id, "bundle": self.bundle,
        }


def file_access(files: Collection[RefusedFile], *, delete: bool = False, then: str | None = None) -> dict[str, Any]:
    """What the UI makes the commands from that give VODLoft access to exactly these files, or with ``delete``, that
    delete them: who wanted them gone needs no access for VODLoft first. ``then`` is what the user does next, when
    that is not to delete the downloads again in VODLoft."""
    owners = {file.owner for file in files}
    owner = owners.pop() if len(owners) == 1 else None
    container = _in_container()
    group = None if container or delete else _group_to_join(files)
    return {
        "user": f"{os.geteuid()}:{os.getegid()}",
        # VODLoft can run as the owner of the files instead, but not as root.
        "owner": None if owner is None or owner.startswith("0:") else owner,
        "container": container,
        # The downloads to delete once the commands deleted their files; None when the commands give access.
        "deletes": sorted({file.download_id for file in files if file.download_id is not None}) if delete else None,
        "paths": sorted(
            {str(file.path) for file in files if not file.bundle}
            | {str(file.path.parent) for file in files if file.folder_too and not delete}
        ),
        "bundles": sorted({str(file.path) for file in files if file.bundle}),
        **({} if group is None else {"group": group}),
        **({} if then is None else {"then": then}),
    }


def _group_to_join(files: Collection[RefusedFile]) -> dict[str, str] | None:
    """The group through which VODLoft can change all of these files while they keep their owner, with the name of the
    user VODLoft runs as. None when they have no such group in common, or this computer does not know it."""
    groups = {None if file.owner is None else int(file.owner.split(":")[1]) for file in files}
    try:
        for folder in {file.path.parent for file in files if file.folder_too}:
            found = folder.stat()
            # In a sticky folder, only an owner may rename or delete.
            groups.add(None if found.st_mode & stat.S_ISVTX else found.st_gid)
        # Nobody should join root's group.
        if len(groups) != 1 or (group := groups.pop()) in (None, 0):
            return None
        return {"name": grp.getgrgid(group).gr_name, "user": pwd.getpwuid(os.geteuid()).pw_name}
    except (OSError, KeyError):
        return None


def _in_container() -> bool:
    return any(Path(marker).exists() for marker in ("/.dockerenv", "/run/.containerenv"))


def report_unchangeable(
    session: Session, files: Collection[RefusedFile], *, adopted: bool = False,
) -> AttentionState | None:
    """Have Home say that VODLoft cannot change these files, or no longer say so when there are none.

    For files it downloaded that is a problem. Files it adopted may be read-only on purpose, so for those it is a tip."""
    kind = _kind(adopted)
    if not files:
        resolve_state(session, kind, _SUBJECT)
        return None
    remembered = list(files)[:_REMEMBERED + 1]
    count = f"more than {_REMEMBERED} files" if len(files) > _REMEMBERED else "1 file" if len(files) == 1 else f"{len(files)} files"
    named = remembered[0].path if len(files) == 1 else f"files such as {remembered[0].path}"
    return open_state(
        session, kind, _SUBJECT, title=f"VODLoft can't change {count} {'it adopted' if adopted else 'it downloaded'}",
        body=(
            f"VODLoft runs as user {os.geteuid()}, which may not rename, update or delete {named}."
            + (" They stay as they are, also when a Download Profile deletes older episodes. "
               "Dismiss this if you keep them read-only on purpose." if adopted else "")
        ),
        data={"files": [file.as_data() for file in remembered], "access": file_access(remembered)},
    )


def _kind(adopted: bool) -> Happening:
    return Happening.ADOPTED_NOT_OURS if adopted else Happening.DOWNLOADS_NOT_OURS


NO_PERMISSION = "VODLoft has no permission to"
"""How everything that says so to the user starts, which is how a finished action's toast knows to show the steps that
give VODLoft access."""

LEFT_TO_YOU = "VODLoft doesn't change downloaded files, so delete"
"""How everything starts that names files VODLoft left for the user to delete, because it may not change files
(``changes_downloaded_files``). A finished action's toast knows by it to show the steps that delete them."""


def _named(files: Sequence[RefusedFile]) -> str:
    return str(files[0].path) if len(files) == 1 else f"{len(files)} files, such as {files[0].path}"


def refused_files(action: str, count: int, adopted: int) -> str:
    """That VODLoft may not do ``action`` to this many files, for an action that went on with the others."""
    if action == "delete" and not changes_downloaded_files():
        return f"{LEFT_TO_YOU} {'1 file' if count == 1 else f'{count:,} files'} yourself"
    text = f"{NO_PERMISSION} {action} {'1 file' if count == 1 else f'{count:,} files'}"
    if not adopted:
        return text
    if adopted == count:
        return f"{text} it adopted"
    return f"{text}, {adopted:,} of which it adopted"


class FilesRefusedError(PermissionError):
    """VODLoft may not change files it was asked to. The message is for the user."""

    def __init__(
        self, action: str, files: Sequence[RefusedFile], *, adopted: int, left: bool = False, then: str | None = None,
    ) -> None:
        if left:
            # VODLoft did not try: it leaves the files alone, and the user deletes them.
            super().__init__(f"{LEFT_TO_YOU} {_named(files)} yourself.")
            self.adopted = 0
            self.access = file_access(files, delete=True, then=then)
            return
        one = len(files) == 1
        if adopted == len(files):
            why = (
                f"VODLoft adopted {'this file' if one else 'these files'} instead of downloading {'it' if one else 'them'}, "
                f"so {'it' if one else 'they'} may belong to another user or be read-only."
            )
        elif adopted:
            why = f"{adopted} of them were adopted. They may belong to another user or be read-only."
        else:
            why = f"{'It' if one else 'They'} may belong to another user."
        super().__init__(f"{NO_PERMISSION} {action} {_named(files)}. {why}")
        self.adopted = adopted
        self.access = file_access(files, delete=action == "delete")


def refused_change(
    downloads: Mapping[int, Iterable[Path]], error: Exception | None = None, *, action: str = "change",
) -> FilesRefusedError | None:
    """Whether VODLoft may not change some of these files, by download, after work on them failed with ``error``.

    Has Home say so, and returns the refusal for the caller to raise. None when it failed for another reason. Runs
    outside any transaction, and never raises, so what the work failed with is not lost."""
    try:
        refused: dict[Path, int] = {}
        for download_id, paths in downloads.items():
            files = [
                file for path in paths
                for file in (path, *([hls_asset_root(path)] if path.suffix.lower() == ".m3u8" else []))
            ]
            found = [path for path in files if not _can_change_all(path)]
            if not found and isinstance(error, PermissionError):
                # A share can refuse what it said it allows, and then does so for all files of the download.
                named = {Path(name) for name in (error.filename, error.filename2) if name is not None}
                found = [] if named.isdisjoint(files) else [path for path in files if path.exists()]
            refused.update(dict.fromkeys(found, download_id))
        if not refused:
            return None
        files = [RefusedFile.look_at(path, download_id) for path, download_id in refused.items()]
        adopted = write_when_changed(lambda session: _add_unchangeable(session, files))
        return FilesRefusedError(action, files, adopted=adopted)
    except Exception:
        logger.exception("Could not tell which files VODLoft may not change")
        return None


def left_to_delete(
    files: Iterable[tuple[int | None, Path]], *, then: str | None = None, tell_home: bool = True,
) -> FilesRefusedError | None:
    """Where VODLoft may not change downloaded files: of these files, each of the download it belongs to (None when
    it no longer is a download's), the ones that are still there, which VODLoft leaves for the user to delete.

    Returns the refusal that says so, with the steps that delete them, for the caller to raise; None when none of them
    are there any more. With ``tell_home`` Home lists them until they are gone, which must then run outside any
    transaction."""
    named: set[Path] = set()
    found: dict[Path, int | None] = {}
    for download_id, path in files:
        for part in (path, *([hls_asset_root(path)] if path.suffix.lower() == ".m3u8" else [])):
            named.add(part)
            if part.exists() and part not in found:
                found[part] = download_id
    refused = [RefusedFile.look_at(path, download_id) for path, download_id in found.items()]
    if tell_home:
        # The ones the user deleted already leave the list.
        write_when_changed(lambda session: _update_left(session, refused, named))
    if not refused:
        return None
    return FilesRefusedError("delete", refused, adopted=0, left=True, then=then)


def _update_left(session: Session, refused: Sequence[RefusedFile], named: set[Path]) -> None:
    known = _left(session)
    if refused or any(file.path in named for file in known):
        report_left(session, [*refused, *(file for file in known if file.path not in named)])


def _left(session: Session) -> list[RefusedFile]:
    """The files Home says VODLoft left for the user to delete."""
    data = open_data(session, Happening.FILES_TO_DELETE, _SUBJECT)
    return [] if data is None else [RefusedFile.from_data(file) for file in data["files"]]


def report_left(session: Session, files: Collection[RefusedFile]) -> AttentionState | None:
    """Have Home list the files VODLoft left for the user to delete, or no longer when there are none."""
    if not files:
        resolve_state(session, Happening.FILES_TO_DELETE, _SUBJECT)
        return None
    remembered = list(files)[:_REMEMBERED + 1]
    count = f"more than {_REMEMBERED} files" if len(files) > _REMEMBERED else "1 file" if len(files) == 1 else f"{len(files)} files"
    return open_state(
        session, Happening.FILES_TO_DELETE, _SUBJECT, title=f"{count[0].upper()}{count[1:]} for you to delete",
        body=(
            "VODLoft doesn't change downloaded files, so it left "
            f"{remembered[0].path if len(files) == 1 else f'files such as {remembered[0].path}'} for you to delete."
        ),
        data={"files": [file.as_data() for file in remembered], "access": file_access(remembered, delete=True)},
    )


def left_files_still_there() -> list[RefusedFile] | None:
    """Of the files Home says VODLoft left for the user to delete, the ones that are still there; None when Home lists
    none."""
    session = get_session()
    try:
        files = _left(session)
    finally:
        session.rollback()
        session.close()
    return [file for file in files if file.path.exists()] if files else None


def check_adopted(paths: Iterable[Path]) -> None:
    """Have Home say right away which of the files that were just adopted VODLoft cannot change, instead of when it
    first needs to. Runs outside any transaction, after the one that adopted them. Where VODLoft does not change
    downloaded files, it never needs to."""
    if not changes_downloaded_files():
        return
    named = sorted({str(path) for path in paths})
    downloads: dict[int, list[Path]] = {}
    session = get_session()
    try:
        for start in range(0, len(named), 500):
            found = dict(session.execute(select(MediaDownloadBase.id, MediaDownloadBase.file_path).where(
                MediaDownloadBase.file_path.in_(named[start:start + 500])
            )).tuples().all())
            downloads.update({download_id: [Path(file_path)] for download_id, file_path in found.items()})
            for download_id, path in session.execute(select(MediaDownloadAsset.media_download_id, MediaDownloadAsset.path).where(
                MediaDownloadAsset.media_download_id.in_(found)
            )):
                downloads[download_id].append(Path(path))
    finally:
        session.rollback()
        session.close()
    refused_change(downloads)


def _add_unchangeable(session: Session, refused: Sequence[RefusedFile]) -> int:
    """Add these files to what Home says VODLoft cannot change. Returns how many of them it adopted."""
    adopted_ids = set(session.scalars(
        select(MediaDownloadBase.id).where(MediaDownloadBase.id.in_({file.download_id for file in refused}), _adopted())
    ))
    counted = 0
    for adopted in (False, True):
        files = [file for file in refused if (file.download_id in adopted_ids) == adopted]
        if files:
            paths = {file.path for file in files}
            known = _reported(session, adopted)
            state = report_unchangeable(
                session, [*files, *(file for file in known if file.path not in paths)], adopted=adopted,
            )
            if not paths <= {file.path for file in known}:
                # Who put it off did not know of these files yet.
                state.put_off_until = None
        if adopted:
            counted = len(files)
    return counted


def _reported(session: Session, adopted: bool) -> list[RefusedFile]:
    """The files Home says VODLoft cannot change."""
    data = open_data(session, _kind(adopted), _SUBJECT)
    return [] if data is None else [RefusedFile.from_data(file) for file in data["files"]]


def access_refused_since(session: Session, since: datetime, *, delete: bool) -> dict[str, Any] | None:
    """The ``file_access`` of the files VODLoft was refused since then, or with ``delete`` also left for the user to
    delete; None when there are none."""
    files = [
        file for found in (_reported(session, False), _reported(session, True), *([_left(session)] if delete else []))
        for file in found if file.at >= since
    ]
    return file_access(files, delete=delete) if files else None


def files_left_alone_changed(session: Session) -> None:
    """After VODLoft was set to leave downloaded files alone, or to change them again: while it leaves them alone, Home
    no longer says which files it cannot change, as it needs to change none."""
    if not changes_downloaded_files():
        for adopted in (False, True):
            resolve_state(session, _kind(adopted), _SUBJECT)


def changeable_again() -> list[bool]:
    """Of the files Home says VODLoft cannot change, those it downloaded (False) and those it adopted (True), the ones
    it can now all change. Looks at those files only. Where VODLoft does not change downloaded files, it needs to
    change none of them."""
    session = get_session()
    try:
        reported = {adopted: _reported(session, adopted) for adopted in (False, True)}
    finally:
        session.rollback()
        session.close()
    if not changes_downloaded_files():
        return [adopted for adopted, files in reported.items() if files]
    return [
        adopted for adopted, files in reported.items() if files and all(_can_change_all(file.path) for file in files)
    ]


def give_downloads_to(
    session: Session, download_root: Path, *, user: int, group: int, previous_user: int,
) -> OwnershipChange:
    """Give what VODLoft wrote in ``download_root`` as ``previous_user`` to ``user`` and ``group``."""
    root = download_root.absolute()
    change = OwnershipChange()
    owned = _written_paths(session, root)

    def give(path: Path) -> bool:
        try:
            if os.lstat(path).st_uid != previous_user:
                return False
            os.chown(path, user, group, follow_symlinks=False)
            return True
        except OSError:
            # Gone, or on a share that keeps its own owners, which is fine while the user can change it anyway.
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
