from __future__ import annotations

import base64
import binascii
import os
import re
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator

from config.config import PROJECT_ROOT
from config.security.passwords import derive_admin_password_client_value, hash_password_scrypt
from config.settings.base import SubmodelBase, get_config_path


_METADATA_REFRESH_INTERVAL_PATTERN = re.compile(r"^(?P<amount>[1-9]\d*)(?P<unit>[smhd])$", re.IGNORECASE)
_METADATA_REFRESH_INTERVAL_UNIT_SECONDS = {
    "s": 1,
    "m": 60,
    "h": 60 * 60,
    "d": 60 * 60 * 24,
}


def _validate_http_url(value: str) -> str:
    value = value.strip()
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise ValueError("Must be a complete http:// or https:// URL") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Must be a complete http:// or https:// URL")
    return value


def _validate_non_empty_path(value):
    if isinstance(value, str) and not value.strip():
        raise ValueError("Path cannot be empty")
    return value


def parse_metadata_refresh_intervals(value: str) -> tuple[int, ...]:
    """Parse increasing comma-separated metadata refresh offsets into seconds."""
    if not isinstance(value, str):
        raise ValueError("Metadata refresh intervals must be a comma-separated string")

    tokens = [token.strip().lower() for token in value.split(",")]
    if not tokens or any(not token for token in tokens):
        raise ValueError(
            "Metadata refresh intervals must be comma-separated values such as 5m,15m,1h"
        )

    offsets: list[int] = []
    for token in tokens:
        match = _METADATA_REFRESH_INTERVAL_PATTERN.fullmatch(token)
        if match is None:
            raise ValueError(
                "Metadata refresh intervals must use positive s, m, h, or d values such as 5m,1h,1d"
            )

        offset = (
            int(match.group("amount"))
            * _METADATA_REFRESH_INTERVAL_UNIT_SECONDS[match.group("unit").lower()]
        )
        if offsets and offset <= offsets[-1]:
            raise ValueError("Metadata refresh intervals must be unique and strictly increasing")
        offsets.append(offset)

    return tuple(offsets)


def normalize_metadata_refresh_intervals(value: str) -> str:
    """Validate and normalize a metadata refresh interval setting."""
    parse_metadata_refresh_intervals(value)
    return ",".join(token.strip().lower() for token in value.split(","))


class OAuthSettings(SubmodelBase):
    issuer: str = Field(..., min_length=1, description="Issuer URL for OAuth authentication")
    audience: str = Field(..., min_length=1, description="Audience URL for OAuth authentication")
    client_id: str = Field(..., min_length=1, description="Client ID for OAuth authentication")
    scope: str = Field(..., min_length=1, description="Scope for OAuth authentication")

    _validate_issuer = field_validator("issuer")(_validate_http_url)
    _validate_audience = field_validator("audience")(_validate_http_url)


class TimeoutSettings(SubmodelBase):
    min_fast_request_ms: int = Field(
        ...,
        ge=0,
        description="Minimum time in milliseconds for a fast request",
    )
    max_fast_requests: int = Field(
        ...,
        ge=1,
        description="Maximum number of fast requests allowed",
    )
    min_slow_request_ms: int = Field(
        ...,
        ge=0,
        description="Milliseconds to wait after max fast requests where made",
    )


def is_generated_key(text: str) -> bool:
    """Whether ``text`` is a generated key: 32 random bytes in URL-safe base64, as Fernet makes them."""
    try:
        return len(base64.urlsafe_b64decode(text.encode("ascii"))) == 32 and len(text) == 44
    except (binascii.Error, UnicodeEncodeError, ValueError):
        return False


class CryptoSettings(SubmodelBase):
    secret_key: Optional[str] = Field(default=None, description="A generated key (32 random bytes in URL-safe base64)")
    secret_key_file: Optional[Path] = Field(default=None, description="Path to a file containing the secret key")
    default_secret_file: Path = Field(..., description="Default path if no explicit key or file is provided", frozen=True)

    _validate_secret_key_file = field_validator(
        "secret_key_file", mode="before"
    )(_validate_non_empty_path)

    @field_validator("secret_key")
    @classmethod
    def _validate_secret_key(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip()
        if not is_generated_key(value):
            raise ValueError(
                "must be a generated key: 32 random bytes in URL-safe base64, such as "
                "python -c \"import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())\" prints. "
                "Text of your own is not accepted"
            )
        return value

    _validate_default_secret_file = field_validator(
        "default_secret_file", mode="before"
    )(_validate_non_empty_path)


class SessionSettings(SubmodelBase):
    ttl_seconds: int = Field(
        ...,
        ge=60,
        description="Time in seconds the session stays valid",
    )


class DailyWireAPISettings(SubmodelBase):
    middleware_api: str = Field(..., min_length=1, description="Middleware API base URL")
    stream_api: str = Field(..., min_length=1, description="Stream API base URL")

    _validate_middleware_api = field_validator("middleware_api")(_validate_http_url)
    _validate_stream_api = field_validator("stream_api")(_validate_http_url)


class MovieMetadataSettings(SubmodelBase):
    """Third-party metadata settings used to enrich movies when first added."""

    tmdb_read_access_token: Optional[SecretStr] = Field(
        default=None,
        description="TMDB API Read Access Token used for one-time movie release-date lookups",
    )
    tmdb_api_base_url: str = Field(
        default="https://api.themoviedb.org/3",
        min_length=1,
        description="TMDB API base URL",
    )
    language: str = Field(default="en-US", min_length=1, description="TMDB metadata language")
    request_timeout_seconds: float = Field(
        default=10.0,
        ge=1,
        description="Timeout for TMDB API requests",
    )
    max_retries: int = Field(
        default=2,
        ge=0,
        le=5,
        description="Maximum retries for transient TMDB API failures",
    )

    _validate_tmdb_api_base_url = field_validator("tmdb_api_base_url")(_validate_http_url)

    @field_validator("tmdb_read_access_token", mode="before")
    @classmethod
    def _normalize_tmdb_token(cls, value):
        if value is None:
            return None
        if isinstance(value, SecretStr):
            return value
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value


class AdminAuthSettings(SubmodelBase):
    password_hash: Optional[str] = None

    # Ephemeral input (never dumped, never repr) – only used to get plaintext password
    password: Optional[str] = Field(
        default=None,
        exclude=True,
        repr=False,
    )

    @property
    def enabled(self) -> bool:
        return self.password_hash is not None

    @field_validator("password", mode="before")
    @classmethod
    def _normalize_password(cls, v: Optional[str]):
        if v is None:
            return None
        if isinstance(v, str) and v.strip().lower() in ["false", "0", ""]:
            return None
        return v

    @model_validator(mode="after")
    def _finalize_password(self):
        # If admin_password_hash already set to a scrypt hash string, keep it
        if self.password_hash and self.password_hash.startswith("scrypt$"):
            pass
        else:
            # Check env-provided precomputed hash
            env_hash = os.environ.get("VL_ADMIN_AUTH__PASSWORD_HASH")
            if isinstance(env_hash, str) and env_hash.startswith("scrypt$"):
                self.password_hash = env_hash
            else:
                # Compute from plaintext sources
                plain = self.password or self._normalize_password(os.environ.get("VL_ADMIN_AUTH__PASSWORD"))
                if plain:
                    client_val = derive_admin_password_client_value(plain)
                    self.password_hash = hash_password_scrypt(client_val)
                    os.environ["VL_ADMIN_AUTH__PASSWORD_HASH"] = str(self.password_hash)
                else:
                    self.password_hash = None

        # scrub plaintext from memory and environment
        self.password = None
        os.environ.pop("VL_ADMIN_AUTH__PASSWORD", None)

        return self


class HealthSettings(SubmodelBase):
    """The health check at /api/health and the optional Prometheus metrics at /api/v1/metrics."""

    metrics_enabled: bool = Field(
        default=False,
        description="Serve Prometheus metrics at /api/v1/metrics, without signing in",
    )
    min_free_disk_mb: int = Field(
        default=1024,
        ge=0,
        description=(
            "The space in MB to keep free on each disk VODLoft downloads to. Below it, the health check warns, "
            "VODLoft says the disk is almost full, and downloads wait until there is room again"
        ),
    )


class YouTubeApiSettings(SubmodelBase):
    """How VODLoft spends the daily quota of an optional YouTube Data API key.

    The key itself is stored by the yt-dlp Source, next to its cookies file.
    Google gives a project 10,000 units a day; the split is VODLoft's own.
    What the checks and search shares leave of the daily total is kept free
    for adding collections, testing the key and manual refreshes.
    """

    daily_quota: int = Field(
        default=10_000,
        ge=1,
        description="Units a day Google gives the key's project",
    )
    checks_quota: int = Field(
        default=7_000,
        ge=0,
        description="Units a day for quick checks and full re-scans",
    )
    search_quota: int = Field(
        default=2_000,
        ge=0,
        description="Units a day for YouTube searches; 0 makes every search use yt-dlp",
    )
    usage_log_enabled: bool = Field(
        default=False,
        description="Keep a log file of every API call and a summary of each day, which survives restarts",
    )
    usage_log_max_lines: int = Field(
        default=100_000,
        ge=100,
        description="Lines the usage log keeps; older lines are removed",
    )

    @model_validator(mode="after")
    def _shares_fit_in_the_daily_quota(self):
        if self.checks_quota + self.search_quota > self.daily_quota:
            raise ValueError("The checks and search shares together cannot be more than the daily quota")
        return self


class SchedulerSettings(SubmodelBase):
    enabled: bool = Field(..., description="Enable the internal APScheduler-based scheduler")
    max_workers: int = Field(
        ...,
        ge=1,
        description="Max concurrent jobs in the thread pool executor",
    )
    stalled_task_timeout_minutes: int = Field(
        ...,
        ge=1,
        description="Cancel tasks and operations that make no progress for this many minutes",
    )
    default_max_retries: int = Field(
        ...,
        ge=0,
        description="Default maximum retries per task if not specified by task or schedule",
    )
    retry_backoff_seconds: float = Field(
        ...,
        ge=0,
        description="Base seconds for exponential backoff between retries",
    )


class RepeatingTaskSettings(SubmodelBase):
    cron_schedule: str = Field(..., min_length=1, description="Cron schedule string for repeating tasks")


class TrackNewEpisodeSchedule(SubmodelBase):
    find_episodes_cron_enabled: bool = Field(
        default=True,
        description="Enable the cron schedule for finding new episodes",
    )
    find_episodes_cron: str = Field(..., min_length=1, description="Cron schedule string for finding new episodes")
    quick_check_cron_enabled: bool = Field(
        default=True,
        description="Enable the quick check for new videos in collections whose Source has quick checks",
    )
    quick_check_cron: str = Field(
        default="*/5 * * * *",
        min_length=1,
        description="Cron schedule that wakes the quick check; the Source decides how often each collection is checked",
    )
    full_rescan_cron_enabled: bool = Field(
        default=True,
        description="Enable the full re-scan of collections whose Source has quick checks",
    )
    full_rescan_cron: str = Field(
        default="0 4 * * *",
        min_length=1,
        description="Cron schedule for the full re-scan of collections whose Source has quick checks",
    )
    metadata_refresh_intervals: str = Field(
        ...,
        min_length=1,
        description="The system schedule: comma-separated offsets after publication for refreshing the metadata of Sites that follow it",
    )
    upcoming_and_live: bool = Field(
        default=True,
        description="Add upcoming and live videos and follow them until they are published, for Sites that follow the system setting",
    )
    pending_upcoming_minutes: int = Field(
        default=60, ge=2, le=24 * 60,
        description="Minutes between lookups of an upcoming episode, for Sites that follow the system setting",
    )
    pending_starting_minutes: int = Field(
        default=2, ge=2, le=60,
        description="Minutes between lookups from 15 minutes before an episode starts until an hour after, for Sites that follow the system setting",
    )
    pending_live_minutes: int = Field(
        default=5, ge=2, le=60,
        description="Minutes between lookups while an episode is live or still being finished, for Sites that follow the system setting",
    )

    @field_validator("metadata_refresh_intervals")
    @classmethod
    def _validate_metadata_refresh_intervals(cls, value: str) -> str:
        return normalize_metadata_refresh_intervals(value)


SITE_REFRESH_OFF = "off"
"""A Site's ``metadata_refresh`` when its items are not looked up again after publication."""


class EpisodeStatusTiming(SubmodelBase):
    published_final_after_minutes: int = Field(
        ...,
        ge=0,
        description="Minutes after publishedAt after which a current published-countdown snapshot is treated as published final",
    )
    dw_processing_max_minutes: int = Field(
        default=60,
        ge=0,
        description="Maximum minutes after publishedAt an episode may remain in the Daily Wire processing signature",
    )


class FilenameRestrictionMode(StrEnum):
    UNRESTRICTED = "unrestricted"
    WINDOWS = "windows"
    RESTRICTED = "restricted"


class FileChanges(StrEnum):
    """What VODLoft may do to a file once it is downloaded. Code asks one of the questions below (``deletes``,
    ``renames``, ``moves``, ``rewrites``), never which mode it is, so each mode's rules are written here once."""
    DOWNLOAD_ONLY = "download_only"
    ALLOW_RETENTION = "allow_retention"
    MODIFY_FILES = "modify_files"

    @property
    def deletes(self) -> bool:
        """Whether VODLoft may delete a downloaded file, and replace one with a better version of it. Without it,
        VODLoft only adds files: its retention, upgrades and re-downloads stop, and a download it forgets keeps its
        files on disk."""
        return self is not FileChanges.DOWNLOAD_ONLY

    @property
    def renames(self) -> bool:
        """Whether VODLoft may give a downloaded file a new name within its folder."""
        return self is not FileChanges.DOWNLOAD_ONLY

    @property
    def moves(self) -> bool:
        """Whether VODLoft may move a downloaded file to another folder, and remove the folders that leaves empty.
        Without it, a new folder only applies to new downloads."""
        return self is FileChanges.MODIFY_FILES

    @property
    def rewrites(self) -> bool:
        """Whether VODLoft may write into a downloaded file: its tags, NFO, artwork and chapters, and a collection's
        artwork and NFOs. Without it, new metadata only applies to new downloads, and every download is made in the
        temporary folder, so its file is written in the download folder once."""
        return self is FileChanges.MODIFY_FILES


class DownloadMode(StrEnum):
    DIRECT = "direct"
    TEMPORARY = "temporary"


class SpeedLimitMode(StrEnum):
    FULL = "full"
    STREAMING = "streaming"
    """Keep downloads to about half of the connection, so streaming still works."""
    CUSTOM = "custom"


class ThumbnailMode(StrEnum):
    NO_THUMBNAIL = "no_thumbnail"
    EMBED = "embed"
    SIDECAR = "sidecar"
    EMBED_AND_SIDECAR = "embed_and_sidecar"


class MetadataMode(StrEnum):
    NO_METADATA = "no_metadata"
    EMBED = "embed"
    NFO = "nfo"
    EMBED_AND_NFO = "embed_and_nfo"


class CollectionArtworkFallbackFormat(StrEnum):
    JPG = "jpg"
    PNG = "png"


class DownloadSettings(SubmodelBase):
    verify_downloads_cron_enabled: bool = Field(
        default=True,
        description="Enable the cron schedule for verifying downloads",
    )
    verify_downloads_cron: str = Field(
        default="0 */2 * * *",
        min_length=1,
        description="Cron schedule for verifying downloads",
    )
    max_concurrent_downloads: int = Field(
        default=5,
        ge=1,
        description="Maximum number of concurrent downloads",
    )
    max_download_attempts: int = Field(
        default=3,
        ge=1,
        description="Maximum number of download attempts",
    )
    episode_download_delay_minutes: int = Field(
        default=10,
        ge=0,
        description=(
            "Delay in minutes after episode publication before a delayed download may start (unless explicitly bypassed)"
        ),
    )
    daily_download_limit: int = Field(
        default=0,
        ge=0,
        le=10000,
        description="Automatic downloads a Site may start in 24 hours; 0 for no limit. Downloads started by hand don't count",
    )
    ensure_safe_delay: bool = Field(
        default=False,
        description=(
            "For post-publication download safety checks, prefer a trusted final-publication timestamp and otherwise use VODLoft's first recorded final observation"
        ),
    )
    download_timeout_seconds: int = Field(
        default=600,
        ge=1,
        description="Timeout in seconds for each download",
    )
    download_root: Path = Field(
        default=PROJECT_ROOT / "downloads",
        description="Directory on disk that the '/downloads/' prefix of output templates maps to",
    )
    download_mode: DownloadMode = Field(
        default=DownloadMode.TEMPORARY,
        description="Whether downloads are written directly to their destination or staged in a temporary directory first",
    )
    file_changes: FileChanges = Field(
        default=FileChanges.MODIFY_FILES,
        description="What VODLoft may do to a file once it is downloaded. Download only: never change or delete it, "
                    "for a download folder where VODLoft may add files and nothing else. Allow retention: delete it "
                    "and replace it with a better version, and rename it within its folder, but never move or "
                    "rewrite it. Modify files: everything",
    )
    thumbnail_mode: ThumbnailMode = Field(
        default=ThumbnailMode.EMBED,
        description="Whether downloaded media embeds its thumbnail, writes a sidecar image, does both, or stores no thumbnail",
    )
    metadata_mode: MetadataMode = Field(
        default=MetadataMode.EMBED,
        description="Whether downloaded media embeds metadata, writes an NFO sidecar, does both, or stores no metadata",
    )
    download_collection_assets: bool = Field(
        default=True,
        description="Download shared collection artwork to the inferred collection directory; Local Media Profiles can override this default",
    )
    collection_artwork_fallback_format: CollectionArtworkFallbackFormat = Field(
        default=CollectionArtworkFallbackFormat.JPG,
        description="Format used when upstream collection artwork is neither JPEG nor PNG",
    )
    temporary_download_root: Path = Field(
        default_factory=lambda: Path(tempfile.gettempdir()) / "vodloft-downloads",
        description="Directory used to stage complete downloads before publishing them to the download root",
    )
    stream_cache_root: Path = Field(
        default_factory=lambda data: data["download_root"] / ".vodloft-stream-cache",
        description="Directory of the Stream Video Cache: video VODLoft prepares while streaming episodes to apps",
    )
    quick_download_root: Path = Field(
        default_factory=lambda data: data["download_root"] / ".vodloft-quick-downloads",
        description="Directory where quick downloads are prepared and kept until they are fetched. "
                    "Inside the download root by default, so ready files survive a container update",
    )
    thumbnail_root: Path = Field(
        default_factory=lambda: get_config_path().parent / "thumbnails",
        description="Directory where VODLoft keeps the thumbnails it makes itself, such as a video's first frame "
                    "when the video has no thumbnail of its own. Next to the config file by default",
    )
    lock_root: Path = Field(
        default_factory=lambda: get_config_path().parent / "locks",
        description="Directory where VODLoft keeps the lock files that stop two tasks from changing the same "
                    "collection artwork or episode numbering at once. Next to the config file by default, "
                    "so the lock files stay out of the download library",
    )
    stream_cache_retention_seconds: int = Field(
        default=7 * 24 * 60 * 60,
        ge=1,
        description="Seconds a Stream Video Cache file remains valid since it was last served",
    )
    filename_restriction_mode: FilenameRestrictionMode = Field(
        default=FilenameRestrictionMode.WINDOWS,
        description="Filename compatibility mode new Local Media Profiles and quick downloads start with: minimal "
                    "restrictions, Windows-compatible, or restricted ASCII",
    )
    remux_video_to_mp4: bool = Field(
        default=True,
        description="Repackage downloaded HLS video into an .mp4 file instead of leaving it as raw .ts. "
                    "This is a fast, lossless container change (no re-encoding) and requires ffmpeg to be "
                    "installed and on PATH.",
    )
    ffmpeg_path: str = Field(
        default="ffmpeg",
        min_length=1,
        description="Path to the ffmpeg binary used for remuxing video to mp4",
    )
    speed_limit_mode: SpeedLimitMode = Field(
        default=SpeedLimitMode.STREAMING,
        description="Full speed, leave room for streaming (about half of the connection), or a custom limit",
    )
    speed_limit_mbps: float = Field(
        default=5.0,
        gt=0,
        le=10_000,
        description="The custom speed limit in MB/s, shared by every download at the same time",
    )
    pause_at_night: bool = Field(default=False, description="Hold downloads between the pause start and end")
    pause_start: str = Field(default="01:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="When downloads pause")
    pause_end: str = Field(default="07:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="When downloads start again")

    @property
    def system_download_mode(self) -> DownloadMode:
        """How a download is made where its Local Media Profile follows the system: always in the temporary folder
        when VODLoft may not write into downloaded files, as yt-dlp and ffmpeg change a file in its folder while they make
        it."""
        return self.download_mode if self.file_changes.rewrites else DownloadMode.TEMPORARY

    @property
    def stream_cache_folder(self) -> Path:
        """Where the Stream Video Cache is. Where VODLoft may not delete downloaded files, it is in the system's
        temporary folder (inside the container), where VODLoft may delete what it no longer needs: a cache must never
        grow without end in a download folder where VODLoft deletes nothing. The hidden ``.vodloft-`` name lets the
        folder go again once it is no longer used (``backend.services.retired_folders``)."""
        if not self.file_changes.deletes:
            return Path(tempfile.gettempdir()) / ".vodloft-stream-cache"
        return self.stream_cache_root

    @property
    def quick_download_folder(self) -> Path:
        """Where quick downloads are prepared and kept: in the system's temporary folder where VODLoft may not
        delete downloaded files (see ``stream_cache_folder``)."""
        if not self.file_changes.deletes:
            return Path(tempfile.gettempdir()) / ".vodloft-quick-downloads"
        return self.quick_download_root

    _validate_download_root = field_validator(
        "download_root", mode="before"
    )(_validate_non_empty_path)
    _validate_temporary_download_root = field_validator(
        "temporary_download_root", mode="before"
    )(_validate_non_empty_path)
    _validate_stream_cache_root = field_validator(
        "stream_cache_root", mode="before"
    )(_validate_non_empty_path)
    _validate_quick_download_root = field_validator(
        "quick_download_root", mode="before"
    )(_validate_non_empty_path)
    _validate_thumbnail_root = field_validator(
        "thumbnail_root", mode="before"
    )(_validate_non_empty_path)
    _validate_lock_root = field_validator(
        "lock_root", mode="before"
    )(_validate_non_empty_path)


class QuickDownloadKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"


class QuickDownloadQuality(StrEnum):
    BEST = "best"
    P2160 = "2160p"
    P1440 = "1440p"
    P1080 = "1080p"
    P720 = "720p"
    P480 = "480p"


class QuickDownloadContainer(StrEnum):
    MP4 = "mp4"
    MKV = "mkv"


class QuickDownloadCodec(StrEnum):
    AUTO = "auto"
    H264 = "h264"
    H265 = "h265"
    VP9 = "vp9"
    AV1 = "av1"


class QuickDownloadAudioFormat(StrEnum):
    M4A = "m4a"
    MP3 = "mp3"


QUICK_DOWNLOAD_MP3_BITRATES = (320, 192, 128)


class QuickDownloadSettings(SubmodelBase):
    default_kind: QuickDownloadKind = Field(default=QuickDownloadKind.VIDEO, description="Video or audio, as the Quick download page first suggests")
    default_quality: QuickDownloadQuality = Field(default=QuickDownloadQuality.P1080, description="The video quality the Quick download page recommends")
    default_container: QuickDownloadContainer = Field(default=QuickDownloadContainer.MP4, description="MP4 or MKV for quick download videos")
    default_codec: QuickDownloadCodec = Field(default=QuickDownloadCodec.AUTO, description="The video codec quick downloads prefer; auto leaves it to the Source")
    default_audio_format: QuickDownloadAudioFormat = Field(default=QuickDownloadAudioFormat.M4A, description="M4A or MP3 for quick download audio")
    default_mp3_bitrate: int = Field(default=192, description="MP3 bitrate in kbps: 320, 192 or 128")
    embed_metadata: bool = Field(default=True, description="Embed title, description, author and date in quick download files")
    embed_artwork: bool = Field(default=True, description="Embed cover art in quick download files")
    keep_downloaded_minutes: int = Field(
        default=10,
        ge=0,
        description="Minutes a quick download file stays after every byte has been sent, so a failed save can be retried; 0 deletes it at the last byte",
    )
    keep_unclaimed_hours: int = Field(
        default=24,
        ge=1,
        description="Hours a ready quick download file waits for someone to download it before it is deleted",
    )
    keep_free_gigabytes: float = Field(
        default=5,
        ge=0,
        description="Space to keep free in the temporary folder; a quick download that would leave less does not start",
    )

    keep_history: bool = Field(default=True, description="Remember finished quick downloads in a history list")
    history_retention_days: int = Field(default=90, ge=1, description="Days a quick download stays in the history")
    max_quality: QuickDownloadQuality = Field(
        default=QuickDownloadQuality.BEST,
        description="Rule: the highest video quality anyone may choose; best is no limit. For yt-dlp, Best is held to it",
    )
    allow_mp4: bool = Field(default=True, description="Rule: MP4 video may be chosen")
    allow_mkv: bool = Field(default=True, description="Rule: MKV video may be chosen")
    allow_m4a: bool = Field(default=True, description="Rule: M4A audio may be chosen")
    allow_mp3: bool = Field(default=True, description="Rule: MP3 audio may be chosen")
    fixed_codec: QuickDownloadCodec = Field(
        default=QuickDownloadCodec.AUTO,
        description="Rule: only video in this codec, for Sources that list their codecs; auto is no rule",
    )
    max_file_gigabytes: float = Field(default=0, ge=0, description="Rule: the largest file allowed; 0 is no limit")
    max_duration_minutes: int = Field(default=0, ge=0, description="Rule: the longest video allowed; 0 is no limit")
    allowed_sites: str = Field(
        default="",
        description="Rule: comma-separated keys of the Sites quick download may use",
    )
    blocked_sites: str = Field(
        default="",
        description="Rule: comma-separated keys of the Sites quick download may not use",
    )
    other_sites: bool = Field(
        default=True,
        description="Rule: quick download may use the Sites in neither list, such as one added later",
    )
    lock_to_defaults: bool = Field(default=False, description="Rule: every quick download uses the defaults")

    @field_validator("default_mp3_bitrate")
    @classmethod
    def _known_mp3_bitrate(cls, value: int) -> int:
        if value not in QUICK_DOWNLOAD_MP3_BITRATES:
            raise ValueError("MP3 bitrate must be 320, 192 or 128 kbps")
        return value


class LogFileSettings(SubmodelBase):
    """A copy of VODLoft's log in ``logs/vodloft.log`` next to config.yml, at the application log level.

    The file starts over in a new part once it reaches ``max_megabytes``, and
    the oldest of the ``kept_files`` earlier parts is removed.
    """

    enabled: bool = Field(default=False, description="Write the log to logs/vodloft.log next to config.yml")
    max_megabytes: int = Field(default=10, ge=1, description="Size at which the log file starts over in a new part")
    kept_files: int = Field(default=5, ge=1, description="Earlier parts of the log file that are kept")


class CollectionHealthSettings(SubmodelBase):
    """The collection health check, which makes sure every collection is healthy and sets right what drifted."""

    check_cron_enabled: bool = Field(
        default=True,
        description="Enable the cron schedule for the collection health check",
    )
    check_cron: str = Field(
        default="0 4 * * *",
        min_length=1,
        description="Cron schedule for the collection health check",
    )


class FileWatcherSettings(SubmodelBase):
    enabled: bool = Field(..., description="Enable the file watcher that keeps downloaded episode files in sync with the database")
    scan_cron_enabled: bool = Field(
        default=True,
        description="Enable the cron schedule for the periodic file watcher scan",
    )
    scan_cron: str = Field(..., min_length=1, description="Cron schedule for the periodic file watcher scan")
    verify_file_size: bool = Field(..., description="Flag a download as corrupted when its file is empty or smaller than the size recorded when it finished downloading")
