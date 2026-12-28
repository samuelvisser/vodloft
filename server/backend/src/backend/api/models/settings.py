from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator, model_validator
from pydantic.alias_generators import to_camel
from pydantic_core import PydanticCustomError

from backend.api.models.base import RequestBase, ResponseBase
from config.settings.site_settings import PENDING_MINIMUM_MINUTES
from downloader.storage import FilesystemStorageKind
from config.settings.cron_validation import (
    CronExpressionError,
    WorkerCronExpressionError,
    validate_cron_expression,
    worker_cron_specs,
    worker_cron_validation_errors,
)
from config.settings.settings import AppSettings
from config.settings.site_settings import DownloadProfileDefaults, SiteSettingValues
from config.settings.submodels import (
    DownloadMode,
    FileChanges,
    SpeedLimitMode,
    FilenameRestrictionMode,
    MetadataMode,
    QUICK_DOWNLOAD_MP3_BITRATES,
    QuickDownloadAudioFormat,
    QuickDownloadCodec,
    QuickDownloadContainer,
    QuickDownloadKind,
    QuickDownloadQuality,
    CollectionArtworkFallbackFormat,
    ThumbnailMode,
    normalize_metadata_refresh_intervals,
)


SettingFieldPath = Literal[
    "logLevel",
    "logFile.enabled",
    "logFile.maxMegabytes",
    "logFile.keptFiles",
    "timezone",
    "crypto.secretKeyFile",
    "crypto.defaultSecretFile",
    "loginSession.ttlSeconds",
    "dwApi.middlewareApi",
    "dwApi.streamApi",
    "movieMetadata.tmdbReadAccessToken",
    "movieMetadata.tmdbApiBaseUrl",
    "movieMetadata.language",
    "movieMetadata.requestTimeoutSeconds",
    "movieMetadata.maxRetries",
    "dwOauth.issuer",
    "dwOauth.audience",
    "dwOauth.clientId",
    "dwOauth.scope",
    "dwTimeout.minFastRequestMs",
    "dwTimeout.maxFastRequests",
    "dwTimeout.minSlowRequestMs",
    "scheduler.enabled",
    "scheduler.maxWorkers",
    "scheduler.stalledTaskTimeoutMinutes",
    "scheduler.defaultMaxRetries",
    "scheduler.retryBackoffSeconds",
    "newEpisodeSchedule.findEpisodesCronEnabled",
    "newEpisodeSchedule.findEpisodesCron",
    "newEpisodeSchedule.quickCheckCronEnabled",
    "newEpisodeSchedule.quickCheckCron",
    "newEpisodeSchedule.fullRescanCronEnabled",
    "newEpisodeSchedule.fullRescanCron",
    "newEpisodeSchedule.metadataRefreshIntervals",
    "newEpisodeSchedule.upcomingAndLive",
    "newEpisodeSchedule.pendingUpcomingMinutes",
    "newEpisodeSchedule.pendingStartingMinutes",
    "newEpisodeSchedule.pendingLiveMinutes",
    "siteSettings",
    "downloadProfileDefaults.upgradeCheck",
    "downloadProfileDefaults.upgradeAfterDays",
    "downloadProfileDefaults.upgradeRepeat",
    "downloadProfileDefaults.upgradeImprovements",
    "downloadProfileDefaults.upgradeLengthMinutes",
    "downloadProfileDefaults.autoSubtitles",
    "episodeStatusTiming.publishedFinalAfterMinutes",
    "episodeStatusTiming.dwProcessingMaxMinutes",
    "downloadSettings.verifyDownloadsCronEnabled",
    "downloadSettings.verifyDownloadsCron",
    "downloadSettings.maxConcurrentDownloads",
    "downloadSettings.maxDownloadAttempts",
    "downloadSettings.episodeDownloadDelayMinutes",
    "downloadSettings.dailyDownloadLimit",
    "downloadSettings.ensureSafeDelay",
    "downloadSettings.downloadTimeoutSeconds",
    "downloadSettings.downloadRoot",
    "downloadSettings.downloadMode",
    "downloadSettings.fileChanges",
    "downloadSettings.thumbnailMode",
    "downloadSettings.metadataMode",
    "downloadSettings.downloadCollectionAssets",
    "downloadSettings.collectionArtworkFallbackFormat",
    "downloadSettings.temporaryDownloadRoot",
    "downloadSettings.streamCacheRoot",
    "downloadSettings.quickDownloadRoot",
    "downloadSettings.thumbnailRoot",
    "downloadSettings.lockRoot",
    "downloadSettings.streamCacheRetentionSeconds",
    "downloadSettings.filenameRestrictionMode",
    "downloadSettings.remuxVideoToMp4",
    "downloadSettings.ffmpegPath",
    "downloadSettings.speedLimitMode",
    "downloadSettings.speedLimitMbps",
    "downloadSettings.pauseAtNight",
    "downloadSettings.pauseStart",
    "downloadSettings.pauseEnd",
    "youtubeApi.dailyQuota",
    "youtubeApi.checksQuota",
    "youtubeApi.searchQuota",
    "youtubeApi.usageLogEnabled",
    "youtubeApi.usageLogMaxLines",
    "fileWatcher.enabled",
    "fileWatcher.scanCronEnabled",
    "fileWatcher.scanCron",
    "fileWatcher.verifyFileSize",
    "collectionHealth.checkCronEnabled",
    "collectionHealth.checkCron",
    "quickDownload.defaultKind",
    "quickDownload.defaultQuality",
    "quickDownload.defaultContainer",
    "quickDownload.defaultCodec",
    "quickDownload.defaultAudioFormat",
    "quickDownload.defaultMp3Bitrate",
    "quickDownload.embedMetadata",
    "quickDownload.embedArtwork",
    "quickDownload.titlesFromDescription",
    "quickDownload.keepDownloadedMinutes",
    "quickDownload.keepUnclaimedHours",
    "quickDownload.keepFreeGigabytes",
    "quickDownload.keepHistory",
    "quickDownload.historyRetentionDays",
    "quickDownload.maxQuality",
    "quickDownload.allowMp4",
    "quickDownload.allowMkv",
    "quickDownload.allowM4a",
    "quickDownload.allowMp3",
    "quickDownload.fixedCodec",
    "quickDownload.maxFileGigabytes",
    "quickDownload.maxDurationMinutes",
    "quickDownload.allowedSites",
    "quickDownload.blockedSites",
    "quickDownload.otherSites",
    "quickDownload.lockToDefaults",
    "quickDownload.allowCollections",
    "quickDownload.maxCollectionVideos",
]

UI_SETTING_PATHS: tuple[SettingFieldPath, ...] = (
    "logLevel",
    "logFile.enabled",
    "logFile.maxMegabytes",
    "logFile.keptFiles",
    "timezone",
    "crypto.secretKeyFile",
    "crypto.defaultSecretFile",
    "loginSession.ttlSeconds",
    "dwApi.middlewareApi",
    "dwApi.streamApi",
    "movieMetadata.tmdbReadAccessToken",
    "movieMetadata.tmdbApiBaseUrl",
    "movieMetadata.language",
    "movieMetadata.requestTimeoutSeconds",
    "movieMetadata.maxRetries",
    "dwOauth.issuer",
    "dwOauth.audience",
    "dwOauth.clientId",
    "dwOauth.scope",
    "dwTimeout.minFastRequestMs",
    "dwTimeout.maxFastRequests",
    "dwTimeout.minSlowRequestMs",
    "scheduler.enabled",
    "scheduler.maxWorkers",
    "scheduler.stalledTaskTimeoutMinutes",
    "scheduler.defaultMaxRetries",
    "scheduler.retryBackoffSeconds",
    "newEpisodeSchedule.findEpisodesCronEnabled",
    "newEpisodeSchedule.findEpisodesCron",
    "newEpisodeSchedule.quickCheckCronEnabled",
    "newEpisodeSchedule.quickCheckCron",
    "newEpisodeSchedule.fullRescanCronEnabled",
    "newEpisodeSchedule.fullRescanCron",
    "newEpisodeSchedule.metadataRefreshIntervals",
    "newEpisodeSchedule.upcomingAndLive",
    "newEpisodeSchedule.pendingUpcomingMinutes",
    "newEpisodeSchedule.pendingStartingMinutes",
    "newEpisodeSchedule.pendingLiveMinutes",
    "siteSettings",
    "downloadProfileDefaults.upgradeCheck",
    "downloadProfileDefaults.upgradeAfterDays",
    "downloadProfileDefaults.upgradeRepeat",
    "downloadProfileDefaults.upgradeImprovements",
    "downloadProfileDefaults.upgradeLengthMinutes",
    "downloadProfileDefaults.autoSubtitles",
    "episodeStatusTiming.publishedFinalAfterMinutes",
    "episodeStatusTiming.dwProcessingMaxMinutes",
    "downloadSettings.verifyDownloadsCronEnabled",
    "downloadSettings.verifyDownloadsCron",
    "downloadSettings.maxConcurrentDownloads",
    "downloadSettings.maxDownloadAttempts",
    "downloadSettings.episodeDownloadDelayMinutes",
    "downloadSettings.dailyDownloadLimit",
    "downloadSettings.ensureSafeDelay",
    "downloadSettings.downloadTimeoutSeconds",
    "downloadSettings.downloadRoot",
    "downloadSettings.downloadMode",
    "downloadSettings.fileChanges",
    "downloadSettings.thumbnailMode",
    "downloadSettings.metadataMode",
    "downloadSettings.downloadCollectionAssets",
    "downloadSettings.temporaryDownloadRoot",
    "downloadSettings.streamCacheRoot",
    "downloadSettings.quickDownloadRoot",
    "downloadSettings.thumbnailRoot",
    "downloadSettings.lockRoot",
    "downloadSettings.streamCacheRetentionSeconds",
    "downloadSettings.filenameRestrictionMode",
    "downloadSettings.remuxVideoToMp4",
    "downloadSettings.ffmpegPath",
    "downloadSettings.speedLimitMode",
    "downloadSettings.speedLimitMbps",
    "downloadSettings.pauseAtNight",
    "downloadSettings.pauseStart",
    "downloadSettings.pauseEnd",
    "youtubeApi.dailyQuota",
    "youtubeApi.checksQuota",
    "youtubeApi.searchQuota",
    "youtubeApi.usageLogEnabled",
    "youtubeApi.usageLogMaxLines",
    "fileWatcher.enabled",
    "fileWatcher.scanCronEnabled",
    "fileWatcher.scanCron",
    "fileWatcher.verifyFileSize",
    "collectionHealth.checkCronEnabled",
    "collectionHealth.checkCron",
    "quickDownload.defaultKind",
    "quickDownload.defaultQuality",
    "quickDownload.defaultContainer",
    "quickDownload.defaultCodec",
    "quickDownload.defaultAudioFormat",
    "quickDownload.defaultMp3Bitrate",
    "quickDownload.embedMetadata",
    "quickDownload.embedArtwork",
    "quickDownload.titlesFromDescription",
    "quickDownload.keepDownloadedMinutes",
    "quickDownload.keepUnclaimedHours",
    "quickDownload.keepFreeGigabytes",
    "quickDownload.keepHistory",
    "quickDownload.historyRetentionDays",
    "quickDownload.maxQuality",
    "quickDownload.allowMp4",
    "quickDownload.allowMkv",
    "quickDownload.allowM4a",
    "quickDownload.allowMp3",
    "quickDownload.fixedCodec",
    "quickDownload.maxFileGigabytes",
    "quickDownload.maxDurationMinutes",
    "quickDownload.allowedSites",
    "quickDownload.blockedSites",
    "quickDownload.otherSites",
    "quickDownload.lockToDefaults",
    "quickDownload.allowCollections",
    "quickDownload.maxCollectionVideos",
)


class _SettingsValueModel(BaseModel):
    """Strict, camelCase API model for settings that may be changed in the UI."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
        extra="forbid",
        str_strip_whitespace=True,
    )


def _validate_http_url(value: str) -> str:
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise ValueError("Enter a complete http:// or https:// URL") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Enter a complete http:// or https:// URL")
    return value


def _validate_non_empty_path(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        raise ValueError("Path cannot be empty")
    return value


def _api_setting_path(path: tuple[str, ...]) -> str:
    return ".".join(to_camel(segment) for segment in path)


class CryptoFileSettingsValue(_SettingsValueModel):
    """Safe crypto settings; literal secret material is deliberately excluded."""

    secret_key_file: Path | None = None
    default_secret_file: Path

    _validate_secret_key_file = field_validator(
        "secret_key_file", mode="before"
    )(_validate_non_empty_path)
    _validate_default_secret_file = field_validator(
        "default_secret_file", mode="before"
    )(_validate_non_empty_path)


class SessionSettingsValue(_SettingsValueModel):
    ttl_seconds: int = Field(ge=60)


class DailyWireAPISettingsValue(_SettingsValueModel):
    middleware_api: str = Field(min_length=1)
    stream_api: str = Field(min_length=1)

    _validate_middleware_api = field_validator("middleware_api")(_validate_http_url)
    _validate_stream_api = field_validator("stream_api")(_validate_http_url)


class MovieMetadataSettingsValue(_SettingsValueModel):
    """TMDB settings with the token represented as a write-only replacement value."""

    tmdb_read_access_token: str = ""
    tmdb_read_access_token_configured: bool = False
    tmdb_api_base_url: str = Field(min_length=1)
    language: str = Field(min_length=1)
    request_timeout_seconds: float = Field(ge=1)
    max_retries: int = Field(ge=0, le=5)

    _validate_tmdb_api_base_url = field_validator("tmdb_api_base_url")(_validate_http_url)


class OAuthSettingsValue(_SettingsValueModel):
    issuer: str = Field(min_length=1)
    audience: str = Field(min_length=1)
    client_id: str = Field(min_length=1)
    scope: str = Field(min_length=1)

    _validate_issuer = field_validator("issuer")(_validate_http_url)
    _validate_audience = field_validator("audience")(_validate_http_url)


class TimeoutSettingsValue(_SettingsValueModel):
    min_fast_request_ms: int = Field(ge=0)
    max_fast_requests: int = Field(ge=1)
    min_slow_request_ms: int = Field(ge=0)


class SchedulerSettingsValue(_SettingsValueModel):
    enabled: bool
    max_workers: int = Field(ge=1)
    stalled_task_timeout_minutes: int = Field(ge=1)
    default_max_retries: int = Field(ge=0)
    retry_backoff_seconds: float = Field(ge=0)


class TrackNewEpisodeScheduleValue(_SettingsValueModel):
    find_episodes_cron_enabled: bool
    find_episodes_cron: str = Field(min_length=1)
    quick_check_cron_enabled: bool
    quick_check_cron: str = Field(min_length=1)
    full_rescan_cron_enabled: bool
    full_rescan_cron: str = Field(min_length=1)
    metadata_refresh_intervals: str = Field(min_length=1)
    upcoming_and_live: bool
    pending_upcoming_minutes: int = Field(ge=PENDING_MINIMUM_MINUTES, le=24 * 60)
    pending_starting_minutes: int = Field(ge=PENDING_MINIMUM_MINUTES, le=60)
    pending_live_minutes: int = Field(ge=PENDING_MINIMUM_MINUTES, le=60)

    _validate_metadata_refresh_intervals = field_validator(
        "metadata_refresh_intervals"
    )(normalize_metadata_refresh_intervals)


class EpisodeStatusTimingValue(_SettingsValueModel):
    published_final_after_minutes: int = Field(ge=0)
    dw_processing_max_minutes: int = Field(ge=0)


class DownloadSettingsValue(_SettingsValueModel):
    verify_downloads_cron_enabled: bool
    verify_downloads_cron: str = Field(min_length=1)
    max_concurrent_downloads: int = Field(ge=1)
    max_download_attempts: int = Field(ge=1)
    episode_download_delay_minutes: int = Field(ge=0)
    daily_download_limit: int = Field(ge=0, le=10000)
    ensure_safe_delay: bool
    download_timeout_seconds: int = Field(ge=1)
    download_root: Path
    download_mode: DownloadMode
    file_changes: FileChanges
    thumbnail_mode: ThumbnailMode
    metadata_mode: MetadataMode
    download_collection_assets: bool
    collection_artwork_fallback_format: CollectionArtworkFallbackFormat
    temporary_download_root: Path
    stream_cache_root: Path
    quick_download_root: Path
    thumbnail_root: Path
    lock_root: Path
    stream_cache_retention_seconds: int = Field(ge=1)
    filename_restriction_mode: FilenameRestrictionMode
    remux_video_to_mp4: bool
    ffmpeg_path: str = Field(min_length=1)
    speed_limit_mode: SpeedLimitMode
    speed_limit_mbps: float = Field(gt=0, le=10_000)
    pause_at_night: bool
    pause_start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    pause_end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")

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


class LogFileSettingsValue(_SettingsValueModel):
    enabled: bool
    max_megabytes: int = Field(ge=1)
    kept_files: int = Field(ge=1)


class YouTubeApiSettingsValue(_SettingsValueModel):
    daily_quota: int = Field(ge=1)
    checks_quota: int = Field(ge=0)
    search_quota: int = Field(ge=0)
    usage_log_enabled: bool
    usage_log_max_lines: int = Field(ge=100)

    @field_validator("search_quota")
    @classmethod
    def _shares_fit_in_the_daily_quota(cls, value: int, info: ValidationInfo):
        daily, checks = info.data.get("daily_quota"), info.data.get("checks_quota")
        if daily is not None and checks is not None and checks + value > daily:
            raise ValueError("Checks and search together cannot be more than the daily quota")
        return value


class FileWatcherSettingsValue(_SettingsValueModel):
    enabled: bool
    scan_cron_enabled: bool
    scan_cron: str = Field(min_length=1)
    verify_file_size: bool



class CollectionHealthSettingsValue(_SettingsValueModel):
    check_cron_enabled: bool
    check_cron: str = Field(min_length=1)


class QuickDownloadPreferencesValue(_SettingsValueModel):
    """What the Quick download page starts from: the install's defaults, or a user's own."""

    default_kind: QuickDownloadKind
    default_quality: QuickDownloadQuality
    default_container: QuickDownloadContainer
    default_codec: QuickDownloadCodec
    default_audio_format: QuickDownloadAudioFormat
    default_mp3_bitrate: int
    embed_metadata: bool
    embed_artwork: bool

    @field_validator("default_mp3_bitrate")
    @classmethod
    def _known_mp3_bitrate(cls, value: int) -> int:
        if value not in QUICK_DOWNLOAD_MP3_BITRATES:
            raise ValueError("Choose 320, 192 or 128 kbps")
        return value


class QuickDownloadSettingsValue(QuickDownloadPreferencesValue):
    titles_from_description: bool
    keep_downloaded_minutes: int = Field(ge=0)
    keep_unclaimed_hours: int = Field(ge=1)
    keep_free_gigabytes: float = Field(ge=0)
    keep_history: bool
    history_retention_days: int = Field(ge=1)
    max_quality: QuickDownloadQuality
    allow_mp4: bool
    allow_mkv: bool
    # to_camel would give allowM4A, which reads oddly next to allowMp4 and allowMp3.
    allow_m4a: bool = Field(alias="allowM4a")
    allow_mp3: bool
    fixed_codec: QuickDownloadCodec
    max_file_gigabytes: float = Field(ge=0)
    max_duration_minutes: int = Field(ge=0)
    allowed_sites: str
    blocked_sites: str
    other_sites: bool
    lock_to_defaults: bool
    allow_collections: bool
    max_collection_videos: int = Field(ge=0)


class QuickDownloadSettingsForUser(QuickDownloadSettingsValue):
    """Settings › Quick download as one user sees it: their own defaults, where they saved them."""

    own_defaults: bool = False
    """The defaults are the user's own, not the install's."""


class SettingsValues(_SettingsValueModel):
    """Every application setting intentionally exposed by the Settings UI.

    Literal crypto secret material and the stored TMDB token are deliberately
    absent from responses. The TMDB token field is always blank when reading
    settings and acts only as a replacement value when saving.
    """

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    log_file: LogFileSettingsValue
    timezone: str = Field(min_length=1)
    crypto: CryptoFileSettingsValue
    login_session: SessionSettingsValue
    dw_api: DailyWireAPISettingsValue
    movie_metadata: MovieMetadataSettingsValue
    dw_oauth: OAuthSettingsValue
    dw_timeout: TimeoutSettingsValue
    scheduler: SchedulerSettingsValue
    new_episode_schedule: TrackNewEpisodeScheduleValue
    site_settings: dict[str, SiteSettingValues]
    download_profile_defaults: DownloadProfileDefaults
    episode_status_timing: EpisodeStatusTimingValue
    download_settings: DownloadSettingsValue
    youtube_api: YouTubeApiSettingsValue
    file_watcher: FileWatcherSettingsValue
    collection_health: CollectionHealthSettingsValue
    quick_download: QuickDownloadSettingsValue

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any):
        return str(value).upper()

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Enter a valid IANA timezone, such as Europe/Amsterdam") from exc
        return value

    @classmethod
    def from_app_settings(cls, settings: AppSettings) -> "SettingsValues":
        tmdb_token = settings.movie_metadata.tmdb_read_access_token
        return cls(
            log_level=settings.log_level,
            log_file=LogFileSettingsValue.model_validate(settings.log_file),
            timezone=settings.timezone,
            crypto=CryptoFileSettingsValue.model_validate(settings.crypto),
            login_session=SessionSettingsValue.model_validate(settings.login_session),
            dw_api=DailyWireAPISettingsValue.model_validate(settings.dw_api),
            movie_metadata=MovieMetadataSettingsValue(
                tmdb_read_access_token="",
                tmdb_read_access_token_configured=bool(
                    tmdb_token and tmdb_token.get_secret_value().strip()
                ),
                tmdb_api_base_url=settings.movie_metadata.tmdb_api_base_url,
                language=settings.movie_metadata.language,
                request_timeout_seconds=settings.movie_metadata.request_timeout_seconds,
                max_retries=settings.movie_metadata.max_retries,
            ),
            dw_oauth=OAuthSettingsValue.model_validate(settings.dw_oauth),
            dw_timeout=TimeoutSettingsValue.model_validate(settings.dw_timeout),
            scheduler=SchedulerSettingsValue.model_validate(settings.scheduler),
            new_episode_schedule=TrackNewEpisodeScheduleValue.model_validate(settings.new_episode_schedule),
            site_settings=settings.site_settings,
            download_profile_defaults=settings.download_profile_defaults,
            episode_status_timing=EpisodeStatusTimingValue.model_validate(settings.episode_status_timing),
            download_settings=DownloadSettingsValue.model_validate(settings.download_settings),
            youtube_api=YouTubeApiSettingsValue.model_validate(settings.youtube_api),
            file_watcher=FileWatcherSettingsValue.model_validate(settings.file_watcher),
            collection_health=CollectionHealthSettingsValue.model_validate(settings.collection_health),
            quick_download=QuickDownloadSettingsValue.model_validate(settings.quick_download),
        )

    def to_config_document(self) -> dict[str, Any]:
        document = self.model_dump(mode="json", by_alias=True, exclude={"site_settings"})
        # config.yml holds only what a Site sets itself.
        document["siteSettings"] = {
            key: own
            for key, values in self.site_settings.items()
            if (own := values.model_dump(mode="json", by_alias=True, exclude_none=True))
        }
        return document


class FileChangesAPIUpdate(RequestBase):
    """What VODLoft may do to downloaded files from now on, as chosen where it says it may not change some of them."""

    file_changes: Literal[FileChanges.DOWNLOAD_ONLY, FileChanges.ALLOW_RETENTION]


class SettingsAPIUpdate(RequestBase):
    values: SettingsValues
    changed_fields: list[SettingFieldPath] = Field(min_length=1)

    @field_validator("changed_fields")
    @classmethod
    def _changed_fields_must_be_unique(cls, values: list[SettingFieldPath]):
        if len(values) != len(set(values)):
            raise ValueError("changedFields must not contain duplicates")
        return values

    @model_validator(mode="after")
    def _validate_worker_crons(self):
        changed = set(self.changed_fields)
        specs = worker_cron_specs(self.values)
        specs_by_path = {spec.field_path: spec for spec in specs}

        line_errors = []
        invalid_changed_fields: set[str] = set()
        for spec in specs:
            field = _api_setting_path(spec.field_path)
            if field not in changed:
                continue
            try:
                validate_cron_expression(spec.expression)
            except CronExpressionError:
                invalid_changed_fields.add(field)
                line_errors.append({
                    "type": PydanticCustomError(
                        "cron_expression_invalid",
                        "{message}",
                        {"message": "Enter a valid five-part cron expression"},
                    ),
                    "loc": ("values", *field.split(".")),
                    "input": spec.expression,
                })

        policy_errors = worker_cron_validation_errors(self.values)

        for error in policy_errors:
            spec = specs_by_path[error.field_path]
            field = _api_setting_path(spec.field_path)
            if field in invalid_changed_fields:
                continue

            directly_affected = (
                field in changed
                or _api_setting_path(spec.enabled_field_path) in changed
            )
            if isinstance(error, WorkerCronExpressionError):
                if not directly_affected:
                    continue
                error_type = PydanticCustomError(
                    "cron_expression_invalid",
                    "{message}",
                    {"message": str(error)},
                )
            else:
                if not directly_affected:
                    continue
                error_type = PydanticCustomError(
                    "worker_cron_interval_too_short",
                    "{message}",
                    {"message": str(error)},
                )

            value: Any = self.values
            for segment in error.field_path:
                value = getattr(value, segment)
            line_errors.append({
                "type": error_type,
                "loc": ("values", *field.split(".")),
                "input": value,
            })

        if line_errors:
            raise ValidationError.from_exception_data(
                self.__class__.__name__,
                line_errors,
            )
        return self


class SettingsValidationIssueValue(ResponseBase):
    field: SettingFieldPath
    code: Literal["cron_expression_invalid", "worker_cron_interval_too_short"]
    message: str
    source: str


class FilesystemInspectionValue(ResponseBase):
    path: str
    mount_point: str | None = None
    filesystem_type: str | None = None
    storage_kind: FilesystemStorageKind


class DownloadStorageInspectionValue(ResponseBase):
    download_root: FilesystemInspectionValue
    temporary_download_root: FilesystemInspectionValue
    same_filesystem: bool | None = None


class SettingsAPIRead(ResponseBase):
    values: SettingsValues
    configured_fields: list[SettingFieldPath]
    environment_overrides: dict[str, str]
    download_storage: DownloadStorageInspectionValue
    validation_issues: list[SettingsValidationIssueValue] = Field(default_factory=list)
    updated_at: datetime | None = None


class LibraryDefaultsAPIRead(ResponseBase):
    """The few settings library pages show next to their own choices, for people without Settings."""

    download_mode: DownloadMode
    file_changes: FileChanges
    """What VODLoft may do to a file once it is downloaded."""
    thumbnail_mode: ThumbnailMode
    metadata_mode: MetadataMode
    download_collection_assets: bool
    filename_restriction_mode: FilenameRestrictionMode
    """The filename mode a new Local Media Profile starts with."""


class SpeedLimitStatusRead(ResponseBase):
    """How fast downloads may go right now, for Settings › Downloads."""

    limit_mbps: float | None
    estimate_mbps: float | None
    paused_until: datetime | None
