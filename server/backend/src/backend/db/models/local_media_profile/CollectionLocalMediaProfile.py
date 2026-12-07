from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Column, ForeignKey, String, Table, Text, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db import Base
from backend.db.mixins.HasMetadataMixin import HasMetadataMixin

from backend.types.local_media_profile_types import CollectionLocalMediaProfileScope, EpisodeNfo, LocalMediaProfileType

from .LocalMediaProfileBase import LocalMediaProfileBase

if TYPE_CHECKING:
    from backend.db.models import Collection, Creator


local_media_profile_creators = Table(
    "local_media_profile_creators",
    Base.metadata,
    Column("local_media_profile_id", ForeignKey("local_media_profiles_collection.id", ondelete="CASCADE"), primary_key=True),
    Column("creator_id", ForeignKey("creators.id", ondelete="CASCADE"), primary_key=True, index=True),
    comment="The creators a Collection Local Media Profile limited to its chosen ones is offered for",
)

local_media_profile_collections = Table(
    "local_media_profile_collections",
    Base.metadata,
    Column("local_media_profile_id", ForeignKey("local_media_profiles_collection.id", ondelete="CASCADE"), primary_key=True),
    Column("collection_id", ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True, index=True),
    comment="The collections a Collection Local Media Profile limited to its chosen ones is offered for",
)


class CollectionLocalMediaProfile(LocalMediaProfileBase, HasMetadataMixin):
    __tablename__ = "local_media_profiles_collection"
    __metadata_parent_table__ = "local_media_profiles"
    __mapper_args__ = {"polymorphic_identity": LocalMediaProfileType.COLLECTION.value}

    id: Mapped[int] = mapped_column(
        ForeignKey("local_media_profiles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    collection_scope: Mapped[str] = mapped_column(
        default=CollectionLocalMediaProfileScope.PODCAST_AND_SERIES.value,
        server_default=CollectionLocalMediaProfileScope.PODCAST_AND_SERIES.value,
        nullable=False,
    )

    # None inherits the system default; explicit booleans override it.
    download_collection_assets: Mapped[bool | None] = mapped_column(nullable=True)
    show_nfo: Mapped[bool] = mapped_column(
        default=False, server_default=false(), nullable=False,
        comment="Write tvshow.nfo in the collection's folder and season.nfo in each season's folder",
    )
    episode_nfo: Mapped[str] = mapped_column(
        String(16), default=EpisodeNfo.EPISODE.value, server_default=EpisodeNfo.EPISODE.value, nullable=False,
        comment="What each episode's NFO file and embedded metadata call it: episode or music_video",
    )
    episode_title_template: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="A Jinja template for each episode's title in its NFO and embedded metadata",
    )
    episode_description_template: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="A Jinja template for each episode's description in its NFO and embedded metadata",
    )

    limited_to_chosen: Mapped[bool] = mapped_column(
        default=False, server_default=false(), nullable=False,
        comment="Only offered for its chosen creators and collections, rather than for every collection",
    )
    chosen_creators: Mapped[list["Creator"]] = relationship(
        secondary=local_media_profile_creators, passive_deletes=True, lazy="selectin", order_by="Creator.id",
    )
    """Every collection of these creators is offered the profile while it is limited to its chosen ones."""
    chosen_collections: Mapped[list["Collection"]] = relationship(
        secondary=local_media_profile_collections, passive_deletes=True, lazy="selectin", order_by="Collection.id",
    )

    @property
    def creator_ids(self) -> list[int]:
        return [creator.id for creator in self.chosen_creators]

    @property
    def collection_ids(self) -> list[int]:
        return [collection.id for collection in self.chosen_collections]

    @property
    def indexing_values(self):
        from backend.utils.custom_index import get_indexing_value_definitions
        return get_indexing_value_definitions(self)

