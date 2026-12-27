from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Optional

from sqlalchemy import JSON, Date, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db import Base

if TYPE_CHECKING:
    from .StreamProfileBase import StreamProfileBase


class StreamProfileFilter(Base):
    """One line of a stream profile's Which episodes, read like a Download Profile's
    (``backend.services.stream_filters``): each line only sees the episodes the lines above it let through."""

    __tablename__ = "stream_profile_filters"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    stream_profile_id: Mapped[int] = mapped_column(ForeignKey("stream_profiles.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(comment="Order of the line within the profile, from 0")
    action: Mapped[str] = mapped_column(String(16), comment="skip or only")
    field: Mapped[str] = mapped_column(String(16), comment="title, description, duration, seasons or published")
    pattern: Mapped[Optional[str]] = mapped_column(
        comment="The regular expression of a title or description line; a leading (?i) ignores case",
    )
    duration_operator: Mapped[Optional[str]] = mapped_column(String(16), comment="shorter or longer, for a duration line")
    duration_seconds: Mapped[Optional[int]]
    season_slugs: Mapped[Optional[list[str]]] = mapped_column(JSON, comment="The season slugs of a seasons line")
    include_upcoming: Mapped[bool] = mapped_column(
        default=False, server_default="0", comment="A seasons line adds each new season to its slugs",
    )
    days: Mapped[Optional[int]] = mapped_column(comment="A published line: the last N days")
    count: Mapped[Optional[int]] = mapped_column(comment="A published line: the latest N episodes")
    starting_from: Mapped[Optional[date]] = mapped_column(Date, comment="A published line: published since this day")
    until: Mapped[Optional[date]] = mapped_column(Date, comment="A published line: published on or before this day")

    profile: Mapped["StreamProfileBase"] = relationship(back_populates="filters")

    # What a Download Profile's lines have that a stream profile's never use, for the walk they share.
    episode_types = None

    def __repr__(self) -> str:
        return f"<StreamProfileFilter(id={self.id}, action={self.action}, field={self.field})>"
