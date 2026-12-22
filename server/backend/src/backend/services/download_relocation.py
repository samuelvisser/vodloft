"""Domain path mapping; all physical relocation is handled by the downloader."""
from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.core import get_session, run_write_transaction
from backend.db.models.media_download import MediaDownloadBase
from backend.services.download_options import deletes_files, modifies_files
from backend.services.download_ownership import refused_change
from backend.services.media_download_history import record_media_download_history
from backend.types.media_download_history_types import MediaDownloadHistoryAction
from backend.utils.file_locks import file_lock, file_lock_if_free, lock_file_path
from config import get_settings
from config.settings.base import get_config_path
from downloader import hls_asset_marker, hls_asset_root
from downloader.storage.empty_folders import remove_emptied_folders
from downloader.storage.identity import inspect_artifact
from downloader.storage.relocation import PathMove, RelocationTransaction, recover_relocations, taken_by_another
from downloader.storage.space import InsufficientSpaceError, move_shortage

logger = logging.getLogger(__name__)


def _relocation_lock() -> Path:
    return lock_file_path("relocation", "downloads")


def _journals() -> Path:
    """Where each running relocation writes down its plan, beside the relocation lock, out of the library."""
    return _relocation_lock().parent / "journals"


def _relocation_committed(context: object) -> bool:
    """Whether the database already records the downloads of an interrupted relocation at their new paths.

    The paths are recorded in one transaction, so one download at its destination means all of them are.
    """
    destinations = {int(download_id): destination for download_id, destination in context}
    with get_session() as session:
        rows = session.execute(
            select(MediaDownloadBase.id, MediaDownloadBase.file_path).where(MediaDownloadBase.id.in_(destinations))
        )
        return any(file_path == destinations[download_id] for download_id, file_path in rows)


def recover_interrupted_relocations() -> int:
    """Finish or undo the renames and moves a crash interrupted. Run it at startup, while no relocation runs."""
    journals = _journals()
    if not journals.is_dir():
        return 0
    return recover_relocations(journals, _relocation_committed)


@contextmanager
def relocations_held_off() -> Iterator[bool]:
    """Keep relocations from moving files while this runs; yields False when one is moving files right now.

    A relocation holds this lock, shared with other relocations, from moving the first file until the new places
    are recorded. A file found gone at its recorded place while one runs may simply be on its way to a new one.
    """
    with file_lock_if_free(_relocation_lock()) as free:
        yield free


@dataclass(frozen=True)
class DownloadRelocation:
    download_id: int
    source: Path
    destination: Path
    paths: tuple[PathMove, ...]
    assets: tuple[tuple[str, Path], ...]
    recovered: bool = False


def plan_download_relocation(download: MediaDownloadBase, source: Path, destination: Path) -> DownloadRelocation:
    recovered = not source.exists()
    if recovered:
        identity = inspect_artifact(destination)
        if not (identity.fingerprint == download.artifact_fingerprint and identity.size_bytes == download.artifact_size_bytes):
            raise FileExistsError('Cannot prove ownership of the recovered destination')
    paths = [] if recovered else [PathMove(source, destination)]
    assets = []
    for asset in download.assets:
        target = destination.with_name(destination.stem + asset.suffix)
        path = Path(asset.path)
        if path.exists():
            paths.append(PathMove(path, target))
            assets.append((asset.asset_key, target))
        elif recovered and target.exists():
            identity = inspect_artifact(target)
            if identity.fingerprint != asset.fingerprint or identity.size_bytes != asset.size_bytes:
                raise FileExistsError(f'Cannot prove ownership of recovered sidecar: {target}')
            assets.append((asset.asset_key, target))
    if source.suffix.lower() == '.m3u8' and hls_asset_marker(source).is_file():
        paths.append(PathMove(hls_asset_root(source), hls_asset_root(destination)))
    return DownloadRelocation(download.id, source, destination, tuple(paths), tuple(assets), recovered)


def recovered_relocation(download: MediaDownloadBase, destination: Path) -> DownloadRelocation | None:
    """The move of a download whose file is gone from where it was recorded but is already at its destination, as
    after a rename that stopped halfway, so its record follows the file. None when the file is not there, or is not
    provably the download's own."""
    if not download.file_path:
        return None
    source = Path(download.file_path)
    if source.exists() or str(source) == str(destination) or not destination.is_file():
        return None
    try:
        return plan_download_relocation(download, source, destination)
    except (OSError, ValueError):
        return None


def missing_files_note(missing: int) -> str:
    """What a rename says about the downloads it left alone because their files are gone."""
    return f"; left {missing} download(s) whose file is missing" if missing else ""


def number_shared_destinations(planned: Sequence[tuple[Path, Path]]) -> list[Path]:
    """The destination of each ``(source, destination)`` pair, numbered where several files share one.

    The downloader stores a file whose name is taken as ``name-1.ext``, ``name-2.ext`` and so on, for
    example two extras of one movie with the same type when the template tells them apart only by
    ``media_type``. A rename numbers them the same way: a file that already has one of the shared
    name's numbered forms keeps it, and the others take the lowest free number in the given order.
    A number is free when no other planned file claims it and no file outside this rename is there.
    """
    counts = Counter(destination for _source, destination in planned)
    sources = {source for source, _destination in planned}
    result = [destination for _source, destination in planned]
    taken = {destination for destination, count in counts.items() if count == 1}
    for shared in (destination for destination, count in counts.items() if count > 1):
        indexes = [index for index, (_source, destination) in enumerate(planned) if destination == shared]
        pending = []
        for index in indexes:
            source = planned[index][0]
            if _is_numbered_form(source, shared) and source not in taken:
                taken.add(source)
                result[index] = source
            else:
                pending.append(index)
        number = 0
        for index in pending:
            while True:
                candidate = shared if number == 0 else shared.with_name(f"{shared.stem}-{number}{shared.suffix}")
                number += 1
                if candidate not in taken and (candidate in sources or not candidate.exists()):
                    break
            taken.add(candidate)
            result[index] = candidate
    return result


def _is_numbered_form(path: Path, destination: Path) -> bool:
    return (
        path.parent == destination.parent and path.suffix == destination.suffix
        and re.fullmatch(re.escape(destination.stem) + r"(-[1-9][0-9]*)?", path.stem) is not None
    )


def filter_relocation_conflicts(moves: list[DownloadRelocation]) -> tuple[list[DownloadRelocation], list[DownloadRelocation]]:
    """Skip whole downloads transitively while retaining safe internal cycles."""
    remaining, skipped = list(moves), []
    while remaining:
        sources = {path.source for move in remaining for path in move.paths}
        blocked = [move for move in remaining if any(taken_by_another(path.destination, sources) for path in move.paths)]
        if not blocked:
            break
        remaining = [move for move in remaining if move not in blocked]
        skipped.extend(blocked)
        for move in blocked:
            logger.warning('Skipping rename for media download %s: %s -> %s; destination already exists', move.download_id, move.source, move.destination)
    return remaining, skipped


def _gigabytes(value: int) -> str:
    return f"{value / 1024 ** 3:.1f} GB"


def move_room_problem(moves: Iterable[tuple[str | Path, str | Path]]) -> str | None:
    """Why files moving to another disk do not fit there, or None when they do. A file that stays on its disk is only
    renamed and takes no room; one that goes to another disk needs room there for all of it, and the space VODLoft keeps
    free, before the old file goes."""
    keep_free = get_settings().health.min_free_disk_mb * 1024 * 1024
    shortage = move_shortage(moves, keep_free_bytes=keep_free)
    if shortage is None:
        return None
    return (
        f"There is not enough room on the disk of {shortage.path}: it has {_gigabytes(shortage.free_bytes)} free, and "
        f"moving these files there needs {_gigabytes(shortage.needed_bytes)}, with the {_gigabytes(keep_free)} VODLoft "
        f"keeps free. Make room on that disk first."
    )


def relocate_downloads(
    moves: list[DownloadRelocation], *, progress=None, skip_existing: bool = False,
    reason: str = 'output_template_rename',
) -> tuple[int, int]:
    """Move the files, then record where they went. No transaction stays open while files are copied.

    Where VODLoft does not modify downloaded files, a file only takes its new name when it stays in its folder (Allow
    retention), and never in Download only. The others stay where they are and are counted as skipped: their new
    place only applies to new downloads."""
    left = 0
    if not modifies_files():
        kept = [
            move for move in moves
            if deletes_files() and all(path.source.parent == path.destination.parent for path in move.paths)
        ]
        left, moves = len(moves) - len(kept), kept
        if not moves:
            return 0, left
    destinations = [path.destination for move in moves for path in move.paths]
    if len(destinations) != len(set(destinations)):
        raise FileExistsError('Multiple managed artifacts resolve to the same destination')
    skipped = []
    if skip_existing:
        moves, skipped = filter_relocation_conflicts(moves)
    paths = tuple(path for move in moves for path in move.paths)
    if (problem := move_room_problem((path.source, path.destination) for path in paths)) is not None:
        # Refused before a file moves: a copy that runs out of room halfway leaves both disks in a mess.
        raise InsufficientSpaceError(problem)
    transaction = RelocationTransaction(
        paths, progress if callable(progress) else lambda: False,
        journal=_journals() / f"{uuid4().hex}.json",
        context=[[move.download_id, str(move.destination)] for move in moves],
    )
    with file_lock(_relocation_lock(), shared=True):
        try:
            transaction.execute(lambda value: progress.set(value, 'Renaming media and auxiliary files') if progress else None)
            identities = [inspect_artifact(move.destination) for move in moves]
            run_write_transaction(lambda session: _record_relocations(session, moves, identities, reason))
        except BaseException as exc:
            transaction.rollback()
            if isinstance(exc, OSError):
                refusal = refused_change(
                    {move.download_id: [path.source for path in move.paths] for move in moves}, action="move",
                )
                if refusal is not None:
                    raise refusal from exc
            raise
        transaction.finish()
    # Only once the files are at their new place and recorded there, and only where files left in this run.
    remove_folders_left_empty(
        (path.source.parent for path in transaction.moves),
        keep=(path.destination for path in transaction.moves),
    )
    return len(moves), len(skipped) + left


# Folders VODLoft uses for itself. They stay, also when they are empty.
_OWN_FOLDER_SETTINGS = (
    "temporary_download_root", "stream_cache_root", "quick_download_root", "thumbnail_root", "lock_root",
)


def remove_folders_left_empty(folders: Iterable[Path], *, keep: Iterable[Path] = ()) -> list[Path]:
    """Remove the folders that managed files just left, and their parents, where nothing at all is left in them.

    Pass only folders that VODLoft moved or deleted its own files out of in this run. The download folder
    itself, VODLoft's own folders and the ``keep`` paths always stay; see ``downloader.storage.empty_folders``
    for what makes it impossible to remove a folder that still holds a file.
    """
    if not deletes_files():
        # In Download only a folder is part of what VODLoft leaves as it is.
        return []
    download_settings = get_settings().download_settings
    own = [Path(getattr(download_settings, setting)) for setting in _OWN_FOLDER_SETTINGS]
    try:
        return remove_emptied_folders(
            folders, root=Path(download_settings.download_root).resolve(),
            keep=[*keep, *own, get_config_path()],
        )
    except Exception:
        # The files are already where they belong; a folder that stays behind must never fail the work.
        logger.exception("Could not remove the folders left empty")
        return []


def _record_relocations(session: Session, moves: list[DownloadRelocation], identities, reason: str) -> None:
    for move, identity in zip(moves, identities):
        download = session.get(MediaDownloadBase, move.download_id)
        if download is None:
            raise RuntimeError('Download was deleted while renaming')
        download.file_path = str(move.destination)
        download.artifact_status, download.artifact_error = 'available', None
        download.artifact_stat_dev, download.artifact_stat_ino = identity.stat_dev, identity.stat_ino
        download.artifact_size_bytes, download.artifact_fingerprint = identity.size_bytes, identity.fingerprint
        targets = dict(move.assets)
        for asset in list(download.assets):
            if asset.asset_key in targets:
                asset.path = str(targets[asset.asset_key])
            else:
                download.assets.remove(asset)
        record_media_download_history(session, download.id, MediaDownloadHistoryAction.ARTIFACT_RENAMED, metadata={
            'old_path': str(move.source), 'new_path': str(move.destination),
            'reason': reason, 'recovered': move.recovered,
        })
