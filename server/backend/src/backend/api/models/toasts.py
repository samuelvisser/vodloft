"""Toasts: how something a person started ended, shown to them once."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field

from backend.api.models.base import RequestBase, ResponseBase
from backend.types.happenings import Happening, Severity


class ToastRead(ResponseBase):
    """An event of a toast kind that its person has not seen yet."""

    id: int
    kind: Happening = Field(validation_alias="event")
    severity: Severity
    title: str
    body: str
    url: str | None
    data: dict[str, Any]
    """What its buttons need, by kind, such as a Quick download's file."""
    occurred_at: datetime


class ToastsSeen(RequestBase):
    """The toasts a page has shown."""

    ids: list[int] = Field(min_length=1, max_length=100)
