"""The fields every stream profile type has, for its own request and response models."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import AliasPath, Field, computed_field, field_validator

from backend.api.models.base import RequestBase, ResponseBase
from backend.api.models.stream_profile_site import StreamSiteSettingsRead


class StreamProfileFieldsIn(RequestBase):
    """Fields for requests: validate here (constraints allowed). Each type adds its ``sites``: what the profile does
    on each Site of its collection."""

    title: str = Field(min_length=1)
    enable_profile: bool
    max_items: int = Field(default=0, ge=0)

    @field_validator("title")
    @classmethod
    def _title_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Title cannot be blank")
        return value


class StreamProfileFieldsOut(ResponseBase):
    """Fields for responses: no validators, no constraints."""

    id: int
    collection_id: int
    overwrite_collection_title: Optional[str] = Field(exclude=True)
    collection_title: str = Field(validation_alias=AliasPath("collection", "title"), exclude=True)
    enable_profile: bool
    max_items: int
    sites: list[StreamSiteSettingsRead]
    """The profile's settings on each Site it has saved them for."""
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def effective_title(self) -> str:
        return self.overwrite_collection_title or self.collection_title
