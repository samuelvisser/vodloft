"""Moving a collection's downloaded files when a setting of the collection that names them changes, such as its name.

An output template can name files by the collection's own settings, such as ``{{ collection }}``. Changing one is an
explicit change by the user, so saving it moves the files it renames right away, and writes their metadata again,
which holds those settings too. The Edit page shows what moves before it saves (``preview_settings_change``), with
what changed as from → to, like every Move dialog.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from backend.db.models import Collection, Episode
from backend.db.models.media_download import EpisodeMediaDownload
from backend.operations.collections import CollectionFileRenameOperation
from backend.services.change_preview import ChangePreview, Effects, ProfileFilesChange, RenamedFiles
from backend.services.episode_identification import profile_file_changes
from backend.services.move_causes import Settings, settings_of
from backend.services.profile_file_renames import collection_renames
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.move_cause_types import MoveCause, MoveCauseOrigin
from task_manager.scheduler.operation_factory import create_operation
from task_manager.scheduler.operations import queue_operation_target_dispatch

_ON_DISK = (MediaDownloadArtifactStatus.AVAILABLE.value, MediaDownloadArtifactStatus.CORRUPTED.value)


def naming_settings(collection: Collection) -> Settings:
    """The collection's settings that can name its files, as they are now: take them before changing them."""
    return settings_of(collection, MoveCauseOrigin.COLLECTION)


def _changes(collection: Collection, before: Settings) -> list[MoveCause]:
    """What changed of the settings that can name the collection's files since ``before``. A custom metadata field
    that is new or gone changed too: it was or became empty."""
    after = naming_settings(collection)
    changes = []
    for setting, subject_id in dict.fromkeys([*before, *after]):
        was, now = before.get((setting, subject_id), (None, None))[0], after.get((setting, subject_id), (None, None))[0]
        if was != now:
            changes.append(MoveCause(MoveCauseOrigin.COLLECTION, setting, was, now, subject_id))
    return changes


def preview_settings_change(s: Session, collections: Sequence[Collection], change: Callable[[], None]) -> ChangePreview:
    """What saving ``change`` of settings that can name the files of ``collections``, such as a collection's name or
    its creator's, does to their downloaded files: those that get another path, by collection, and the metadata
    written again, with the settings that cause it. ``change`` is made in ``s``, which the caller rolls back: nothing
    is saved. Reading only."""
    before = [(collection, naming_settings(collection)) for collection in collections]
    renamed: list[RenamedFiles] = []
    profile_files: list[ProfileFilesChange] = []
    causes: dict[tuple, MoveCause] = {}
    with s.no_autoflush:
        change()
        for collection, settings in before:
            changed = _changes(collection, settings)
            if not changed:
                continue
            moving = collection_renames(s, collection.id)
            if not moving:
                continue
            renamed += moving
            profile_files += profile_file_changes(s, collection, set())
            for cause in changed:
                causes.setdefault(cause.key, cause)
    return ChangePreview(
        effects=Effects(renamed=renamed, profile_files=_by_profile(profile_files)), causes=list(causes.values()),
    )


def _by_profile(changes: list[ProfileFilesChange]) -> list[ProfileFilesChange]:
    """The changes to the files of several collections, added up by Local Media Profile."""
    totals: dict[str, ProfileFilesChange] = {}
    for change in changes:
        was = totals.get(change.name)
        totals[change.name] = change if was is None else ProfileFilesChange(
            change.name, was.files_renamed + change.files_renamed, was.metadata_rewritten + change.metadata_rewritten,
            renamed_in_folder=all(
                part.renamed_in_folder for part in (was, change) if part.files_renamed
            ),
        )
    return list(totals.values())


def move_after_settings_change(s: Session, collection: Collection, before: Settings) -> str | None:
    """Rename the collection's downloaded files after a saved change of the settings that name them, from ``before``,
    and write their metadata again. Returns the id of that work, or None when nothing that names them changed or
    nothing is downloaded.

    ``s`` is the write transaction's session of the change."""
    if not _changes(collection, before):
        return None
    profile_ids = sorted(set(s.scalars(
        select(EpisodeMediaDownload.local_media_profile_id)
        .join(Episode, Episode.id == EpisodeMediaDownload.media_item_id)
        .where(Episode.collection_id == collection.id, EpisodeMediaDownload.artifact_status.in_(_ON_DISK))
    )))
    if not profile_ids:
        return None
    operation = create_operation(s, CollectionFileRenameOperation(
        collection, local_media_profile_ids=profile_ids, rewrite_metadata=True,
    ))
    for profile_id in profile_ids:
        queue_operation_target_dispatch(s, operation.id, f"profile:{profile_id}")
    return operation.id


@contextmanager
def moving_named_files(collections: Iterable[Collection]) -> Iterator[None]:
    """Move the downloaded files of the collections that the change made inside it gives another path, such as a new
    name for their creator, and write their metadata again (``move_after_settings_change``). Runs in a write
    transaction."""
    before = [(collection, naming_settings(collection)) for collection in collections]
    yield
    for collection, settings in before:
        s = object_session(collection)
        if s is not None and collection in s:
            move_after_settings_change(s, collection, settings)


__all__ = ["move_after_settings_change", "moving_named_files", "naming_settings", "preview_settings_change"]
