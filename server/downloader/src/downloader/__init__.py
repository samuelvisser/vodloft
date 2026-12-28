"""Standalone media download planning, coordination, assets and publication.

The package has no dependency on VODLoft's ORM, API response models, settings,
Task Manager, or frontend. Callers prepare immutable plans and consume lifecycle
snapshots; filesystem ownership and optional download behavior live here.
"""

from .downloader import download_file, download_hls, measure_rendition, probe
from .errors import (
    DownloadCanceled,
    DownloadError,
    EncryptedMediaError,
    UnplayableFormatsError,
    FileTooLargeError,
    AccessRequiredError,
    FfmpegNotFoundError,
    MediaLiveError,
    MediaUnavailableError,
    ThrottledError,
)
from .ffmpeg import convert_video_to_m4a, embed_metadata, embed_thumbnail, ffmpeg_available, media_chapters, media_duration, remux_to_mp4
from .hls_bundle import (
    download_hls_bundle,
    hls_asset_marker,
    hls_asset_root,
    missing_hls_bundle_files,
)
from .models import (
    DownloadProgress,
    DownloadResult,
    MediaInfo,
    MediaKind,
    VideoRendition,
)

__version__ = "0.9.1"

__all__ = [
    "measure_rendition",
    "probe",
    "download_hls",
    "download_file",
    "download_hls_bundle",
    "hls_asset_root",
    "hls_asset_marker",
    "missing_hls_bundle_files",
    "remux_to_mp4",
    "convert_video_to_m4a",
    "embed_thumbnail",
    "embed_metadata",
    "ffmpeg_available",
    "media_duration",
    "media_chapters",
    "MediaInfo",
    "MediaKind",
    "VideoRendition",
    "DownloadProgress",
    "DownloadResult",
    "DownloadError",
    "MediaUnavailableError",
    "MediaLiveError",
    "EncryptedMediaError",
    "UnplayableFormatsError",
    "FileTooLargeError",
    "AccessRequiredError",
    "ThrottledError",
    "DownloadCanceled",
    "FfmpegNotFoundError",
    "__version__",
]

from .plan import DownloadPlan, ResolvedDownloadSource, SidecarSpec, build_download_plan
from .lifecycle import DownloadTracker, DownloadSnapshot
from .coordinator import DownloadExecution, execute_download_plan

__all__ += ["DownloadPlan", "ResolvedDownloadSource", "SidecarSpec", "build_download_plan",
            "DownloadTracker", "DownloadSnapshot", "DownloadExecution", "execute_download_plan"]
