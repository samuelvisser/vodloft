from __future__ import annotations

from backend.api.models.base import RequestBase, ResponseBase
from backend.types.collection_health_types import HealthIssueKind


class HealthCheckAPIRead(ResponseBase):
    kind: HealthIssueKind
    title: str
    """What it checks, in words."""
    on: bool


class HealthChecksAPIRead(ResponseBase):
    """The checks of the collection health check, and which are on."""

    checks: list[HealthCheckAPIRead]
    dismissed: int
    """How many suggestions the user dismissed for good, or put off for now."""


class HealthCheckAPIUpdate(RequestBase):
    on: bool
