"""A download that fetches nothing: a short test file made on the spot, delivered at a steady pace.

VODLoft's demo downloads this way, so that every download shows its progress and ends with a file that plays,
while nothing leaves the Site.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Optional

from .errors import DownloadCanceled
from .ffmpeg import write_test_media
from .hls_bundle import BundleTrack, write_hls_bundle
from .models import CancelCheck, DownloadProgress, DownloadResult, ProgressCallback

SAMPLE_SECONDS = 30
"""How long a simulated video lasts."""

TRANSFER_SECONDS = 12.0
"""How long a simulated download takes, so its progress can be watched."""

_STEPS = 24


def write_sample(
        dest_path: str, *, extension: str, audio_only: bool, ffmpeg_path: str = "ffmpeg",
        should_cancel: Optional[CancelCheck] = None,
) -> None:
    """The test file a simulated download ends with: a video, a sound file, or an HLS bundle for ``.m3u8``."""
    if extension.lower() != "m3u8":
        write_test_media(
            dest_path, extension=extension, seconds=SAMPLE_SECONDS, video=not audio_only,
            ffmpeg_path=ffmpeg_path, should_cancel=should_cancel,
        )
        return
    with tempfile.TemporaryDirectory(dir=Path(dest_path).parent, prefix=".sample-") as work:
        video, audio = os.path.join(work, "video.mp4"), os.path.join(work, "audio.m4a")
        write_test_media(video, extension="mp4", seconds=SAMPLE_SECONDS, audio=False, ffmpeg_path=ffmpeg_path, should_cancel=should_cancel)
        write_test_media(audio, extension="m4a", seconds=SAMPLE_SECONDS, video=False, ffmpeg_path=ffmpeg_path, should_cancel=should_cancel)
        write_hls_bundle(
            dest_path,
            videos=[BundleTrack(Path(video), codecs="avc1.64001e", width=640, height=360)],
            audio=BundleTrack(Path(audio), codecs="mp4a.40.2"),
            ffmpeg_path=ffmpeg_path, should_cancel=should_cancel,
        )


def _size(path: str) -> int:
    root = Path(f"{path}.assets")
    assets = sum(item.stat().st_size for item in root.rglob("*") if item.is_file()) if root.is_dir() else 0
    return os.path.getsize(path) + assets


def simulate_download(
        url: str,
        dest_path: str,
        *,
        extension: str,
        audio_only: bool,
        ffmpeg_path: str = "ffmpeg",
        transfer_seconds: float = TRANSFER_SECONDS,
        progress: Optional[ProgressCallback] = None,
        should_cancel: Optional[CancelCheck] = None,
) -> DownloadResult:
    """Make the test file at ``dest_path`` in place of downloading ``url``, reporting its bytes as they would
    arrive over ``transfer_seconds``."""
    def ensure_active() -> None:
        if should_cancel and should_cancel():
            raise DownloadCanceled("Download canceled")

    ensure_active()
    staging = f"{dest_path}.simulated"
    shutil.rmtree(f"{staging}.assets", ignore_errors=True)
    try:
        write_sample(staging, extension=extension, audio_only=audio_only, ffmpeg_path=ffmpeg_path, should_cancel=should_cancel)
        total = _size(staging)
        for step in range(1, _STEPS + 1):
            time.sleep(transfer_seconds / _STEPS)
            ensure_active()
            if progress is not None:
                progress(DownloadProgress(bytes_downloaded=total * step // _STEPS, total_bytes=total))
        if os.path.isdir(f"{staging}.assets"):
            shutil.rmtree(f"{dest_path}.assets", ignore_errors=True)
            os.replace(f"{staging}.assets", f"{dest_path}.assets")
        os.replace(staging, dest_path)
    except BaseException:
        Path(staging).unlink(missing_ok=True)
        shutil.rmtree(f"{staging}.assets", ignore_errors=True)
        raise
    return DownloadResult(dest_path, total)
