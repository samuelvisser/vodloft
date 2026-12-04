from __future__ import annotations

from typing import Literal

from backend.api.models.base import ResponseBase
from backend.api.models.operations import TaskOperationRead
from backend.api.models.toasts import ToastRead


class FrontendPullData(ResponseBase):
    """Live execution state delivered through the single frontend polling pipeline."""

    operations: list[TaskOperationRead]
    toasts: list[ToastRead]
    """How things the viewer started ended, that no page of theirs has shown yet."""


class FrontendPullAPIRead(ResponseBase):
    """One generic execution snapshot and the cadence the frontend should use next."""

    app_version: str
    build_id: str = ""
    """The Docker build running, which an open page compares with its own to reload after a new deploy."""
    mode: Literal["slow", "fast"]
    data: FrontendPullData
