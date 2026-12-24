"""What a stream profile does on one Site of its collection, for each profile type's request and response models."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import Field, field_validator, model_validator

from backend.api.models.base import RequestBase, ResponseBase
from backend.api.models.source import EpisodeTagAPIRead, SiteOptionsAPIRead
from backend.services.errors import FieldValueError
from backend.types.download_profile_types import EpisodeTagKey
from backend.types.local_media_profile_types import PreferredFormat
from backend.types.stream_profile_types import RSS_HLS_OUTPUT_MODES, RssVideoOutputMode


# ---------- Strict input (create/update) ----------
class StreamSiteSettingsIn(RequestBase):
    """The settings of one Site of the profile's collection. A setting the Site has one choice of gets that choice."""

    site_key: str = Field(min_length=1)
    use_downloads: bool
    use_source_stream: bool
    preferred_format: str = Field(min_length=1)
    prefer_exact_match: bool = False
    ep_id_type_list: list[EpisodeTagKey]
    stream_live_episodes: bool = False
    proxy_source_stream: bool = True

    @field_validator("preferred_format")
    @classmethod
    def _stream_preferred_format_must_be_playback_media(cls, value: str) -> str:
        if value == PreferredFormat.FORMAT_HLS:
            raise ValueError("HLS is a Local Media Profile download format, not a Stream Profile preferred format")
        return value

    @property
    def audio_only(self) -> bool:
        return self.preferred_format == PreferredFormat.FORMAT_AUDIO_ONLY.value


class RssStreamSiteSettingsIn(StreamSiteSettingsIn):
    video_output_mode: Optional[RssVideoOutputMode] = Field(
        default_factory=lambda data: (
            None if data.get("preferred_format") == PreferredFormat.FORMAT_AUDIO_ONLY.value
            else RssVideoOutputMode.AUDIO_HLS
        )
    )

    @model_validator(mode="after")
    def _validate_video_output(self):
        if self.audio_only and self.video_output_mode is not None:
            raise FieldValueError("video_output_mode", "Audio-only Stream Profiles cannot have a video output mode")
        if not self.audio_only and self.video_output_mode is None:
            raise FieldValueError("video_output_mode", "Video Stream Profiles require a video output mode")
        if self.stream_live_episodes and self.audio_only:
            raise FieldValueError("stream_live_episodes", "Live episode streaming requires a video preferred format")
        if self.stream_live_episodes and self.video_output_mode not in RSS_HLS_OUTPUT_MODES:
            raise FieldValueError(
                "stream_live_episodes", "Live episode streaming requires an HLS video podcast output mode",
            )
        return self


class IptvStreamSiteSettingsIn(StreamSiteSettingsIn):
    @model_validator(mode="after")
    def _live_needs_video(self):
        if self.stream_live_episodes and self.audio_only:
            raise FieldValueError("stream_live_episodes", "Live episode streaming requires a video preferred format")
        return self


class WebdavStreamSiteSettingsIn(StreamSiteSettingsIn):
    # A share lists whole files, so only downloads, and never live episodes.
    use_downloads: Literal[True] = True
    use_source_stream: Literal[False] = False
    stream_live_episodes: Literal[False] = False


# ---------- Lenient output (read) ----------
class StreamSiteSettingsRead(ResponseBase):
    site_key: str
    use_downloads: bool
    use_source_stream: bool
    preferred_format: str
    prefer_exact_match: bool
    ep_id_type_list: list[str]
    stream_live_episodes: bool
    proxy_source_stream: bool
    video_output_mode: Optional[str] = None


class StreamSiteChoicesRead(ResponseBase):
    """What a profile can choose on the Site, per setting; a setting with one choice is not shown for it."""

    sources: list[Literal["downloads", "stream"]]
    preferred_format: list[str]
    ep_id_type_list: list[str]
    prefer_exact_match: list[bool]
    video_output_mode: list[str]
    proxy_source_stream: list[bool]
    stream_live_episodes: list[bool]


class StreamSiteOptionsRead(SiteOptionsAPIRead):
    """One Site of the collection: what it offers, what the profile can choose there, and what its row holds for a
    profile that has none for it yet."""

    site_icon: Optional[str] = None
    site_initials: str = ""
    choices: StreamSiteChoicesRead
    episode_tags: list[EpisodeTagAPIRead]
    """The Site's episode types, named as the collection names its episodes."""
    defaults: StreamSiteSettingsRead
    """A new profile's settings on the Site; for a saved profile without a row for it, such as a Site whose first link
    came later, its other rows' values where the Site offers them."""


class SettingPlaceRead(ResponseBase):
    shared: bool
    site_keys: list[str]


class StreamSettingsLayoutRead(ResponseBase):
    """Where the form shows each setting that depends on the Site: once above the Site sections (``shared``), or in
    the sections of the Sites in ``site_keys``. Neither: no Site has a choice."""

    sources: SettingPlaceRead
    preferred_format: SettingPlaceRead
    ep_id_type_list: SettingPlaceRead
    prefer_exact_match: SettingPlaceRead
    video_output_mode: SettingPlaceRead
    proxy_source_stream: SettingPlaceRead
    stream_live_episodes: SettingPlaceRead


class StreamProfileSiteOptionsRead(ResponseBase):
    """What a stream profile form shows for a collection's Sites."""

    sites: list[StreamSiteOptionsRead]
    layout: StreamSettingsLayoutRead
    note: Optional[str] = None
    """What the form says of the Sites that can't stream, such as that Vimeo's episodes are offered once downloaded."""
