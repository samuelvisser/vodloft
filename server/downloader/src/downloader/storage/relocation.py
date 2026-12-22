"""Transactional, collision-safe relocation of arbitrary media/auxiliary paths.

A relocation first moves every source to a hidden staging name beside it, then
publishes each staged file at its destination, so paths that swap places never
overwrite each other. With a journal, the plan is written down before the first
file moves; after a crash, ``recover_relocations`` finishes the work when the
application had already recorded the new paths, and moves every file back
otherwise.
"""
from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import shutil
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from uuid import uuid4

from ..errors import DownloadCanceled
from .copying import copy_file
from .replacement import _sync_directory
from .temporary import _publish_complete_file

logger = logging.getLogger(__name__)

_FORMAT = "vodloft-relocation-v1"
_STAGING = "staging"
_PUBLISHING = "publishing"


@dataclass(frozen=True)
class PathMove:
    source: Path
    destination: Path


@dataclass
class _Staged:
    move: PathMove
    staging: Path
    published: bool = False


# Hidden names of a fixed, short length: a file's own name can be close to the 255 bytes a name may have, so a
# name made from it plus a suffix would be refused. The journal records which staging file belongs to which file.
def _private_path(path: Path) -> Path:
    return path.with_name(f'.vodloft-rename-{uuid4().hex}.tmp')


def _portable_path(destination: Path) -> Path:
    """Where a copy to another disk is written before it is published at ``destination``.

    Named after the destination, so recovery after a crash finds an unfinished copy from the journal alone.
    """
    digest = hashlib.sha256(str(destination).encode('utf-8', 'surrogateescape')).hexdigest()[:32]
    return destination.with_name(f'.vodloft-rename-{digest}.copy.tmp')


def _write_journal(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _folded(path: Path) -> str:
    return unicodedata.normalize("NFC", str(path)).casefold()


def taken_by_another(destination: Path, sources: Collection[Path]) -> bool:
    """Whether a file that is not one of these sources is at ``destination``. On a disk that ignores letter case, such
    as a Windows or SMB share or a Mac, a destination that differs from a source only in letter case (or in how an
    accented letter is written) is that source itself, which moves out of the way first."""
    if destination in sources or not destination.exists():
        return False
    folded = _folded(destination)
    for source in sources:
        if _folded(source) == folded:
            try:
                if os.path.samefile(source, destination):
                    return False
            except OSError:
                pass
    return True


def _move(source: Path, destination: Path, should_cancel: Callable[[], bool]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if should_cancel():
        raise DownloadCanceled('File relocation canceled')
    try:
        _publish_complete_file(source, destination)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    portable = _portable_path(destination)
    try:
        if source.is_dir():
            def copy_one(src, dst):
                copy_file(Path(src), Path(dst), progress=lambda _: None, should_cancel=should_cancel)
                return str(dst)
            shutil.copytree(source, portable, copy_function=copy_one)
        else:
            copy_file(source, portable, progress=lambda _: None, should_cancel=should_cancel)
        _publish_complete_file(portable, destination)
        if source.is_dir():
            shutil.rmtree(source)
        else:
            source.unlink()
    finally:
        if portable.is_dir():
            shutil.rmtree(portable)
        else:
            portable.unlink(missing_ok=True)


class RelocationTransaction:
    """Evacuate all sources before publishing, so cycles do not overwrite files.

    The application must roll back this object if its final database commit
    fails. Rollback itself never overwrites a newly-created external path.
    """
    def __init__(
        self,
        moves: tuple[PathMove, ...],
        should_cancel: Callable[[], bool] = lambda: False,
        *,
        journal: Path | None = None,
        context: object = None,
    ):
        # By their text: Windows paths compare without letter case, and a rename may only change that.
        self.moves = tuple(move for move in moves if str(move.source) != str(move.destination))
        self.should_cancel = should_cancel
        self.staged: list[_Staged] = []
        self.journal = journal
        self.context = context
        self._stagings = [_private_path(move.source) for move in self.moves]

    def _record(self, phase: str) -> None:
        if self.journal is None:
            return
        _write_journal(self.journal, {
            "format": _FORMAT,
            "phase": phase,
            "context": self.context,
            "moves": [
                {"source": str(move.source), "staging": str(staging), "destination": str(move.destination)}
                for move, staging in zip(self.moves, self._stagings)
            ],
        })

    def finish(self) -> None:
        """The application recorded the new paths: forget the journal."""
        if self.journal is not None:
            self.journal.unlink(missing_ok=True)

    def execute(self, progress: Callable[[int], None] = lambda _: None) -> None:
        sources = {move.source for move in self.moves}
        if len(sources) != len(self.moves) or len({move.destination for move in self.moves}) != len(self.moves):
            raise FileExistsError('Multiple managed artifacts claim the same path')
        for move in self.moves:
            if move.source.is_symlink() or move.destination.is_symlink():
                raise ValueError('Managed artifacts cannot be symbolic links')
            if taken_by_another(move.destination, sources):
                raise FileExistsError(f'Destination already exists: {move.destination}')
        if not self.moves:
            return
        self._record(_STAGING)
        try:
            for index, (move, staging) in enumerate(zip(self.moves, self._stagings)):
                _move(move.source, staging, self.should_cancel)
                self.staged.append(_Staged(move, staging))
                progress(int(40 * (index + 1) / len(self.moves)))
            self._record(_PUBLISHING)
            for index, item in enumerate(self.staged):
                _move(item.staging, item.move.destination, self.should_cancel)
                item.published = True
                progress(40 + int(50 * (index + 1) / len(self.staged)))
        except BaseException:
            self.rollback()
            raise

    def rollback(self) -> None:
        # Do not restore cycle sources until every published output is evacuated.
        for item in self.staged:
            if item.published and item.move.destination.exists():
                try:
                    _move(item.move.destination, item.staging, lambda: False)
                    item.published = False
                except OSError:
                    logger.exception('Could not evacuate relocation output %s', item.move.destination)
        restored = True
        for item in reversed(self.staged):
            if item.staging.exists():
                try:
                    _move(item.staging, item.move.source, lambda: False)
                except OSError:
                    restored = False
                    logger.exception('Preserving relocation staging file %s for recovery', item.staging)
        if restored:
            self.finish()


def recover_relocations(journals: Path, is_committed: Callable[[object], bool]) -> int:
    """Settle relocations a crash interrupted; returns how many were settled.

    ``is_committed`` gets the context the application gave the relocation and
    says whether it recorded the new paths. Only then are the files where they
    belong already; otherwise every file goes back to where it was.
    """
    settled = 0
    for journal in sorted(journals.glob("*.json")):
        try:
            record = json.loads(journal.read_text(encoding="utf-8"))
            if record.get("format") != _FORMAT:
                raise ValueError(f"unknown format {record.get('format')!r}")
            if not is_committed(record.get("context")) and not _roll_back(record):
                logger.error("Could not move every file of relocation %s back; its journal stays for the next start", journal)
                continue
        except Exception:
            logger.exception("Could not recover relocation %s", journal)
            continue
        journal.unlink(missing_ok=True)
        settled += 1
    return settled


def _roll_back(record: dict) -> bool:
    """Move every file of an interrupted relocation back to its source."""
    moves = [
        (Path(move["source"]), Path(move["staging"]), Path(move["destination"]))
        for move in record["moves"]
    ]
    if record["phase"] == _PUBLISHING:
        stagings = {staging for _source, staging, _destination in moves}
        # Every source was staged; take back what was published, first all of
        # it, so a destination that is another move's source is free again.
        for source, staging, destination in moves:
            leftover = _portable_path(destination)
            if leftover not in stagings and leftover.exists():
                # A copy to another disk that never finished.
                shutil.rmtree(leftover) if leftover.is_dir() else leftover.unlink(missing_ok=True)
            if not destination.exists():
                continue
            if staging.exists():
                # Copied to another disk, the original not yet removed: the staged one is complete.
                shutil.rmtree(destination) if destination.is_dir() else destination.unlink()
            else:
                _move(destination, staging, lambda: False)
    restored = True
    for source, staging, _destination in reversed(moves):
        if not staging.exists():
            continue
        if source.exists():
            logger.error("Cannot move %s back: %s exists", staging, source)
            restored = False
            continue
        _move(staging, source, lambda: False)
    return restored
