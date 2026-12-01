"""The Move action of a collection and of one episode."""
from __future__ import annotations

from typing import Optional

from pydantic import Field

from backend.api.models.base import RequestBase, ResponseBase
from backend.api.models.change_preview import ChangePreviewAPIRead
from backend.types.collection_types import EpisodeIdentifier


class MovePreviewAPIRead(ChangePreviewAPIRead):
    """What the Move action does to the collection: its effects are the videos that move, the episodes numbered
    again and what that does to the files of each Local Media Profile."""

    slug: str
    title: str
    type: str
    episode_identifier: EpisodeIdentifier
    seasons_plan: str
    """What the collection's settings make its seasons now, in words: why they move when no change was recorded."""
    renumber_offered: bool
    """Whether it can number its episodes again: not when it numbers them by date."""
    files_follow: bool
    """Files moved, so its files are renamed and their metadata rewritten also when it keeps its numbers."""


class ReconcileAPIIn(RequestBase):
    """Move the Moved videos of a collection or one episode to the seasons they belong in now."""

    renumber: dict[str, bool] = Field(default_factory=dict, max_length=200)
    """By collection slug, whether the collection numbers its episodes again; left out, it does."""
    fingerprint: Optional[str] = Field(default=None, max_length=64)
    """The preview the user agreed to; the move is refused when it would now do something else."""


class ReconcileAPIRead(ResponseBase):
    """Where the moved episode is now, for one episode's Move action."""

    episode_slug: Optional[str] = None
    collection_slug: Optional[str] = None
