from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, Optional, Union
from datetime import datetime

from pydantic import Field, StringConstraints, model_validator

from backend.api.models.base import RequestBase, ResponseBase, response_model_config
from backend.api.models.pagination import CursorPageRead
from backend.api.models.change_preview import ChangePreviewAPIRead
from backend.api.models.source import EpisodeTagAPIRead, NamesAPIRead, RetentionResponse, SiteAPIRead, SourcedResponse
from backend.types.episode_types import EpisodePublishStatus
from backend.utils.episode import EpisodeIdentifierInfo



# ---------- Strict input (create/update) ----------
# ---------- Lenient output (read) ----------
class _EpisodeIdentifierAPIOut(ResponseBase):
    """Shared canonical episode-identifier fields for API response models."""

    episode_identifier: str
    site_number: Optional[str]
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


# ---------- Chapters ----------
class ChapterAPIRead(ResponseBase):
    title: str
    start: float
    end: float


class EpisodeChaptersAPIRead(ResponseBase):
    """An episode's chapters, as the chapter editor shows them (``backend.services.episode_chapters``)."""

    duration: float
    chapters: list[ChapterAPIRead]
    """The chapters the episode has in VODLoft: the ones set by hand, or else its Site's."""
    site_chapters: Optional[list[ChapterAPIRead]]
    """The Site's chapters; None while VODLoft does not know them."""
    edited: bool
    site_name: str
    editable: bool
    downloads: int


class ChapterAPIIn(RequestBase):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    start: float = Field(ge=0)


class EpisodeChaptersAPIUpdate(RequestBase):
    """The chapters to set by hand, in the order the editor shows them; None for the Site's chapters again."""

    chapters: Optional[list[ChapterAPIIn]] = Field(default=None, max_length=500)

    def chapter_list(self) -> list[tuple[str, float]] | None:
        return None if self.chapters is None else [(chapter.title, chapter.start) for chapter in self.chapters]


class ChapterFilesProfileAPIRead(ResponseBase):
    name: str
    files: int


class ChapterFilesPreviewAPIRead(ResponseBase):
    """What saving the chapters does to the video's downloaded files."""

    written: list[ChapterFilesProfileAPIRead]
    unchanged: int
    may_not_write: bool


class EpisodeTypesAPIRead(ResponseBase):
    """The types an episode can be given on its page."""

    tag: str
    """Its type now."""
    site_tag: str
    """The type its Site gives it."""
    chosen: bool
    """Whether its type is set by hand."""
    choices: list[EpisodeTagAPIRead]


class EpisodeTypeAPIUpdate(RequestBase):
    """Give the episode another type by hand, or its Site's again."""

    tag: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z-]*$", max_length=40)]
    fingerprint: Optional[str] = Field(default=None, max_length=64)
    """The preview the user agreed to; the change is refused when it would now do something else."""


class EpisodeTypePreviewAPIRead(ChangePreviewAPIRead):
    """What giving the episode another type does."""

    tag: str
    refusal: Optional[str] = None
    """Why the episode can't get that type."""
