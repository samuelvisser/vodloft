from __future__ import annotations

from pathlib import Path
import tomllib
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import DotEnvSettingsSource, EnvSettingsSource, YamlConfigSettingsSource

from config.settings.base import SettingsBase, normalize_settings_source_keys
from config.settings.submodels import *
from config.settings.site_settings import DownloadProfileDefaults, SiteSettingValues


TIMEZONE_ENVIRONMENT_VARIABLE = "TZ"
_ENVIRONMENT_VALUE_MISSING = object()


def get_app_version() -> str:
    manifest = PROJECT_ROOT / "pyproject.toml"
    try:
        with manifest.open("rb") as file:
            version = tomllib.load(file).get("project", {}).get("version")
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise RuntimeError(f"Could not read VODLoft version from {manifest}") from exc

    if not isinstance(version, str) or not version:
        raise RuntimeError(f"VODLoft version is missing from {manifest}")
    return version


def get_build_id() -> str:
    """The id of the Docker build that made this VODLoft, which its UI was built with too, or nothing outside one.
    It tells an open page that a new build runs, also when the version stays the same, such as a test build."""
    try:
        return (PROJECT_ROOT / "build-id").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


class _NormalizingYamlSource(YamlConfigSettingsSource):
    """Load config.yml through Pydantic's registered YAML source and normalize aliases."""

    def __call__(self) -> dict[str, Any]:
        return normalize_settings_source_keys(super().__call__(), self.settings_cls)


def _environment_value(source, name: str) -> Any:
    """Read one variable from an environment or dotenv settings source."""
    for key, value in getattr(source, "env_vars", {}).items():
        if str(key).casefold() == name.casefold():
            return value
    return _ENVIRONMENT_VALUE_MISSING


def environment_settings_source_data(source, settings_cls) -> dict[str, Any]:
    """Return normalized environment settings with VODLoft's TZ exception."""
    data = normalize_settings_source_keys(source(), settings_cls)

    # EnvSettingsSource exposes VL_TIMEZONE as ``timezone``. DotEnvSettingsSource
    # can additionally pass an unrecognised TZ key through as ``tz``/``TZ``.
    # Neither should survive before the canonical TZ value is inserted below.
    for key in ("timezone", "tz", "TZ"):
        data.pop(key, None)

    timezone = _environment_value(source, TIMEZONE_ENVIRONMENT_VARIABLE)
    if timezone is not _ENVIRONMENT_VALUE_MISSING:
        data["timezone"] = timezone

    return data


def environment_settings_source_documents(
    settings_cls: type[SettingsBase],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve environment and dotenv source documents for a settings model."""
    environment_source = EnvSettingsSource(settings_cls=settings_cls)
    dotenv_source = DotEnvSettingsSource(settings_cls=settings_cls)
    return (
        environment_settings_source_data(environment_source, settings_cls),
        environment_settings_source_data(dotenv_source, settings_cls),
    )


class AppSettings(SettingsBase):

    app_version: str = Field(default_factory=get_app_version, frozen=True)
    build_id: str = Field(default_factory=get_build_id, frozen=True)

    # The SQLite file used when no database_url is set. Also the file that a
    # PostgreSQL database takes its data from on its first start.
    database_path: Path = PROJECT_ROOT / "config" / "vodloft.db"
    # A full SQLAlchemy URL such as postgresql+psycopg://user:password@host/vodloft.
    # Excluded from dumps so its password never reaches the API or config.yml.
    database_url: str | None = Field(default=None, exclude=True, repr=False)
    # The built UI the backend serves itself, as the Debian package does (VL_UI_DIRECTORY). Unset, it serves only
    # the API, and something in front of it, such as nginx in the Docker image, serves the UI.
    ui_directory: Path | None = Field(default=None, exclude=True)
    # Offers the import from WireLoft (VL_ENABLE_WIRELOFT_IMPORT). Few installations still come from WireLoft, so it is
    # hidden unless the deployment turns it on.
    enable_wireloft_import: bool = Field(default=False, exclude=True)

    @property
    def resolved_database_url(self) -> str:
        return self.database_url or f"sqlite:///{self.database_path.as_posix()}"

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_file: LogFileSettings = Field(default_factory=LogFileSettings)
    timezone: str = Field(default="UTC", min_length=1, description="Application timezone")

    crypto: CryptoSettings = Field(default=CryptoSettings(
        default_secret_file=PROJECT_ROOT / "data" / "vodloft_secret.key"
    ))
    login_session: SessionSettings = Field(default=SessionSettings(
        ttl_seconds=60 * 60 * 24 * 30
    ))
    admin_auth: AdminAuthSettings = Field(default_factory=AdminAuthSettings)
    dw_api: DailyWireAPISettings = Field(default=DailyWireAPISettings(
        middleware_api="https://middleware-prod.dailywire.com/middleware",
        stream_api="https://stream.media.dailywire.com",
    ))
    movie_metadata: MovieMetadataSettings = Field(default_factory=MovieMetadataSettings)
    dw_oauth: OAuthSettings = Field(default=OAuthSettings(
        issuer="https://authorize.dailywire.com",
        audience="https://api.dailywire.com/",
        client_id="FCgw3nA6cxkcXLVseAQvCSVBrymwvfpE",
        scope="openid profile offline_access",
    ))
    dw_timeout: TimeoutSettings = Field(default=TimeoutSettings(
        min_fast_request_ms=100,
        max_fast_requests=350,
        min_slow_request_ms=int(2 * 60 * 1_000),
    ))
    scheduler: SchedulerSettings = Field(default=SchedulerSettings(
        enabled=True,
        max_workers=15,
        stalled_task_timeout_minutes=20,
        default_max_retries=3,
        retry_backoff_seconds=5.0,
    ))
    new_episode_schedule: TrackNewEpisodeSchedule = Field(default=TrackNewEpisodeSchedule(
        find_episodes_cron_enabled=True,
        find_episodes_cron="*/30 * * * *",
        quick_check_cron_enabled=True,
        quick_check_cron="*/5 * * * *",
        full_rescan_cron_enabled=True,
        full_rescan_cron="0 4 * * *",
        metadata_refresh_intervals="1h,6h,24h,3d",
    ))
    episode_status_timing: EpisodeStatusTiming = Field(default=EpisodeStatusTiming(
        published_final_after_minutes=3 * 60,
        dw_processing_max_minutes=60,
    ))
    site_settings: dict[str, SiteSettingValues] = Field(
        default_factory=dict,
        description="Per Site key, the settings the Site has of its own",
    )
    download_profile_defaults: DownloadProfileDefaults = Field(default_factory=DownloadProfileDefaults)
    download_settings: DownloadSettings = Field(default_factory=DownloadSettings)
    quick_download: QuickDownloadSettings = Field(default_factory=QuickDownloadSettings)
    youtube_api: YouTubeApiSettings = Field(default_factory=YouTubeApiSettings)
    health: HealthSettings = Field(default_factory=HealthSettings)
    collection_health: CollectionHealthSettings = Field(default_factory=CollectionHealthSettings)
    file_watcher: FileWatcherSettings = Field(default=FileWatcherSettings(
        enabled=True,
        scan_cron_enabled=True,
        scan_cron="*/10 * * * *",
        verify_file_size=True,
    ))

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: Any):
        if value is None:
            return None
        return str(value).strip() or None

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any):
        return str(value).upper()

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str):
        value = value.strip()
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError(
                "Must be a valid IANA timezone, such as Europe/Amsterdam"
            ) from exc
        return value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        # kwargs > environment (VL_* plus TZ) > .env > config.yml > file secrets > defaults
        yaml_source = _NormalizingYamlSource(settings_cls)

        def normalized(source):
            return lambda: normalize_settings_source_keys(source(), settings_cls)

        def normalized_environment(source):
            return lambda: environment_settings_source_data(source, settings_cls)

        return (
            normalized(init_settings),
            normalized_environment(env_settings),
            normalized_environment(dotenv_settings),
            yaml_source,
            normalized(file_secret_settings),
        )
