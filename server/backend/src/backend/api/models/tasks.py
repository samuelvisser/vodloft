from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import AliasPath, Field, computed_field

from backend.api.models.base import ResponseBase
from backend.api.models.pagination import CursorPageRead
from backend.api.models.source import NamesAPIRead
from backend.types.resource_names import RESOURCE_NAMES


class TaskDefinitionRead(ResponseBase):
    id: int
    key: str
    title: str
    description: Optional[str]
    allowed_resource_types: Optional[list[str]]
    default_max_retries: Optional[int]


class TaskRunWaitStateRead(ResponseBase):
    reason: str
    message: Optional[str] = None
    until: Optional[float] = None


class TaskLedgerEntryRead(ResponseBase):
    """Durable execution facts for one canonical TaskRun."""

    id: int
    definition_key: str = Field(validation_alias=AliasPath("definition", "key"))
    definition_title: str = Field(validation_alias=AliasPath("definition", "title"))
    resource_type: str
    resource_id: Optional[int]
    status: str
    progress: Optional[int]
    wait_state: Optional[TaskRunWaitStateRead] = None
    message: Optional[str]
    last_error: Optional[str]
    inputs: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasPath("meta", "inputs"),
    )
    result: Optional[dict[str, Any]]
    attempt_count: int
    max_retries: int
    next_retry_at: Optional[datetime]
    started_at: Optional[datetime]
    finished_at: Optional[datetime]
    runtime_ms: Optional[int]
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def resource_names(self) -> Optional[NamesAPIRead]:
        """What the resource type is called, such as collection; none for a type VODLoft has no word for."""
        names = RESOURCE_NAMES.get(self.resource_type)
        return NamesAPIRead.model_validate(names) if names is not None else None


class TaskLedgerPageRead(CursorPageRead[TaskLedgerEntryRead]):
    total: int
    can_hide_empty: bool = Field(
        description="Whether the task names what its runs find, so the log can leave out the runs that found nothing.",
    )

