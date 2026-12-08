"""Telling whoever started an action from VODLoft how it ended, as an event of their own that the UI shows as a toast.

Every kind of action names its outcome in its own words here: an indexing says how many episodes it found, a file
rename how many files it renamed. A kind without words of its own gets the generic ones. Because the outcome is an
event, a rule can also send it on, such as a push when a long action is done.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy.orm import Session

from backend.types.collection_contracts import DEFAULT_WORDS, collection_contract
from backend.types.happenings import Happening
from backend.utils.helpers import name_in_text
from sources import Names


class Operation(Protocol):
    """What an action's toast is made of: the scheduler's snapshot of the operation."""

    id: str
    kind: str
    title: str
    status: str
    message: str | None
    result: dict[str, Any] | None
    context: dict[str, Any] | None
    error: str | None
    progress_current: int
    progress_total: int
    requested_by_user_id: int | None


Words = Callable[[Operation], str]


def _context(operation: Operation, key: str) -> Any:
    value = (operation.context or {}).get(key)
    return value if value not in ("", None) else None


def _result(operation: Operation, key: str) -> Any:
    value = ((operation.result or {}).get("data") or {}).get(key)
    return value if value not in ("", None) else None


def _number(*values: Any) -> int:
    """The first value that is a number, else 0."""
    return next((value for value in values if isinstance(value, (int, float)) and not isinstance(value, bool)), 0)


def _first(*values: Any) -> Any:
    """The first value that is set."""
    return next((value for value in values if value is not None), None)


def _summary(operation: Operation) -> str | None:
    summary = (operation.result or {}).get("summary")
    return summary if isinstance(summary, str) and summary else None


def _completed(operation: Operation) -> int:
    return _number(_result(operation, "completed"), operation.progress_current)


def _counted(count: int, names: Names) -> str:
    return f"{count:,} {names.singular if count == 1 else names.plural}"


def _files(count: int) -> str:
    return _counted(count, Names("file", "files"))


def _episodes(operation: Operation) -> Names:
    """What the action's collection calls its episodes, such as tracks, from its type."""
    collection_type = _context(operation, "collection_type")
    return collection_contract(collection_type).words.episode if collection_type else DEFAULT_WORDS.episode


def _collection(operation: Operation) -> str:
    return name_in_text(_context(operation, "collection_title") or operation.title)


def _profile(operation: Operation) -> str:
    return _context(operation, "local_media_profile_name") or operation.title


def _movie(operation: Operation) -> str:
    return _context(operation, "movie_title") or operation.title


def _http_error(error: str | None) -> str | None:
    """The message in an HTTP error's JSON body, such as a Site's refusal."""
    match = re.match(r"^HTTP error \d+:\s*([\s\S]+)$", error or "")
    if not match:
        return None
    try:
        body = json.loads(match.group(1))
    except ValueError:
        return None
    message = body.get("error") if isinstance(body, dict) else None
    return message.strip() if isinstance(message, str) and message.strip() else None


def _indexed(operation: Operation) -> str:
    count = _result(operation, "episodes_found")
    if count is None:
        return f"Indexing finished for {_collection(operation)}"
    return f"Indexed {_collection(operation)}: {_counted(count, _episodes(operation))} found"


def _synced(operation: Operation) -> str:
    count = _number(_result(operation, "episodes_found"))
    episodes = _episodes(operation)
    return f"Sync finished for {_collection(operation)}: {count:,} new {episodes.singular if count == 1 else episodes.plural} found"


def _collection_info(operation: Operation) -> str:
    count = operation.progress_total
    if count == 0:
        return f"No {_episodes(operation).plural} to refresh in {_collection(operation)}"
    return f"Info refresh completed for {_counted(count, _episodes(operation))} in {_collection(operation)}"


def _renamed(title: str, operation: Operation) -> str:
    renamed = _number(_result(operation, "files_renamed")) + _number(_result(operation, "files_recovered"))
    unchanged = _number(_result(operation, "files_unchanged"))
    considered = _number(_result(operation, "files_considered"), renamed + unchanged)
    skipped = _number(_result(operation, "files_skipped_existing"))
    if considered == 0:
        return f"No existing files needed renaming for {name_in_text(title)}"
    if renamed == 0 and skipped == 0:
        return f"The files of {name_in_text(title)} already had the right names"
    already = f"; {unchanged:,} already matched" if unchanged else ""
    # A file whose new name another file has already stays as it is: say so, rather than that nothing happened.
    kept = (
        f"; {_files(skipped)} kept {'its' if skipped == 1 else 'their'} old name, as another file has the new one"
        if skipped else ""
    )
    return f"File Rename finished for {name_in_text(title)}: {_files(renamed)} renamed{already}{kept}"


def _metadata_written(operation: Operation) -> str:
    retagged = _number(_result(operation, "files_retagged"))
    nfos = _number(_result(operation, "nfos_written"))
    failed = _number(_result(operation, "files_failed"))
    if retagged + nfos == 0 and failed == 0:
        return f"No downloaded files of {_collection(operation)} needed new metadata"
    parts = [
        f"updated the tags of {_files(retagged)}" if retagged else "",
        f"wrote {nfos:,} NFO {'file' if nfos == 1 else 'files'}" if nfos else "",
    ]
    done = " and ".join(part for part in parts if part) or "nothing changed"
    kept = f"; {_files(failed)} kept their old metadata" if failed else ""
    return f"Writing metadata into files finished for {_collection(operation)}: {done}{kept}"


def _with_summary(otherwise: str) -> Words:
    """The task's own summary after the collection's name, or ``otherwise`` about the collection."""
    def words(operation: Operation) -> str:
        summary = _summary(operation)
        return f"{_collection(operation)}: {summary}" if summary else f"{_collection(operation)} {otherwise}"
    return words


def _moved(operation: Operation) -> str:
    target = _context(operation, "target_local_media_profile_name") or "the other profile"
    skipped = _number(_result(operation, "episodes_skipped"))
    stayed = f"; {_counted(skipped, _episodes(operation))} stayed" if skipped else ""
    return f"Moved {_counted(_number(_result(operation, 'episodes_moved')), _episodes(operation))} to {target}{stayed}"


def _downloads_done(operation: Operation) -> int:
    return _number(
        _result(operation, "downloads_completed"), _result(operation, "completed"), _context(operation, "downloads_requested"),
    )


def _profiles_disabled(count: int) -> str:
    return f"; {_counted(count, Names('Download Profile', 'Download Profiles'))} disabled" if count else ""


def _using_profiles(count: Any) -> str:
    return f" using {_counted(count, Names('Local Media Profile', 'Local Media Profiles'))}" if isinstance(count, int) else ""


def _profile_deleted(operation: Operation) -> str:
    files = _number(_result(operation, "files_deleted"), operation.progress_total)
    disabled = _profiles_disabled(_number(_context(operation, "download_profiles_disabled")))
    return f"Deleted downloads for {_profile(operation)}: {_files(files)} removed{disabled}"


def _collection_deleted(operation: Operation) -> str:
    files = _number(_result(operation, "episode_files"), _result(operation, "completed"))
    profiles = _first(_result(operation, "local_media_profiles"), _context(operation, "local_media_profiles_requested"))
    disabled = _profiles_disabled(_number(_result(operation, "download_profiles_disabled")))
    return (
        f"Deleted downloads for {_collection(operation)}: {files:,} {_episodes(operation).singular} "
        f"{'file' if files == 1 else 'files'} deleted{_using_profiles(profiles)}{disabled}"
    )


def _collection_redownloaded(operation: Operation) -> str:
    files = _number(
        _result(operation, "episode_files"), _result(operation, "completed"), _context(operation, "downloads_requested"),
    )
    profiles = _first(_result(operation, "local_media_profiles"), _context(operation, "local_media_profiles_requested"))
    return (
        f"Bulk delete and re-download finished for {_collection(operation)}: {files:,} {_episodes(operation).singular} "
        f"{'file' if files == 1 else 'files'} re-downloaded{_using_profiles(profiles)}"
    )


def _quick_stopped(operation: Operation) -> str:
    if operation.message and operation.message != "Canceled by user":
        return f"Quick download of {name_in_text(operation.title)} stopped: {operation.message}"
    return f"Quick download of {name_in_text(operation.title)} was canceled"


def _downloads(count: int) -> str:
    return _counted(count, Names("download", "downloads"))


@dataclass(frozen=True)
class ActionWords:
    """How an action of one kind tells its outcome. Unset outcomes get the generic words."""

    label: str
    succeeded: Words | None = None
    partial: Words | None = None
    canceled: Words | None = None
    failed: Words | None = None
    tell_success: bool = True
    """Whether its success is told here; a Quick download that is ready tells its owner itself, with its file."""


WORDS: dict[str, ActionWords] = {
    "collection.index": ActionWords("Collection indexing", _indexed),
    "collection.sync": ActionWords("Sync", _synced),
    "collection.refresh_metadata": ActionWords("Info refresh", _collection_info),
    "episode.refresh_metadata": ActionWords(
        "Info refresh", lambda op: f"Info refresh completed for {_context(op, 'episode_title') or op.title}",
    ),
    "collection.rename_files": ActionWords("File Rename", lambda op: _renamed(_context(op, "collection_title") or op.title, op)),
    "collection.rewrite_metadata": ActionWords("Writing metadata into files", _metadata_written),
    "collection.change_identification": ActionWords(
        "Episode identification change", _with_summary("numbers its episodes the new way"),
    ),
    "collection.renumber": ActionWords("Numbering again", _with_summary("has its moved episodes in place")),
    "collection.remove_left_episodes": ActionWords("Removing what left", _with_summary("let go of what left it")),
    "collection.scan_existing_files": ActionWords(
        "Existing files scan", lambda op: f"Existing files for {_collection(op)} are ready to review",
    ),
    "local_media_profile.manage_custom_indexes": ActionWords(
        "Custom indexing", lambda op: f"Custom indexing updated for {_profile(op)}",
    ),
    "local_media_profile.rename_files": ActionWords("File Rename", lambda op: _renamed(_profile(op), op)),
    "local_media_profile.move_episodes": ActionWords("Move episodes", _moved),
    "local_media_profile.redownload_media": ActionWords(
        "Re-download media",
        lambda op: f"Re-download finished for {_profile(op)}: {_files(_downloads_done(op))} re-downloaded",
    ),
    "local_media_profile.delete_downloads": ActionWords("Delete downloads", _profile_deleted),
    "download_profile.delete_out_of_scope": ActionWords(
        "Delete downloads outside its filters",
        lambda op: (
            f"Deleted {_downloads(_number(_result(op, 'downloads_deleted'), op.progress_total))} outside the filters "
            f"of {_collection(op)}"
        ),
    ),
    "collection.delete_downloads": ActionWords("Bulk delete downloads", _collection_deleted),
    "collection.download_all": ActionWords(
        "Bulk download",
        lambda op: (
            f"Bulk download finished for {_collection(op)}: {_counted(_downloads_done(op), _episodes(op))} downloaded"
        ),
    ),
    "collection.redownload_episodes": ActionWords("Bulk delete and re-download", _collection_redownloaded),
    "movie.refresh_extras": ActionWords("Movie extra refresh"),
    "movie.delete_downloads": ActionWords(
        "Delete downloads",
        lambda op: (
            f"Deleted downloads for {_movie(op)}: {_files(_number(_result(op, 'files_deleted'), op.progress_total))} removed"
        ),
    ),
    "movie.redownload_media": ActionWords(
        "Re-download media",
        lambda op: f"Re-download finished for {_movie(op)}: {_files(_downloads_done(op))} re-downloaded",
    ),
    "media_download.bulk_retry": ActionWords(
        "Retry downloads",
        succeeded=lambda op: f"Retry finished for {_downloads(_downloads_done(op))}",
        canceled=lambda op: (
            f"Retry all canceled before all {_downloads(_number(_context(op, 'downloads_requested')))} finished"
        ),
        failed=lambda op: f"Retry all failed: {op.error}" if op.error else "Retry all failed",
    ),
    "media_download.bulk_cancel": ActionWords(
        "Cancel downloads",
        succeeded=lambda op: f"Canceled {_downloads(op.progress_total)}",
        partial=lambda op: f"Canceled {_completed(op):,} of {op.progress_total:,} downloads",
        canceled=lambda op: f"Cancel all stopped after {_completed(op):,} of {op.progress_total:,} downloads",
    ),
    "media_download.bulk_delete_unavailable": ActionWords(
        "Delete unavailable download records",
        succeeded=lambda op: (
            f"Deleted {_counted(_number(_result(op, 'downloads_deleted'), op.progress_total), Names('download record', 'download records'))}"
        ),
        partial=lambda op: (
            f"Deleted {_number(_result(op, 'downloads_deleted'), _completed(op)):,} of {op.progress_total:,} "
            "unavailable download records"
        ),
        canceled=lambda op: (
            f"Delete unavailable stopped after {_number(_result(op, 'downloads_deleted'), _completed(op)):,} of "
            f"{op.progress_total:,} records"
        ),
        failed=lambda op: f"Delete unavailable failed: {op.error}" if op.error else "Delete unavailable failed",
    ),
    "media.download": ActionWords(
        "Download",
        succeeded=lambda op: _summary(op) or f"Downloaded {name_in_text(op.title)}",
        failed=lambda op: _http_error(op.error)
        or f"Download failed for {name_in_text(op.title)}{f': {op.error}' if op.error else ''}",
    ),
    "quick.download": ActionWords(
        "Quick download",
        canceled=_quick_stopped,
        failed=lambda op: _summary(op)
        or f"Quick download failed for {name_in_text(op.title)}{f': {op.error}' if op.error else ''}",
        tell_success=False,
    ),
    "quick.delivered": ActionWords("Quick download delivered", lambda op: f"{name_in_text(op.title)} was downloaded"),
}


def _generic(operation: Operation, words: ActionWords | None) -> str:
    label = words.label if words else (operation.title or "Operation")
    title = name_in_text(operation.title)
    if operation.status == "SUCCEEDED":
        return _summary(operation) or operation.message or f"{title} completed"
    if operation.status == "PARTIAL":
        total = _number(_result(operation, "total"), operation.progress_total)
        return f"{label} partially completed for {title}: {_completed(operation)}/{total} tasks succeeded"
    if operation.status == "CANCELED":
        if operation.message and operation.message != "Canceled by user":
            return f"{label} stopped for {title}: {operation.message}"
        return f"{label} was canceled for {title}"
    return f"{label} failed for {title}{f': {operation.error}' if operation.error else ''}"


def outcome_words(operation: Operation) -> str | None:
    """How the finished action ended, in its own words; None when it is told elsewhere."""
    words = WORDS.get(operation.kind)
    if words is not None and operation.status == "SUCCEEDED" and not words.tell_success:
        return None
    told = {
        "SUCCEEDED": words and words.succeeded, "PARTIAL": words and words.partial,
        "CANCELED": words and words.canceled, "FAILED": words and words.failed,
    }.get(operation.status)
    return told(operation) if told else _generic(operation, words)


def tell_operation_finished(session: Session, operation: Operation) -> None:
    """Tell whoever started the action how it ended: a toast for them, which rules can pass on.

    ``session`` is the write transaction that finished it.
    """
    from backend.services.notifications.events import emit

    words = outcome_words(operation)
    if words is None:
        return
    failed = operation.status == "FAILED"
    emit(
        session, Happening.OPERATION_FAILED if failed else Happening.OPERATION_FINISHED,
        title=words, user_id=operation.requested_by_user_id,
        data={"operationId": operation.id, "kind": operation.kind, "outcome": operation.status.lower()},
    )
