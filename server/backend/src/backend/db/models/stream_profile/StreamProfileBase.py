from datetime import datetime
from typing import Optional, TYPE_CHECKING

from sqlalchemy import Column, false, func, ForeignKey, JSON, String, Table
from sqlalchemy.ext.mutable import MutableList
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.db import Base
from backend.db.datetime_types import UTCDateTime
from backend.types.stream_profile_types import StreamMediaKind, StreamProfileScope, StreamProfileType
from backend.utils.helpers import generate_stream_profile_password, generate_stream_profile_token

if TYPE_CHECKING:
    from backend.db.models import Collection
    from .StreamProfileFilter import StreamProfileFilter
    from .StreamProfileSite import StreamProfileSite


stream_profile_collections = Table(
    "stream_profile_collections",
    Base.metadata,
    Column("stream_profile_id", ForeignKey("stream_profiles.id", ondelete="CASCADE"), primary_key=True),
    Column("collection_id", ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True, index=True),
    comment="The collections a stream profile with the collections scope covers",
)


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
    scope: Mapped[str] = mapped_column(
        String(16), default=StreamProfileScope.COLLECTION.value, server_default=StreamProfileScope.COLLECTION.value,
        comment="Which collections the profile covers: a StreamProfileScope value",
    )
    collection_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("collections.id"), index=True, comment="The one collection of the collection scope",
    )
    site_key: Mapped[Optional[str]] = mapped_column(
        ForeignKey("sites.key"), comment="The Site whose episodes the site scope covers",
    )
    title: Mapped[Optional[str]] = mapped_column(
        comment="The profile's name in apps; empty for one collection named after that collection",
    )
    enable_profile: Mapped[bool] = mapped_column(default=True)
    # Secret path segment identifying this profile's feed/media routes. Stays
    # constant across edits to the (user-editable, purely informational)
    # feed_url so the feed keeps working even if that text is changed; can be
    # rotated via the regenerate-token endpoint to invalidate a leaked URL.
    token: Mapped[str] = mapped_column(
        unique=True, index=True, default=generate_stream_profile_token
    )
    require_sign_in: Mapped[bool] = mapped_column(
        default=False, server_default=false(),
        comment="Apps open the profile with its user name and password (HTTP Basic), not by its address alone",
    )
    sign_in_username: Mapped[str] = mapped_column(
        String(64), default="vodloft", server_default="vodloft",
        comment="The user name apps sign in to the profile with",
    )
    sign_in_password: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, default=generate_stream_profile_password,
        comment="The password apps sign in to the profile with; VODLoft makes it, so it is no password of the user's",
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
    collection: Mapped[Optional["Collection"]] = relationship(back_populates="stream_profiles")
    chosen_collections: Mapped[list["Collection"]] = relationship(
        secondary=stream_profile_collections, order_by="Collection.id",
    )
    """The collections of the collections scope; the other scopes find theirs (``backend.services.stream_profile_scope``)."""
    filters: Mapped[list["StreamProfileFilter"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin",
        order_by="StreamProfileFilter.position",
    )
    sites: Mapped[list["StreamProfileSite"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin",
        order_by="StreamProfileSite.id",
    )
    """What the profile does on each Site of its collection (``backend.services.stream_profile_sites``)."""

    @property
    def effective_title(self) -> str:
        """What apps call the profile: its own title, or the name of its one collection."""
        if self.title:
            return self.title
        if self.scope == StreamProfileScope.COLLECTION.value and self.collection is not None:
            return self.collection.title
        return ""

    @property
    def chosen_collection_ids(self) -> list[int]:
        """The collections the user chose: the one of the collection scope, or those of the collections scope."""
        if self.scope == StreamProfileScope.COLLECTION.value:
            return [self.collection_id] if self.collection_id is not None else []
        return [collection.id for collection in self.chosen_collections]

    def media_kinds(self, settings: "StreamProfileSite") -> tuple[StreamMediaKind, ...]:
        """What the profile serves of each episode of a Site with these settings, its main media first."""
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"<StreamProfileBase(id={self.id}, type={self.type}, scope={self.scope}, enable_profile={self.enable_profile}, created_at={self.created_at}, updated_at={self.updated_at})>"