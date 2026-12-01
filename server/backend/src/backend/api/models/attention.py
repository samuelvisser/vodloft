"""Needs attention on Home."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from backend.api.models.base import RequestBase, ResponseBase
from backend.types.happenings import Happening, Severity


class AttentionRead(ResponseBase):
    """An open state: true until someone fixes or answers it."""

    id: int
    kind: Happening
    severity: Severity
    title: str
    body: str
    url: str | None
    collection_id: int | None
    data: dict[str, Any]
    """What its card shows besides its text, by kind, such as the episode a keep question is about."""
    may_put_off: bool
    opened_at: datetime


class AttentionPutOff(RequestBase):
    """Later hides it for a week; dismiss hides it for as long as it is open."""

    until: Literal["later", "dismiss"]
