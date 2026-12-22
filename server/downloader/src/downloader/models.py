from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, NamedTuple, Optional


class MediaKind(str, Enum):
    """What a probed URL turned out to point at."""

    HLS_MASTER = "hls_master"      # master playlist with one or more renditions
    HLS_MEDIA = "hls_media"        # a single media (rendition) playlist
    DIRECT_FILE = "direct_file"    # a regular downloadable file (e.g. audio .m4a)


@dataclass(frozen=True)
class VideoRendition:
    """One selectable quality variant of an HLS master playlist."""

    url: str
    width: Optional[int]
    height: Optional[int]
    bandwidth: Optional[int]
    codecs: Optional[str]

    @property
    def resolution(self) -> Optional[str]:
        if self.width is None or self.height is None:
            return None
        return f"{self.width}x{self.height}"


@dataclass(frozen=True)
class SubtitleRendition:
    """A separate subtitle rendition advertised by an HLS master playlist."""
    url: str
    language: str
    name: str
    forced: bool = False
    sdh: bool = False

    @property
    def target_suffix(self) -> str:
        qualifier = ".forced" if self.forced else ".sdh" if self.sdh else ""
        return f".{self.language}{qualifier}.srt"


@dataclass(frozen=True)
class MediaInfo:
    """Result of probing a media URL."""

    url: str
    kind: MediaKind
    # Present for HLS_MASTER, ordered as listed in the playlist
    renditions: tuple[VideoRendition, ...] = ()
    subtitles: tuple[SubtitleRendition, ...] = ()
    # Present for DIRECT_FILE when the server reports them
    content_type: Optional[str] = None
    content_length: Optional[int] = None

    @property
    def suggested_extension(self) -> str:
        """File extension (without dot) a download of this media will produce."""
        if self.kind in (MediaKind.HLS_MASTER, MediaKind.HLS_MEDIA):
            return "ts"
        return _extension_for_direct_file(self.url, self.content_type)


@dataclass
class DownloadProgress:
    """Progress snapshot passed to the progress callback."""

    bytes_downloaded: int
    total_bytes: Optional[int] = None       # known for direct files, estimated late for HLS
    segments_done: Optional[int] = None     # HLS only
    segments_total: Optional[int] = None    # HLS only

    @property
    def fraction(self) -> Optional[float]:
        """Completed fraction in [0, 1], when it can be determined."""
        if self.segments_total:
            return min(1.0, (self.segments_done or 0) / self.segments_total)
        if self.total_bytes:
            return min(1.0, self.bytes_downloaded / self.total_bytes)
        return None


class WrittenSubtitle(NamedTuple):
    """A subtitle a download wrote as SRT next to the media."""
    language: str
    path: str
    auto_generated: bool = False
    webvtt_path: str | None = None
    """The same subtitle as WebVTT, written for an HLS bundle."""


class VideoStream(NamedTuple):
    """The video stream a download kept, as yt-dlp reported it."""
    height: int
    """The smaller side in pixels, so a portrait 1080p video is 1080."""
    codec: str
    """``h264``, ``h265``, ``vp9``, ``av1`` or another codec's name."""


class SponsorSegment(NamedTuple):
    """A SponsorBlock segment of the video as it was published, and what the download did with it."""
    category: str
    start: float
    end: float
    action: str
    """``chapter`` or ``cut``."""


class CutChapter(NamedTuple):
    """A chapter of the video as it was published that the download cut out, because its title matched."""
    title: str
    start: float
    end: float


class Chapter(NamedTuple):
    """A named stretch of the downloaded media, in seconds from its start."""
    title: str
    start: float
    end: float


@dataclass(frozen=True)
class DownloadResult:
    """Outcome of a completed download."""

    path: str
    bytes_downloaded: int
    segments_downloaded: Optional[int] = None
    subtitles: tuple[WrittenSubtitle, ...] = ()
    """Each subtitle the download wrote alongside the media, in order of preference."""
    sponsorblock: tuple[SponsorSegment, ...] | None = None
    """The SponsorBlock segments found, when the download asked SponsorBlock."""
    video: VideoStream | None = None
    """The video stream kept, when the downloader knows it."""
    cut_chapters: tuple[CutChapter, ...] | None = None
    """The chapters cut out by their title, when the download was asked to cut any."""
    chapters: tuple[Chapter, ...] | None = None
    """The chapters an HLS bundle holds in its master playlist, as yt-dlp found them after any cuts. A single file
    holds its own, which ``media_chapters`` reads."""
    site_chapters: tuple[Chapter, ...] | None = None
    """The video's chapters as its Site published them, before any cut, when yt-dlp said."""
    info_json: str | None = None
    """The video's info file yt-dlp wrote, when the download asked for one."""
    separate_audio: str | None = None
    """The sound yt-dlp kept as a file of its own beside the video, when it could not merge them."""


# Called periodically during a download with a progress snapshot.
ProgressCallback = Callable[[DownloadProgress], None]
# Checked periodically; returning True aborts the download with DownloadCanceled.
CancelCheck = Callable[[], bool]


_CONTENT_TYPE_EXTENSIONS = {
    "audio/m4a": "m4a",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/mpeg": "mp3",
    "audio/aac": "aac",
    "video/mp4": "mp4",
    "video/mp2t": "ts",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


def _extension_for_direct_file(url: str, content_type: Optional[str]) -> str:
    if content_type:
        normalized = content_type.split(";")[0].strip().lower()
        if normalized in _CONTENT_TYPE_EXTENSIONS:
            return _CONTENT_TYPE_EXTENSIONS[normalized]

    # Fall back to the URL path's own extension
    from urllib.parse import urlparse

    path = urlparse(url).path
    if "." in path.rsplit("/", 1)[-1]:
        ext = path.rsplit(".", 1)[-1].lower()
        if 1 <= len(ext) <= 4:
            return ext
    return "bin"
