"""A download that fetches nothing: a short test file made on the spot, delivered at a steady pace.

VODLoft's demo downloads this way, so that every download shows its progress and ends with a file that plays,
while nothing leaves the Site. A download yt-dlp would make first asks yt-dlp, with ``--simulate``, which format it
would pick: the download then fails as the real one would, and the test file has that format's picture size.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

from . import budget
from .errors import DownloadCanceled
from .ffmpeg import write_test_media
from .hls_bundle import BundleTrack, write_hls_bundle
from .models import CancelCheck, DownloadProgress, DownloadResult, ProgressCallback
from .ytdlp import ytdlp_picked_format

SAMPLE_SECONDS = 30
"""How long a simulated video lasts."""

TRANSFER_SECONDS = 12.0
"""How long a simulated download takes, so its progress can be watched."""

_STEPS = 24

SAMPLE_SIZE = (640, 360)
"""The picture size of a test video when the size of the real one is not known."""

_LARGEST_SAMPLE = (1920, 1080)
"""The largest test picture: a larger one takes long to make and adds nothing to a test."""


def sample_size(width: int | None, height: int | None) -> tuple[int, int]:
    """A test picture of the shape of ``width`` x ``height``, no larger than 1080p, in even numbers of pixels."""
    if not width or not height:
        return SAMPLE_SIZE
    scale = min(1.0, _LARGEST_SAMPLE[0] / max(width, height), _LARGEST_SAMPLE[1] / min(width, height))
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


def _h264_level(size: tuple[int, int]) -> str:
    """The H.264 level that the test picture's size needs, as the CODECS of an HLS playlist give it."""
    pixels = size[0] * size[1]
    return "1e" if pixels <= 414_720 else "1f" if pixels <= 921_600 else "28"


def write_sample(
        dest_path: str, *, extension: str, audio_only: bool, size: tuple[int, int] = SAMPLE_SIZE,
        ffmpeg_path: str = "ffmpeg", should_cancel: Optional[CancelCheck] = None,
) -> None:
    """The test file a simulated download ends with: a video of ``size``, a sound file, or an HLS bundle for
    ``.m3u8``."""
    if extension.lower() != "m3u8":
        write_test_media(
            dest_path, extension=extension, seconds=SAMPLE_SECONDS, video=not audio_only, size=size,
            ffmpeg_path=ffmpeg_path, should_cancel=should_cancel,
        )
        return
    with tempfile.TemporaryDirectory(dir=Path(dest_path).parent, prefix=".sample-") as work:
        video, audio = os.path.join(work, "video.mp4"), os.path.join(work, "audio.m4a")
        write_test_media(video, extension="mp4", seconds=SAMPLE_SECONDS, audio=False, size=size, ffmpeg_path=ffmpeg_path, should_cancel=should_cancel)
        write_test_media(audio, extension="m4a", seconds=SAMPLE_SECONDS, video=False, ffmpeg_path=ffmpeg_path, should_cancel=should_cancel)
        write_hls_bundle(
            dest_path,
            videos=[BundleTrack(Path(video), codecs=f"avc1.6400{_h264_level(size)}", width=size[0], height=size[1])],
            audio=BundleTrack(Path(audio), codecs="mp4a.40.2"),
            ffmpeg_path=ffmpeg_path, should_cancel=should_cancel,
        )


_CACHED_SAMPLES = 64
"""How many test files are kept to be copied, rather than made again for every download."""

_cache_lock = threading.Lock()


def _sample_cache() -> Path:
    return Path(tempfile.gettempdir()) / "vodloft-samples"


def _copy_sample(source: Path, dest_path: str) -> None:
    shutil.copyfile(source, dest_path)
    assets = Path(f"{source}.assets")
    if assets.is_dir():
        shutil.copytree(assets, f"{dest_path}.assets")


def _remove_sample(path: Path) -> None:
    path.unlink(missing_ok=True)
    shutil.rmtree(f"{path}.assets", ignore_errors=True)


def _cached_sample(
        dest_path: str, *, extension: str, audio_only: bool, size: tuple[int, int], ffmpeg_path: str,
        should_cancel: Optional[CancelCheck],
) -> None:
    """The test file at ``dest_path``, copied from one made earlier when there is one. Test files are made one at a
    time, so however many downloads start at once, only one ffmpeg makes one."""
    if not extension.isalnum():
        raise ValueError(f"Not a file extension: {extension!r}")
    cache = _sample_cache()
    cached = cache / f"{'audio' if audio_only else f'{size[0]}x{size[1]}'}.{extension.lower()}"
    with _cache_lock:
        if not cached.is_file():
            cache.mkdir(parents=True, exist_ok=True)
            kept = sorted((path for path in cache.iterdir() if path.is_file()), key=lambda path: path.stat().st_mtime)
            for old in kept[:max(0, len(kept) - _CACHED_SAMPLES + 1)]:
                _remove_sample(old)
            try:
                write_sample(
                    str(cached), extension=extension, audio_only=audio_only, size=size, ffmpeg_path=ffmpeg_path,
                    should_cancel=should_cancel,
                )
            except BaseException:
                _remove_sample(cached)
                raise
        os.utime(cached)
        _copy_sample(cached, dest_path)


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
        ytdlp_command: tuple[str, ...] = (),
        ffmpeg_path: str = "ffmpeg",
        transfer_seconds: float = TRANSFER_SECONDS,
        progress: Optional[ProgressCallback] = None,
        should_cancel: Optional[CancelCheck] = None,
) -> DownloadResult:
    """Make the test file at ``dest_path`` in place of downloading ``url``, reporting its bytes as they would
    arrive over ``transfer_seconds``. With ``ytdlp_command``, the command the real download would run, yt-dlp
    first says which format it would pick, and the progress counts up to that format's size."""
    def ensure_active() -> None:
        if should_cancel and should_cancel():
            raise DownloadCanceled("Download canceled")

    ensure_active()
    picked = ytdlp_picked_format(url, command=ytdlp_command, should_cancel=should_cancel) if ytdlp_command else None
    size = sample_size(picked.width, picked.height) if picked is not None else SAMPLE_SIZE
    staging = f"{dest_path}.simulated"
    shutil.rmtree(f"{staging}.assets", ignore_errors=True)
    try:
        _cached_sample(
            staging, extension=extension, audio_only=audio_only, size=size, ffmpeg_path=ffmpeg_path,
            should_cancel=should_cancel,
        )
        written = _size(staging)
        budget.spend(written)
        total = picked.size if picked is not None and picked.size else written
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
    return DownloadResult(dest_path, written, video=picked.video if picked is not None else None)
