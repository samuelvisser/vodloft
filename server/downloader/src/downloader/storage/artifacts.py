from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Optional

from downloader import hls_asset_marker, hls_asset_root

logger = logging.getLogger(__name__)


def remove_download_artifacts(
    file_path: Optional[str],
    thumbnail_path: Optional[str] = None,
    nfo_path: Optional[str] = None,
    *,
    sidecar_paths: tuple[str, ...] = (),
    keep_media_file: bool = False,
    raise_on_error: bool = False,
) -> None:
    """Remove a download's owned final files and every temporary form VODLoft uses.

    HLS/direct downloads write ``.part`` files, while video remuxing also uses
    ``.rawts`` and ``.rawts.part``. Thumbnail embedding has its own temporary
    output, and sidecar thumbnails are tracked explicitly on MediaDownload.
    Cancellation can happen in any one of those phases, so cleanup must cover all
    owned paths and be safe to repeat when the worker later observes cancellation.
    Strict callers may raise on removal errors instead of recording a successful
    deletion while a file remains on disk.

    A media path ending in the Local Media Profile ``.ext`` marker is unresolved:
    no download attempt has claimed that concrete filesystem name yet. Treat it as
    non-owned so cancellation/delete can never remove an unrelated real ``.ext``
    file while temporary-mode bytes are being staged elsewhere.

    ``keep_media_file`` removes only the temporary forms, for a download that
    no longer owns the media file (or finished HLS bundle) at its path.

    The media file goes last: when a removal fails part of the way, the download still has its file.
    """

    def unlink(path: Path, label: str) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            if raise_on_error:
                raise
            # An in-flight writer can briefly keep a file open on some hosts.
            # The worker calls this helper again after observing cancellation.
            logger.warning("Could not remove %s '%s'", label, path, exc_info=True)

    def remove_folder(directory: Path, label: str) -> None:
        try:
            shutil.rmtree(directory)
        except FileNotFoundError:
            pass
        except OSError:
            if raise_on_error:
                raise
            logger.warning("Could not remove %s '%s'", label, directory, exc_info=True)

    def remove_bundle(directory: Path, marker: Path) -> None:
        if marker.is_file():
            remove_folder(directory, "HLS download assets")

    base_path = Path(file_path) if file_path else None
    # An unresolved ``.ext`` path names no file of this download.
    owns_path = base_path is not None and base_path.suffix != ".ext"
    is_hls = owns_path and base_path.suffix.lower() == ".m3u8"

    if owns_path:
        # A video converted to sound downloads to .rawmedia first.
        for suffix in (
            ".part", ".rawts", ".rawts.part", ".thumbnail.part", ".metadata.part", ".rawmedia", ".rawmedia.part",
        ):
            unlink(Path(file_path + suffix), "canceled download artifact")
        # The folder yt-dlp downloads in.
        remove_folder(Path(file_path + ".ytdlp"), "yt-dlp's download folder")
        if is_hls:
            asset_root = hls_asset_root(base_path)
            remove_bundle(Path(f"{asset_root}.part"), Path(f"{asset_root}.part") / ".vodloft-hls-bundle")

    for sidecar_path, label in (
        (thumbnail_path, "thumbnail"),
        (nfo_path, "NFO"),
        *((path, "sidecar") for path in sidecar_paths),
    ):
        if not sidecar_path:
            continue
        for path in (Path(sidecar_path), Path(sidecar_path + ".part")):
            unlink(path, f"{label} artifact")

    if owns_path and not keep_media_file:
        if is_hls:
            asset_root = hls_asset_root(base_path)
            remove_bundle(asset_root, hls_asset_marker(base_path))
        unlink(base_path, "download")
