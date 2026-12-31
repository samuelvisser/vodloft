from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import AliasPath, Field

from backend.api.models.base import RequestBase, ResponseBase, response_model_config
from backend.api.models.operations import TaskOperationAccepted, TaskOperationRead
from backend.api.models.source import NamesAPIRead, ResolvedLinkAPIRead


class QuickDownloadChoiceAPI(RequestBase):
    kind: Literal["video", "audio"] = "video"
    quality: Optional[Literal[2160, 1440, 1080, 720, 480]] = None
    """A height in pixels; none is Best."""
    container: Literal["mp4", "mkv"] = "mp4"
    codec: Optional[Literal["h264", "h265", "vp9", "av1"]] = None
    """None is Auto."""
    audio_format: Literal["m4a", "mp3"] = "m4a"
    audio_bitrate: Optional[Literal[320, 192, 128]] = None
    embed_metadata: bool = True
    embed_artwork: bool = True


class QuickDownloadOptionsAPIRequest(RequestBase):
    url: str = Field(min_length=1, max_length=2048)
    source_key: Optional[str] = None


class QuickDownloadPreviewAPIRead(ResponseBase):
    """A first look at a link while the full lookup runs: its title and thumbnail."""

    source_key: str
    title: str
    image_url: Optional[str] = None
    author_name: Optional[str] = None
    site: Optional[str] = None


class QuickDownloadCodecAPIRead(ResponseBase):
    codec: str
    size_bytes: Optional[int] = None


class QuickDownloadVideoOptionAPIRead(ResponseBase):
    quality: Optional[int] = None
    size_bytes: Optional[int] = None
    codec: Optional[str] = None
    codecs: list[QuickDownloadCodecAPIRead] = Field(default_factory=list)


class QuickDownloadAudioOptionAPIRead(ResponseBase):
    audio_format: Literal["m4a", "mp3"]
    bitrate: Optional[int] = None
    size_bytes: Optional[int] = None


class QuickCollectionExampleAPIRead(ResponseBase):
    title: str
    published_at: Optional[datetime] = None
    duration: Optional[float] = None


class QuickCollectionAPIRead(ResponseBase):
    """A collection's link: its videos download into one ZIP file."""

    media_names: NamesAPIRead
    """What the collection's Site calls one of its videos, such as a video or a track."""
    in_list_order: bool
    """One list, such as a playlist: a number of its videos is the first in its order, not the newest."""
    max_items: Optional[int] = None
    """The most videos of one collection the rules in Settings allow."""
    examples: list[QuickCollectionExampleAPIRead] = Field(default_factory=list)
    """A few of its newest videos."""


class QuickDownloadOptionsAPIRead(ResponseBase):
    """What a link can be quick downloaded as. ``refused`` says why it cannot, with no options."""

    model_config = response_model_config(nested_source="options")

    link: ResolvedLinkAPIRead
    title: str
    """What the download is called: the link's title, or for a video without a title of its own, the one VODLoft
    makes from its description when the settings say so."""
    refused: Optional[str] = None
    format_choices: bool = False
    """The Source offers qualities, containers and codecs, not only Best MP4 and M4A."""
    quality_choices: bool = False
    """Video comes in more than one quality: always with format choices, otherwise when the link's stream lists them."""
    containers: list[str] = Field(default_factory=list)
    videos: list[QuickDownloadVideoOptionAPIRead] = Field(default_factory=list)
    audio: list[QuickDownloadAudioOptionAPIRead] = Field(default_factory=list)
    duration: Optional[float] = None
    collection: Optional[QuickCollectionAPIRead] = None
    """For a collection's link: what it holds; its videos go into one ZIP file."""


class QuickDownloadAPICreate(RequestBase):
    url: str = Field(min_length=1, max_length=2048)
    # Ask only this Source, when the user picked one of several that claim the link.
    source_key: Optional[str] = None
    choice: QuickDownloadChoiceAPI = Field(default_factory=QuickDownloadChoiceAPI)
    limit: Optional[int] = Field(default=None, ge=1, le=10_000)
    """For a collection's link: how many of its videos, the first ones its Site lists; none is all of them."""


class QuickDownloadOperationAccepted(TaskOperationAccepted):
    quick_download_id: str


class QuickDownloadAPIRead(ResponseBase):
    """A file that is ready to download, as its manifest describes it."""

    id: str
    title: str
    file_name: str
    size_bytes: int
    format: str
    state: Literal["ready", "delivered"]
    created_at: datetime
    expires_at: datetime
    delivered_at: Optional[datetime] = None
    source_key: Optional[str] = Field(default=None, validation_alias=AliasPath("details", "source_key"))
    source_name: Optional[str] = Field(default=None, validation_alias=AliasPath("details", "source_name"))
    url: Optional[str] = Field(default=None, validation_alias=AliasPath("details", "url"))
    kind: Optional[str] = Field(default=None, validation_alias=AliasPath("details", "kind"))
    owner_name: Optional[str] = None
    """Who asked for it; only for those who see everyone's quick downloads."""


class QuickDownloadActiveAPIRead(ResponseBase):
    """A quick download still queued or working."""

    operation: TaskOperationRead
    owner_name: Optional[str] = None
    """Who asked for it; only for those who see everyone's quick downloads."""


class QuickDownloadsAPIRead(ResponseBase):
    active: list[QuickDownloadActiveAPIRead]
    """Quick downloads still queued or working, oldest first."""
    ready: list[QuickDownloadAPIRead]
    """Files waiting to be downloaded, newest first."""


class QuickDownloadHistoryAPIRead(ResponseBase):
    id: int
    quick_download_id: str
    title: str
    source_key: str
    source_name: str
    url: str
    format: str
    choice: dict
    size_bytes: Optional[int] = None
    started_at: datetime
    finished_at: Optional[datetime] = None
    outcome: Literal["working", "ready", "downloaded", "expired", "discarded", "canceled", "failed", "refused"]
    message: Optional[str] = None
    owner_name: Optional[str] = None
    """Who asked for it; only for those who see everyone's quick downloads."""
