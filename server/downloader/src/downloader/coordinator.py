"""Execute an immutable plan. No ORM, HTTP API models, settings or scheduler."""
from __future__ import annotations

import errno
import logging
import os
import shutil
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Callable, Iterator

from .capacity import DownloadResources, resources as default_resources
from .downloader import download_file, download_hls
from .errors import DownloadCanceled, DownloadError
from .ffmpeg import convert_video_to_m4a, embed_media, remux_to_mp4
from .hls_bundle import (
    BundleSubtitle, add_hls_subtitles, download_hls_bundle, hls_asset_marker, hls_asset_root, missing_hls_bundle_files,
)
from .lifecycle import DownloadTracker
from .models import DownloadProgress, DownloadResult
from .plan import DownloadPlan
from .sidecars import AcquiredSidecar, SidecarDownloads, as_default_subtitle, default_subtitle
from .storage import TemporaryDownloadWorkspace, create_temporary_download_workspace, publish_temporary_download, reserve_unique_download_path
from .storage.artifacts import remove_download_artifacts
from .storage.copying import copy_file
from .storage.identity import ArtifactIdentity, inspect_artifact
from .storage.publication import PublicationJournal
from .storage.replacement import (
    PreviousDownload, ReplacementJournal, ReplacementSidecar, publish_replacement,
)
from .storage.space import wait_for_free_space
from .simulated import simulate_download
from .speed import limiter
from .ytdlp import download_ytdlp, download_ytdlp_hls_bundle

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PublishedSidecar:
    id: str
    kind: str
    path: str
    identity: ArtifactIdentity


@dataclass
class DownloadExecution:
    result: DownloadResult
    format_downloaded: str
    identity: ArtifactIdentity
    assets: tuple[PublishedSidecar, ...]
    workspace: TemporaryDownloadWorkspace
    journal: PublicationJournal | None
    replacement_journal: ReplacementJournal | None = None
    preserve_workspace: bool = False

    def rollback(self) -> None:
        # Once an in-place rename occurs its journal owns recovery. Removing the
        # published media would leave a missing download and lose both versions.
        if self.replacement_journal is not None:
            return
        try:
            if self.journal is not None:
                self.journal.rollback()
            try:
                current = inspect_artifact(self.result.path)
            except FileNotFoundError:
                return
            if current == self.identity:
                remove_download_artifacts(self.result.path)
        except OSError:
            # Preserve the crash-recovery journal if any rollback I/O fails.
            self.preserve_workspace = True
            raise

    def cleanup_workspace(self) -> None:
        if not self.preserve_workspace:
            self.workspace.cleanup()


def _name_taken(kind: str, name: str) -> str:
    """The warning for a sidecar left out because another file already has its name."""
    return f"Optional {kind} was not published: another file is already called '{name}'"


@contextmanager
def _local_activity(tracker: DownloadTracker, resources: DownloadResources, activity: str) -> Iterator[None]:
    with tracker.activity(activity):
        with resources.processing.acquire(
            should_cancel=tracker.is_canceled,
            waiting=lambda value: tracker.wait(activity, "processing_capacity" if value else None),
        ):
            yield


def _bundle_subtitles(subtitles: list[AcquiredSidecar], default: AcquiredSidecar | None) -> list[BundleSubtitle]:
    """The subtitles to keep in an HLS bundle, each named by its language and what sets it apart,
    such as "en (forced)"; players need a different name for each."""
    kept = []
    names: dict[str, int] = {}
    for subtitle in subtitles:
        if subtitle.webvtt is None:
            continue
        language = subtitle.spec.language or "und"
        marks = [mark.lower() for mark in ("forced" if subtitle.spec.forced else None, subtitle.spec.title) if mark]
        name = f"{language} ({', '.join(marks)})" if marks else language
        names[name] = names.get(name, 0) + 1
        kept.append(BundleSubtitle(
            subtitle.webvtt, language, name if names[name] == 1 else f"{name} {names[name]}",
            default=subtitle is default, forced=subtitle.spec.forced, parts=subtitle.webvtt_parts,
        ))
    return kept


def _tree_size(root: Path) -> int:
    files = list(root.rglob("*"))
    if any(path.is_symlink() for path in files):
        raise DownloadError("HLS assets must not contain symbolic links")
    return sum(path.stat().st_size for path in files if path.is_file())


def _publish_hls_assets(
    source: Path, destination: Path, *, tracker: DownloadTracker, transferred: int, total: int,
) -> None:
    if not source.is_dir():
        raise DownloadError("Completed HLS download is missing its media assets")
    if destination.exists():
        raise FileExistsError(destination)
    try:
        from .storage.temporary import _publish_complete_file
        _publish_complete_file(source, destination)
        tracker.progress("publish", DownloadProgress(total, total))
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    copied = transferred
    def copy_one(src: str, dst: str) -> str:
        nonlocal copied
        amount = copy_file(
            Path(src), Path(dst), should_cancel=tracker.is_canceled,
            progress=lambda value: tracker.progress("publish", DownloadProgress(copied + value.bytes_downloaded, total)),
        )
        copied += amount
        return dst
    try:
        shutil.copytree(source, destination, copy_function=copy_one)
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    shutil.rmtree(source)


def execute_download_plan(
    plan: DownloadPlan, *, tracker: DownloadTracker,
    resources: DownloadResources = default_resources,
    on_destination_reserved: Callable[[str], None] | None = None,
    on_media_transfer_complete: Callable[[], None] | None = None,
    previous: PreviousDownload | None = None,
    media_download_id: int | None = None,
    downloaded_publish_status: str | None = None,
) -> DownloadExecution:
    """Keep all optional behavior, resource ownership and publication here.

    Returned artifacts are complete but not yet committed to the application.
    The caller commits domain state, then releases the recovery workspace. A
    failed database commit must call rollback before cleanup_workspace.
    """
    tracker.install(plan)
    in_place = (
        previous is not None
        and str(previous.media.path) == plan.requested_destination
        and not plan.source.hls_bundle
    )
    if in_place and media_download_id is None:
        raise ValueError("In-place replacement requires the media download ID")
    # Preserve the configured direct-mode processing filesystem while keeping
    # the existing destination untouched. Its private workspace is cleaned by
    # the established startup filesystem reconciler if the process crashes.
    workspace_root = (
        Path(plan.requested_destination).parent
        if in_place and plan.download_mode == "direct"
        else plan.temporary_root
    )
    workspace = create_temporary_download_workspace(workspace_root, plan.requested_destination)
    reservation = None
    assets = None
    destination: Path | None = None
    journal: PublicationJournal | None = None
    replacement_journal: ReplacementJournal | None = None
    published: list[PublishedSidecar] = []
    successful = False
    owned_media: ArtifactIdentity | None = None
    transfer_path: Path | None = None
    try:
        if plan.download_mode == "direct" and not in_place:
            reservation = reserve_unique_download_path(plan.requested_destination)
            media_path = reservation.path
            destination = media_path
            if on_destination_reserved is not None:
                on_destination_reserved(str(media_path))
        else:
            media_path = workspace.path
        assets = SidecarDownloads(plan.assets, workspace.workspace, tracker, resources)
        if plan.source.remux_to_mp4:
            transfer_path = Path(str(media_path) + ".rawts")
        elif plan.source.convert_video_to_m4a:
            transfer_path = Path(str(media_path) + ".rawmedia")
        else:
            transfer_path = media_path
        lane = resources.lane(*plan.media_lane) if plan.media_lane else None
        with tracker.activity("media"):
            with (
                lane.acquire(
                    should_cancel=tracker.is_canceled,
                    waiting=lambda value: tracker.wait("media", "download_capacity" if value else None),
                ) if lane else nullcontext()
            ), resources.media.acquire(
                should_cancel=tracker.is_canceled,
                waiting=lambda value: tracker.wait("media", "download_capacity" if value else None),
            ):
                # A pause, such as at night, holds downloads that have not started yet.
                limiter.wait_while_paused(
                    tracker.is_canceled, waiting=lambda until: tracker.wait("media", "downloads_paused" if until else None, until),
                )
                # A full disk holds them too, so a download does not run out of room halfway and fail.
                wait_for_free_space(
                    (workspace_root, Path(plan.requested_destination).parent),
                    needed_bytes=plan.keep_free_bytes + (plan.source.expected_bytes or 0) if plan.keep_free_bytes else 0,
                    should_cancel=tracker.is_canceled,
                    waiting=lambda shortage: tracker.wait("media", "disk_space" if shortage else None),
                )
                ytdlp_assets = [spec for spec in plan.assets if spec.source_format == "ytdlp"]
                ytdlp_asset_ids = [spec.id for spec in ytdlp_assets]
                info_json = any(spec.kind == "info_json" for spec in ytdlp_assets)
                if plan.source.simulated:
                    transfer = partial(
                        simulate_download, extension=plan.source.extension, audio_only=plan.source.audio_only,
                        ytdlp_command=plan.source.simulated_ytdlp_command, ffmpeg_path=plan.ffmpeg_path,
                    )
                elif plan.source.ytdlp_command:
                    rate = limiter.share(resources.media.active)
                    transfer = partial(
                        partial(download_ytdlp_hls_bundle, ffmpeg_path=plan.ffmpeg_path) if plan.source.hls_bundle else download_ytdlp,
                        command=(*plan.source.ytdlp_command, *(("--limit-rate", f"{int(rate)}") if rate else ())),
                        subtitles_dir=workspace.workspace if any(spec.kind == "subtitle" for spec in ytdlp_assets) else None,
                        subtitles=plan.source.ytdlp_subtitles,
                        sponsorblock=plan.source.ytdlp_sponsorblock,
                        chapters=plan.source.ytdlp_chapters,
                        **({} if plan.source.hls_bundle else {
                            "throttle_guard": plan.source.ytdlp_throttle_guard,
                            "info_json_dir": workspace.workspace if info_json else None,
                            "separate_audio_dir": workspace.workspace if any(spec.kind == "audio" for spec in ytdlp_assets) else None,
                        }),
                    )
                else:
                    transfer = download_hls_bundle if plan.source.hls_bundle else download_hls if plan.source.use_hls else download_file
                result = transfer(
                    plan.source.url, str(transfer_path),
                    progress=lambda value: tracker.progress("media", value), should_cancel=tracker.is_canceled,
                )
        for asset_id in ytdlp_asset_ids:
            with tracker.activity(f"acquire:{asset_id}", foreground=False):
                assets.fulfil(asset_id, result)
        if media_path.is_file() and not (plan.source.remux_to_mp4 or plan.source.convert_video_to_m4a):
            owned_media = inspect_artifact(media_path)
        # Completion of the transfer releases its lease, not the operation. The
        # adapter can dispatch the next queued media after the snapshot commits.
        if on_media_transfer_complete is not None:
            on_media_transfer_complete()

        if plan.source.remux_to_mp4:
            with _local_activity(tracker, resources, "remux"):
                remux_to_mp4(str(transfer_path), str(media_path), ffmpeg_path=plan.ffmpeg_path, should_cancel=tracker.is_canceled)
            transfer_path.unlink(missing_ok=True)
            owned_media = inspect_artifact(media_path)
        elif plan.source.convert_video_to_m4a:
            with _local_activity(tracker, resources, "convert_audio"):
                convert_video_to_m4a(
                    str(transfer_path), str(media_path),
                    ffmpeg_path=plan.ffmpeg_path, should_cancel=tracker.is_canceled,
                )
            transfer_path.unlink(missing_ok=True)
            owned_media = inspect_artifact(media_path)
        default = default_subtitle(
            [asset for spec in plan.assets if spec.kind == "subtitle" for asset in assets.all(spec.id)],
            plan.default_subtitle_languages,
        )

        def publishable(asset_id: str) -> list[AcquiredSidecar]:
            """The files acquired for a planned asset, with the default subtitle under its own name."""
            return [as_default_subtitle(asset) if asset is default else asset for asset in assets.all(asset_id)]

        if plan.metadata_tags or plan.artwork_asset_id is not None or plan.subtitle_asset_ids:
            artwork = assets.get(plan.artwork_asset_id) if plan.artwork_asset_id is not None else None
            embedded = [asset for asset_id in plan.subtitle_asset_ids for asset in assets.all(asset_id)]
            subtitle_assets = tuple(
                (asset.spec.language or "und", str(asset.path), asset.spec.forced, asset.spec.title)
                for asset in embedded
            )
            with _local_activity(tracker, resources, "embed"):
                if plan.source.hls_bundle:
                    # An HLS bundle keeps its subtitles as WebVTT files of its own, listed in its master.
                    add_hls_subtitles(media_path, _bundle_subtitles(embedded, default))
                else:
                    embed_media(
                        str(media_path), metadata=dict(plan.metadata_tags),
                        thumbnail_path=str(artwork.path) if artwork is not None else None,
                        subtitles=subtitle_assets,
                        default_subtitle=next((index for index, asset in enumerate(embedded) if asset is default), None),
                        audio_only=plan.source.audio_only, square_artwork=plan.square_artwork,
                        ffmpeg_path=plan.ffmpeg_path, should_cancel=tracker.is_canceled,
                    )
            owned_media = inspect_artifact(media_path)
        acquired: list[AcquiredSidecar] = []
        planned_by_asset: dict[str, str] = {}
        for spec in plan.assets:
            found = publishable(spec.id)
            for asset in found:
                acquired.append(asset)
                planned_by_asset[asset.spec.id] = spec.id
            if not found and spec.publish and spec.source_format != "ytdlp":
                tracker.skip(f"publish:{spec.id}", f"Optional {spec.kind} was not published")
        targets = [item.target_suffix for item in acquired if item.spec.publish]
        if len(set(targets)) != len(targets) or media_path.suffix in targets:
            raise DownloadError("Auxiliary assets would collide with another planned output")

        with _local_activity(tracker, resources, "publish"):
            if in_place:
                assert previous is not None and media_download_id is not None
                tracker.ensure_active()
                replacement_journal, _replacement_identity, replacement_assets = publish_replacement(
                    media_download_id=media_download_id,
                    previous=previous,
                    media_source=media_path,
                    sidecars=tuple(
                        ReplacementSidecar(asset.spec.id, asset.spec.kind, asset.path, asset.target_suffix)
                        for asset in acquired if asset.spec.publish
                    ),
                    downloaded_bytes=result.bytes_downloaded,
                    format_downloaded=plan.source.format_downloaded,
                    downloaded_publish_status=downloaded_publish_status,
                    should_cancel=tracker.is_canceled,
                    progress=lambda value: tracker.progress("publish", value),
                )
                destination = previous.media.path
                published.extend(
                    PublishedSidecar(sidecar.asset_key, sidecar.kind, str(path), identity)
                    for sidecar, path, identity in replacement_assets
                )
                written = {sidecar.suffix for sidecar, _path, _identity in replacement_assets}
                for asset in acquired:
                    if asset.spec.publish and asset.target_suffix not in written:
                        tracker.warn(_name_taken(asset.spec.kind, destination.stem + asset.target_suffix))
            else:
                if plan.download_mode == "temporary":
                    media_size = media_path.stat().st_size
                    total = media_size + (_tree_size(hls_asset_root(media_path)) if plan.source.hls_bundle else 0)
                    destination = publish_temporary_download(
                        media_path, plan.requested_destination, should_cancel=tracker.is_canceled,
                        progress=lambda value: tracker.progress("publish", DownloadProgress(value.bytes_downloaded, total)),
                    )
                    # Record ownership before any subsequent HLS publication can
                    # fail, including when the main file crossed filesystems.
                    owned_media = inspect_artifact(destination)
                    if plan.source.hls_bundle:
                        _publish_hls_assets(hls_asset_root(media_path), hls_asset_root(destination), tracker=tracker, transferred=media_size, total=total)
                assert destination is not None
                owned_media = inspect_artifact(destination)
                journal = PublicationJournal(workspace.workspace, destination)
        if in_place:
            # Publication staged and renamed all sidecars before the media.
            # Report their completed lifecycle stages after the media publish
            # stage, preserving the tracker dependency graph.
            for spec in plan.assets:
                if not spec.publish or (not assets.all(spec.id) and spec.source_format != "ytdlp"):
                    continue
                activity = f"publish:{spec.id}"
                size = sum(
                    asset.identity.size_bytes for asset in published
                    if planned_by_asset.get(asset.id) == spec.id
                )
                with tracker.activity(activity):
                    tracker.progress(activity, DownloadProgress(size, size))
        else:
            assert journal is not None
            for spec in plan.assets:
                files = publishable(spec.id)
                if not spec.publish or (not files and spec.source_format != "ytdlp"):
                    continue
                activity = f"publish:{spec.id}"
                # A yt-dlp subtitle spec publishes one file per language, or none.
                with tracker.activity(activity):
                    for asset in files:
                        path = journal.publish(
                            asset.path, asset.target_suffix, should_cancel=tracker.is_canceled,
                            progress=lambda value, activity=activity: tracker.progress(activity, value),
                        )
                        if path is None:
                            tracker.warn(_name_taken(asset.spec.kind, destination.stem + asset.target_suffix))
                            continue
                        published.append(PublishedSidecar(asset.spec.id, asset.spec.kind, str(path), inspect_artifact(path)))
        if plan.file_date is not None:
            _set_file_date(plan.file_date, destination, *(sidecar.path for sidecar in published))
        with tracker.activity("verify"):
            identity = inspect_artifact(destination)
            if identity.size_bytes <= 0:
                raise DownloadError("Downloaded media is empty")
            if plan.source.hls_bundle and missing_hls_bundle_files(destination):
                raise DownloadError("Published HLS bundle is incomplete")
        tracker.start("finalize")
        tracker.ensure_active()
        successful = True
        return DownloadExecution(
            DownloadResult(str(destination), result.bytes_downloaded, result.segments_downloaded, sponsorblock=result.sponsorblock, video=result.video, subtitles=result.subtitles, cut_chapters=result.cut_chapters, chapters=result.chapters, site_chapters=result.site_chapters),
            plan.source.format_downloaded, identity, tuple(published), workspace, journal,
            replacement_journal=replacement_journal,
        )
    except BaseException as exc:
        tracker.cancel(user_requested=isinstance(exc, DownloadCanceled) and tracker.failure is None)
        if tracker.failure is not None and tracker.failure is not exc:
            raise tracker.failure from exc
        raise
    finally:
        # No worker can write into a workspace after it is removed, even when a
        # future failed or cancellation arrived during an unrelated media stage.
        if assets is not None:
            assets.close()
        if not successful:
            if journal is not None:
                journal.rollback()
            if not in_place and destination is not None and owned_media is not None:
                try:
                    current = inspect_artifact(destination)
                except FileNotFoundError:
                    current = None
                if current == owned_media:
                    remove_download_artifacts(str(destination))
            if transfer_path is not None and (plan.source.remux_to_mp4 or plan.source.convert_video_to_m4a):
                transfer_path.unlink(missing_ok=True)
            workspace.cleanup()
        if reservation is not None:
            reservation.release_if_unclaimed()


def _set_file_date(when: datetime, *paths: str | Path) -> None:
    """Give the published files a date, so players that sort by file date show them in order."""
    timestamp = (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()
    for path in paths:
        try:
            os.utime(path, (timestamp, timestamp))
        except OSError:
            # A file keeps the time it was written where the filesystem refuses another.
            logger.info("Could not set the date of %s", path, exc_info=True)
