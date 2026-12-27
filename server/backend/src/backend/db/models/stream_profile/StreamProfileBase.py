from datetime import datetime
from typing import Optional, TYPE_CHECKING

from sqlalchemy import func, ForeignKey, JSON
from sqlalchemy.ext.mutable import MutableList
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.db import Base
from backend.db.datetime_types import UTCDateTime
from backend.types.stream_profile_types import StreamMediaKind, StreamProfileType
from backend.utils.helpers import generate_stream_profile_token

if TYPE_CHECKING:
    from backend.db.models import Collection
    from .StreamProfileSite import StreamProfileSite


class StreamProfileBase(Base):
    __tablename__ = "stream_profiles"
    __mapper_args__ = {
        "polymorphic_on": "type",
        "polymorphic_identity": StreamProfileType.BASE.value,
    }

    # Whether an episode needs every media in ``media_kinds``, as an app gets an address for each (RSS);
    # a profile that plays one of them at a time needs only one.
    plays_every_media_kind = True
    # Whether the profile can stream episodes straight from their Site, and choose to pass that stream through
    # VODLoft; one that cannot only offers downloads.
    streams_from_site = True
    # Whether the profile chooses how it serves video, as an RSS feed's video output does.
    video_outputs = False
    # Whether a new profile offers live episodes where its Site streams them, as a TV channel does.
    live_by_default = False

    # Columns
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    type: Mapped[str]
    collection_id: Mapped[int] = mapped_column(ForeignKey("collections.id"), index=True)
    overwrite_collection_title: Mapped[Optional[str]] = mapped_column(nullable=True, default=None)
    enable_profile: Mapped[bool] = mapped_column(default=True)
    # Secret path segment identifying this profile's feed/media routes. Stays
    # constant across edits to the (user-editable, purely informational)
    # feed_url so the feed keeps working even if that text is changed; can be
    # rotated via the regenerate-token endpoint to invalidate a leaked URL.
    token: Mapped[str] = mapped_column(
        unique=True, index=True, default=generate_stream_profile_token
    )

    max_items: Mapped[int] = mapped_column(default=0, server_default="0", comment="The most episodes offered, newest first; 0 offers every one")
    # Live episodes played from the Site that stay playable from there until their final download lands.
    live_episode_handoff_ids: Mapped[list[int]] = mapped_column(
        MutableList.as_mutable(JSON),
        default=list,
        server_default="[]",
        nullable=False,
    )

    owner_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, default=None,
        comment="The user whose feed this is; only they and those who manage every Stream Profile see it",
    )

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    collection: Mapped["Collection"] = relationship(back_populates="stream_profiles")
    sites: Mapped[list["StreamProfileSite"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin",
        order_by="StreamProfileSite.id",
    )
    """What the profile does on each Site of its collection (``backend.services.stream_profile_sites``)."""

    def media_kinds(self, settings: "StreamProfileSite") -> tuple[StreamMediaKind, ...]:
        """What the profile serves of each episode of a Site with these settings, its main media first."""
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"<StreamProfileBase(id={self.id}, type={self.type}, enable_profile={self.enable_profile}, created_at={self.created_at}, updated_at={self.updated_at})>"