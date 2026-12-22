from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional, Union
from datetime import datetime

from pydantic import AwareDatetime, computed_field, model_validator

from backend.api.models.base import ResponseBase, RequestBase, response_model_config
from backend.api.models.pagination import CursorPageRead
from backend.api.models.source import NamesAPIRead, RetentionResponse, SiteAPIRead, SourcedResponse
from backend.types.episode_types import EpisodePublishStatus
from backend.utils.episode import EpisodeIdentifierInfo

from backend.utils.helpers import generate_uuid


# ---------- Strict input (create/update) ----------
class _EpisodeAPIBaseIn(RequestBase):
    """Fields for requests: validate here if needed."""
    # Episode lifecycle/context fields
    publish_status: EpisodePublishStatus
    went_live_date: Optional[AwareDatetime]
    published_date: Optional[AwareDatetime]

    # Reusable content metadata
    title: str
    description: str


class EpisodeAPICreate(_EpisodeAPIBaseIn):
    """Request body for creating an episode."""

    collection_id: int
    index: int
    slug: str

    @computed_field(return_type=str)
    @property
    def uuid(self) -> str:
        return generate_uuid()


class EpisodeAPIUpdate(_EpisodeAPIBaseIn):
    """Request body for updating an episode."""
    pass

# ---------- Lenient output (read) ----------
class _EpisodeIdentifierAPIOut(ResponseBase):
    """Shared canonical episode-identifier fields for API response models."""

    episode_identifier: str
    source_number: Optional[str]
    episode_type: Optional[str]
    episode_extra_type: Optional[str]
    episode_number: Optional[str]
    episode_sub_number: Optional[str]
    episode_label: str

    @model_validator(mode="before")
    @classmethod
    def derive_identifier_fields(cls, value: Any) -> Any:
        """Expand compact SQLAlchemy row mappings from the canonical identifier."""
        if not isinstance(value, Mapping):
            return value

        identifier = value.get("episode_identifier")
        if not isinstance(identifier, str):
            return value

        identifier_info = EpisodeIdentifierInfo.from_identifier(identifier)
        values = dict(value)
        values.update(
            episode_type=identifier_info.type,
            episode_extra_type=identifier_info.extra_type,
            episode_number=identifier_info.episode_number,
            episode_sub_number=identifier_info.sub_episode_number,
            episode_label=identifier_info.label,
        )
        return values


class _EpisodeAPIBaseOut(SourcedResponse, RetentionResponse, _EpisodeIdentifierAPIOut):
    """Complete episode response fields shared by full read models."""


    id: int
    collection_id: int
    season_id: int
    index: int
    publish_status: Union[EpisodePublishStatus, str]
    drm_protected: bool = False
    removed_from_source: bool = False
    went_live_date: Optional[datetime] = None
    published_date: Optional[datetime]
    scheduled_date: Optional[datetime]
    metadata_refreshed_at: Optional[datetime] = None
    sharing_url: str
    site: Optional[SiteAPIRead] = None
    """The website the episode's video is on, which in a custom collection is not always the collection's; None until
    the background migration finds it for an older episode."""
    download_delay_passed: bool
    download_delay_ready_at: Optional[datetime]

    title: str
    description: Optional[str]
    duration: float
    uuid: str
    slug: str
    background_image_path: Optional[str]
    thumbnail_landscape_path: Optional[str]
    thumbnail_portrait_path: Optional[str]
    thumbnail_square_path: Optional[str]


class EpisodeAPIRead(_EpisodeAPIBaseOut):
    """Represents a complete episode returned by the detail/full-list API."""

    model_config = response_model_config(nested_source="episode")

    created_at: datetime
    updated_at: datetime


class SameVideoEpisodeAPIRead(ResponseBase):
    """Another episode of the same video in the collection: its place in another season, with files of its own."""

    id: int
    slug: str
    season_id: int
    season_name: str
    episode_identifier: str


class EpisodeAPIReadView(SourcedResponse, RetentionResponse, _EpisodeIdentifierAPIOut):
    """Small episode representation used by collection grids and browser-side warm caches."""

    id: int
    collection_id: int
    season_id: int
    index: int
    publish_status: Union[EpisodePublishStatus, str]
    drm_protected: bool = False
    removed_from_source: bool = False
    published_date: Optional[datetime] = None
    title: str
    duration: float
    slug: str
    thumbnail_landscape_path: Optional[str]
    thumbnail_portrait_path: Optional[str]
    thumbnail_square_path: Optional[str]
    same_video: list[SameVideoEpisodeAPIRead] = []
    """In a list of every season's episodes, which shows each video once: the video's episodes in other seasons."""


class EpisodeAPIReadViewPage(CursorPageRead[EpisodeAPIReadView]):
    """One cursor page of compact episode rows for a collection grid."""

    total: int
    collection_total: int
    locked_total: int = 0
    """The collection's episodes that need an access VODLoft does not have, which the list can leave out."""
    revision: str


class EpisodeIndexedActivityAPIRead(ResponseBase):
    """Compact episode record used by the Home page activity feed."""

    id: int
    title: str
    slug: str
    collection_title: str
    collection_slug: str
    indexed_at: datetime


class EpisodeSeasonPlaceAPIRead(ResponseBase):
    """Whether a video with files is in another season than its collection's playlists put it in now."""

    belongs_elsewhere: bool
    season_name: Optional[str] = None
    """The season it belongs in now, when it is made already."""
    link_title: Optional[str] = None
    """The playlist it belongs in now; None when it belongs with the videos in no playlist."""
    link_names: Optional[NamesAPIRead] = None
    """What the collection's Site calls its link seasons, such as playlist, or album on Bandcamp."""
