"""The fields every stream profile type has, for its own request and response models."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import Field, field_validator, model_validator

from backend.api.models.base import RequestBase, ResponseBase
from backend.api.models.download_profile import DownloadProfileFilterAPIIn, DownloadProfileFilterAPIRead
from backend.api.models.stream_profile_site import StreamSiteSettingsRead
from backend.services.errors import FieldValueError
from backend.types.stream_profile_types import STREAM_FILTER_ACTIONS, STREAM_FILTER_FIELDS, StreamProfileScope


class StreamProfileFilterAPIIn(DownloadProfileFilterAPIIn):
    """One line of a stream profile's Which episodes: the lines of a Download Profile's that fit streaming."""

    @model_validator(mode="after")
    def _streaming_line(self):
        if self.field not in STREAM_FILTER_FIELDS:
            raise FieldValueError("field", "A stream profile filters on the title, description, length, season or date")
        if self.action not in STREAM_FILTER_ACTIONS:
            raise FieldValueError("action", "A stream profile's filter skips episodes or only offers some")
        return self


class StreamProfileFilterAPIRead(DownloadProfileFilterAPIRead):
    """One line of a stream profile's Which episodes."""


class StreamProfileFieldsIn(RequestBase):
    """Fields for requests: validate here (constraints allowed). Each type adds its ``sites``: what the profile does
    on each Site of the episodes it covers."""

    title: str = Field(min_length=1)
    enable_profile: bool
    max_items: int = Field(default=0, ge=0)
    scope: StreamProfileScope = StreamProfileScope.COLLECTION
    collection_ids: list[int] = Field(default_factory=list, max_length=10_000)
    """The collection of the collection scope, or the chosen ones of the collections scope."""
    site_key: Optional[str] = None
    """The Site of the site scope."""
    filters: list[StreamProfileFilterAPIIn] = Field(default_factory=list, max_length=50)
    require_sign_in: bool = False
    """Apps open the profile with its user name and password, not by its address alone."""
    sign_in_username: str = Field(default="vodloft", max_length=64)

    @field_validator("sign_in_username")
    @classmethod
    def _username_signs_in(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Enter a user name")
        if ":" in value:
            # HTTP sign-in puts a colon between the user name and the password.
            raise ValueError("A user name cannot hold a colon")
        return value

    @field_validator("title")
    @classmethod
    def _title_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Title cannot be blank")
        return value

    @field_validator("filters")
    @classmethod
    def _one_published_line(cls, filters: list[StreamProfileFilterAPIIn]) -> list[StreamProfileFilterAPIIn]:
        if sum(item.field == "published" for item in filters) > 1:
            raise ValueError("Use one published line at most")
        return filters

    @model_validator(mode="after")
    def _scope_needs_its_collections(self):
        if self.scope == StreamProfileScope.COLLECTION and len(self.collection_ids) != 1:
            raise FieldValueError("collection_ids", "Choose the collection")
        if self.scope == StreamProfileScope.COLLECTIONS and not self.collection_ids:
            raise FieldValueError("collection_ids", "Choose at least one collection")
        if self.scope == StreamProfileScope.SITE and not self.site_key:
            raise FieldValueError("site_key", "Choose the Site")
        if self.scope != StreamProfileScope.COLLECTION and any(item.field == "seasons" for item in self.filters):
            raise FieldValueError("filters", "Only a profile of one collection can filter on its seasons")
        return self


class StreamProfileFieldsOut(ResponseBase):
    """Fields for responses: no validators, no constraints."""

    id: int
    scope: StreamProfileScope
    collection_id: Optional[int]
    collection_ids: list[int] = Field(validation_alias="chosen_collection_ids")
    site_key: Optional[str]
    effective_title: str
    enable_profile: bool
    max_items: int
    require_sign_in: bool
    sign_in_username: str
    sign_in_password: str
    sites: list[StreamSiteSettingsRead]
    """The profile's settings on each Site it has saved them for."""
    filters: list[StreamProfileFilterAPIRead]
    created_at: datetime
    updated_at: datetime
