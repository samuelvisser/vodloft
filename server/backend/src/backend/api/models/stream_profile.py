from __future__ import annotations

from datetime import datetime
from typing import Annotated, Optional, Union

from pydantic import AliasPath, Field, computed_field

from backend.api.models.base import ResponseBase, response_model_config
from backend.api.models.pagination import CursorPageRead
from backend.api.models.iptv_stream_profile import IptvStreamProfileAPIRead
from backend.api.models.webdav_stream_profile import WebdavStreamProfileAPIRead
from backend.api.models.rss_stream_profile import RssStreamProfileAPIRead
from backend.api.models.stream_profile_site import StreamSiteSettingsRead
from backend.services.stream_tokens import INSTALL_USERNAME
from backend.types.stream_profile_types import StreamProfileScope, StreamProfileType


class StreamProfileAPIRead(ResponseBase):
    """Unified response body for a stream profile (any type).

    Represents the base stream profile record with its discriminator `type`.
    Create/Update/Delete of concrete profiles should be done via the
    type-specific endpoints (RSS or IPTV).
    """

    model_config = response_model_config(nested_source="profile")

    id: int
    scope: StreamProfileScope
    collection_id: Optional[int]
    site_key: Optional[str]
    effective_title: str
    enable_profile: bool
    sites: list[StreamSiteSettingsRead]
    type: StreamProfileType

    created_at: datetime
    updated_at: datetime


class StreamProfileAPIReadView(StreamProfileAPIRead):
    """Denormalized stream-profile view sourced from ORM relationships. The collection fields are those of the one
    collection of a profile that covers one."""

    collection_title: Optional[str] = Field(default=None, validation_alias=AliasPath("profile", "collection", "title"))
    collection_slug: Optional[str] = Field(default=None, validation_alias=AliasPath("profile", "collection", "slug"))
    collection_source_key: Optional[str] = Field(
        default=None, validation_alias=AliasPath("profile", "collection", "source_key"),
    )
    covered_collections: int
    """How many collections the profile covers now."""
    stream_profile_impl: Annotated[
        Union[RssStreamProfileAPIRead, IptvStreamProfileAPIRead, WebdavStreamProfileAPIRead], Field(discriminator="type"),
    ] = Field(validation_alias="profile")


class StreamProfileViewPageRead(CursorPageRead[StreamProfileAPIReadView]):
    """One page of the Stream Profiles table, and how many profiles its filters leave."""

    total: int


class StreamProfileSignInRead(ResponseBase):
    """The password apps sign in to a stream profile with."""

    sign_in_password: str


class StreamAccessRead(ResponseBase):
    """The addresses of one playlist and guide with all of the user's channels, for apps that list them all."""

    stream_token: str = Field(exclude=True)
    username: Optional[str] = Field(default=None, exclude=True)
    """The user's, who signs in to their share with it; an install without user accounts has none."""

    @computed_field
    @property
    def playlist_path(self) -> str:
        return f"/iptv/{self.stream_token}/playlist.m3u"

    @computed_field
    @property
    def guide_path(self) -> str:
        return f"/iptv/{self.stream_token}/guide.xml"

    @computed_field
    @property
    def episodes_path(self) -> str:
        return f"/iptv/{self.stream_token}/vod.m3u"

    @computed_field
    @property
    def share_path(self) -> str:
        """The share's address for apps that cannot sign in. Apps that can sign in at /webdav/ instead."""
        return f"/webdav/{self.stream_token}/"

    @computed_field
    @property
    def share_username(self) -> str:
        return self.username or INSTALL_USERNAME

    @computed_field
    @property
    def share_password(self) -> str:
        return self.stream_token
