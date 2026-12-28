"""The quick download of a whole collection: list it, download its videos one after the other, hand over one ZIP.

It holds one download slot for as long as it runs, like a single quick download, and reports its progress by a plan
of two steps, listing and downloading, with the download of the video it is on beside it for the Quick download page.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import asdict
from pathlib import Path

from backend.services import quick_download_history as history
from backend.services.quick_collections import (
    LeftOut, QuickZip, count_words, item_request, left_out_message, list_items, media_names, zip_file_name,
)
from backend.services.quick_downloads import (
    QuickDownloadRefused, QuickDownloadRequest, QuickRules, prepare_quick_download_plan, ready_manifest,
)
from backend.types import work_weights
from config import get_settings
from downloader import DownloadCanceled, DownloadError
from downloader.capacity import resources
from downloader.coordinator import execute_download_plan
from downloader.lifecycle import DownloadSnapshot, DownloadTracker, download_completion_fraction
from downloader.storage.quick import remove_quick_folder, write_manifest
from downloader.storage.space import InsufficientSpaceError
from downloader.transfer_context import transfer_context
from progress_plan import PlanSnapshot, PlanTracker, StageSpec
from sources import Names, get_source
from sources.pacing import RequestCanceled, request_context
from task_manager.scheduler.results import TaskResult
from task_manager.tasks.media_download_operations import on_media_download_transfer_complete
from task_manager.tasks.quick_download_operations import mark_quick_download_started

logger = logging.getLogger(__name__)

_GIGABYTE = 1024 ** 3


class _CollectionProgress:
    """One report for the plan and the video being downloaded, so the task's percentage is the plan's.

    The video's download snapshot goes along as the Quick download page shows a single quick download's, except that
    it never says its media transfer is done before the last video's is, so the download slot stays taken.
    """

    def __init__(self, progress, names: Names, limit: int | None) -> None:
        self.progress = progress
        self.names = names
        self._lock = threading.RLock()
        self._download: DownloadSnapshot | None = None
        self._last = False
        self._label = f"Listing the {names.plural}"
        self.plan = PlanTracker((
            StageSpec(
                id="list", code="list_videos", label=f"Listing the {names.plural}", unit=names.plural,
                weight=max(work_weights.DEFAULT, (limit or 1) * work_weights.LOOK_UP_VIDEO),
            ),
            StageSpec(
                id="videos", code="download_videos", label=f"Downloading the {names.plural}", unit=names.plural,
                weight=max(work_weights.DEFAULT, (limit or 1) * work_weights.DOWNLOAD_VIDEO),
            ),
        ), sink=self._write)

    def canceled(self) -> bool:
        return bool(self.progress()) if callable(self.progress) else False

    def ensure_active(self) -> None:
        if self.canceled():
            raise DownloadCanceled("Canceled")

    def listed(self, done: int, total: int) -> None:
        self.plan.progress("list", done / total if total else None, done=done, total=total or None)

    def video(self, position: int, total: int, title: str) -> None:
        with self._lock:
            self._download = None
            self._last = position == total
            self._label = f"{position} of {count_words(total, self.names)}: {title}"
        self.plan.progress("videos", (position - 1) / total, done=position - 1, total=total)

    def downloaded(self, position: int, total: int) -> None:
        self.plan.progress("videos", position / total, done=position, total=total)

    def download_sink(self, position: int, total: int):
        def report(snapshot: DownloadSnapshot) -> None:
            with self._lock:
                self._download = snapshot
            fraction = download_completion_fraction(snapshot)
            self.plan.progress("videos", (position - 1 + fraction) / total, done=position - 1, total=total)
        return report

    def _write(self, snapshot: PlanSnapshot) -> None:
        if not self.progress:
            return
        with self._lock:
            download = asdict(self._download) if self._download is not None else None
            if download is not None and not self._last:
                download["primary_transfer_complete"] = False
            label = self._label
        completion = min(99, int(100 * snapshot.fraction))
        meta = {
            "plan": {"main_activity": snapshot.main_activity, "stages": [asdict(stage) for stage in snapshot.stages]},
            "download": download,
            "collection": {"label": label},
        }
        message = snapshot.main.label if snapshot.main is not None else None
        from task_manager.scheduler.executor import ProgressUpdater, TaskCancellationRequested
        if isinstance(self.progress, ProgressUpdater):
            try:
                self.progress.set(completion, message, meta=meta, completion_percent=completion)
            except TaskCancellationRequested as exc:
                raise DownloadCanceled(str(exc)) from exc
        else:
            self.progress.set(completion, message, meta=meta)


def _download_item(
    item: QuickDownloadRequest, folder: Path, reporter: _CollectionProgress, position: int, total: int,
) -> Path:
    """Download one of the collection's videos into its folder, as a single quick download does."""
    tracker = DownloadTracker(reporter.download_sink(position, total), reporter.progress if callable(reporter.progress) else None)
    execution = None
    try:
        with tracker:
            def waiting(event):
                tracker.wait("prepare", event.reason if event else None, event.until if event else None)
            with request_context(observer=waiting, should_cancel=tracker.is_canceled), transfer_context(tracker.is_canceled, waiting):
                plan = prepare_quick_download_plan(item, folder, tracker)
            execution = execute_download_plan(
                plan, tracker=tracker, resources=resources,
                # Only the last video frees the download slot; the others keep it for the next one.
                on_media_transfer_complete=on_media_download_transfer_complete if position == total else None,
            )
            tracker.ensure_active()
            tracker.finish()
            return Path(execution.result.path)
    except BaseException as exc:
        tracker.cancel(user_requested=isinstance(exc, (DownloadCanceled, RequestCanceled)))
        tracker.stop_reporting()
        raise
    finally:
        if execution is not None:
            execution.cleanup_workspace()


def _reason(exc: Exception) -> str:
    return str(exc) or exc.__class__.__name__


def run_quick_collection(request: QuickDownloadRequest, folder_of, *, progress=None) -> TaskResult:
    """List the collection, download its videos into its folder and the ZIP, then describe the ZIP in the manifest.

    ``folder_of`` gives the collection's own, empty folder, as it does a single quick download's. A video that
    cannot be downloaded is left out; only a collection of which none could be is a failure.
    """
    source = get_source(request.source_key)
    names = media_names(source, request.url)
    mark_quick_download_started()
    reporter = _CollectionProgress(progress, names, request.limit)
    resources.media.configure(get_settings().download_settings.max_concurrent_downloads)
    ready = False
    folder: Path | None = None
    try:
        with folder_of(request.id, reporter.ensure_active) as folder:
            reporter.plan.start("list")
            with request_context(should_cancel=reporter.canceled):
                items, left_out = list_items(request, source, listed=reporter.listed)
            reporter.ensure_active()
            reporter.plan.complete("list")
            if not items:
                reason = left_out[0].reason if left_out else f"It has no {names.plural}"
                return _failed(request, f"{request.title}: nothing to download. {reason}", reason)
            total = len(items)
            reporter.plan.reweigh("videos", total * work_weights.DOWNLOAD_VIDEO)
            reporter.plan.start("videos")
            archive = QuickZip(folder / zip_file_name(request.title), numbered=request.in_list_order, count=total)
            rules = QuickRules.from_settings()
            for position, details in enumerate(items, 1):
                reporter.video(position, total, details.title)
                try:
                    path = _download_item(item_request(request, source, details), folder, reporter, position, total)
                except InsufficientSpaceError as exc:
                    reporter.ensure_active()
                    left_out.extend(LeftOut(rest.title, _reason(exc)) for rest in items[position - 1:])
                    break
                except (DownloadError, QuickDownloadRefused) as exc:
                    if isinstance(exc, DownloadCanceled):
                        raise
                    reporter.ensure_active()
                    logger.info("Leaving '%s' out of quick download %s: %s", details.title, request.id, exc)
                    left_out.append(LeftOut(details.title, _reason(exc)))
                    continue
                if rules.max_bytes and archive.size_bytes + path.stat().st_size > rules.max_bytes:
                    path.unlink(missing_ok=True)
                    limit = f"The ZIP would be larger than the {rules.max_bytes / _GIGABYTE:g} GB the rules in Settings allow"
                    left_out.extend(LeftOut(rest.title, limit) for rest in items[position - 1:])
                    break
                archive.add(position, path)
                reporter.downloaded(position, total)
            if archive.files == 0:
                reason = left_out[0].reason if left_out else f"No {names.singular} could be downloaded"
                return _failed(request, f"{request.title}: no {names.singular} could be downloaded. {reason}", reason)
            reporter.plan.complete("videos")
            manifest = ready_manifest(
                request, archive.path, archive.size_bytes,
                format=f"{request.choice.label} · ZIP of {count_words(archive.files, names)}",
            )
            write_manifest(folder, manifest)
            ready = True
        message = left_out_message(left_out, names)
        history.record_outcome(request.id, history.READY, size_bytes=manifest.size_bytes, message=message)
        from task_manager.tasks.workers.quick_download.service import _tell_owner
        _tell_owner(request, manifest.file_name)
        summary = f"{request.title} is ready to download: {count_words(archive.files, names)}"
        return TaskResult(
            summary=f"{summary}. {message}" if message else summary,
            data={
                "quick_download_id": request.id,
                "file_name": manifest.file_name,
                "size_bytes": manifest.size_bytes,
                "format": manifest.format,
                "files": archive.files,
                "left_out": [asdict(item) for item in left_out],
                "expires_at": manifest.expires_at.isoformat(),
            },
        )
    except QuickDownloadRefused as exc:
        return _failed(request, str(exc), str(exc), outcome=history.REFUSED)
    finally:
        if not ready and folder is not None:
            remove_quick_folder(folder)


def _failed(request: QuickDownloadRequest, summary: str, reason: str, *, outcome: str = history.FAILED) -> TaskResult:
    history.record_outcome(request.id, outcome, message=reason)
    return TaskResult(summary=summary, outcome="failed")
