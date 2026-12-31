from datetime import datetime, timezone
from typing import Optional, TYPE_CHECKING

from .MediaItemBase import MediaItemBase
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import Boolean, ForeignKey, Index, PrimaryKeyConstraint, UniqueConstraint, func, text
from sqlalchemy.ext.hybrid import hybrid_property

from backend.types.media_types import MediaType
from backend.db.mixins.HasMetadataMixin import HasMetadataMixin
from backend.db.mixins.HasTaskResourcesMixin import HasTaskResourcesMixin
from backend.db.mixins.MediaContentMetadataMixin import MediaContentMetadataMixin
from backend.utils.episode import EpisodeIdentifierInfo
from backend.utils.episode_publication_timing import (
    LAST_KNOWN_PENDING_META_KEY,
    RECORDED_PUBLISHED_FINAL_META_KEY,
    TRUSTED_LIVE_ENDED_META_KEY,
    TRUSTED_PUBLISHED_FINAL_META_KEY,
    last_known_pending_from_meta,
    recorded_published_final_from_meta,
    safe_live_ended_from_meta,
    safe_published_final_from_meta,
)

if TYPE_CHECKING:
    from backend.db.models import Collection, Season, Site

# A Download Profile does not recreate a download record the user deleted.
DOWNLOAD_DISMISSED_META_PREFIX = "download_dismissed.local_media_profile."


class Episode(
    MediaItemBase,
    MediaContentMetadataMixin,
    HasMetadataMixin,
    HasTaskResourcesMixin,
):
    __tablename__ = "media_items_episode"
    __mapper_args__ = { "polymorphic_identity": MediaType.EPISODE.value, "polymorphic_load": "selectin"}
    __task_resource_types__ = ("episode",)
    __table_args__ = (
        UniqueConstraint("collection_id", "index", name="uq_episode_collection_index"),
        UniqueConstraint("collection_id", "episode_identifier", name="uq_unique_episode_identifier_per_collection"),
        # A video can be in several seasons of a collection, as a track is on several albums, but once in each.
        UniqueConstraint("season_id", "source_slug", name="uq_episode_season_source_slug"),
        Index(
            "ix_media_items_episode_collection_published_id",
            "collection_id",
            "published_date",
            "id",
        ),
        # A list of every season's episodes shows each video once.
        Index("ix_media_items_episode_collection_source_slug", "collection_id", "source_slug"),
        Index(
            "ix_media_items_episode_collection_publish_status",
            "collection_id",
            "publish_status",
        ),
        Index(
            "ix_media_items_episode_season_index_id",
            "season_id",
            "index",
            "id",
        ),
        Index(
            "ix_media_items_episode_unfinished_metadata_status",
            "publish_status",
            sqlite_where=text("metadata_is_final = 0"),
            postgresql_where=text("NOT metadata_is_final"),
        ),
        PrimaryKeyConstraint("id", "collection_id", name="pk_episodes"),
    )

    # Fields
    id: Mapped[int] = mapped_column(ForeignKey("media_items.id", ondelete="CASCADE"), primary_key=True)
    collection_id: Mapped[int] = mapped_column(ForeignKey("collections.id"),primary_key=True,)
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id"))
    index: Mapped[int]
    extra_index: Mapped[Optional[int]] = mapped_column(
        comment="VODLoft's number for an extra: an episode of an Extras season or of a type other than ep. "
                "Extras are numbered in the order of their index, and an extra keeps its number",
    )
    episode_identifier: Mapped[str] = mapped_column(comment="Unique identifier that is used to identify the episode within the collection")
    site_number: Mapped[Optional[str]] = mapped_column(comment="The episode number as its Site writes it, such as 2460.10 on The Daily Wire; empty on most Sites")
    slug: Mapped[str] = mapped_column(index=True, unique=True)
    source_slug: Mapped[str] = mapped_column(
        default=lambda context: context.get_current_parameters()["slug"],
        comment="The episode's own slug at its Source. It is the slug, unless another collection's episode already had that",
    )
    author_name: Mapped[Optional[str]] = mapped_column(comment="Who uploaded the episode, as the Source names them")
    publish_status: Mapped[str]
    metadata_is_final: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="1",
    )
    metadata_refreshed_at: Mapped[Optional[datetime]] = mapped_column(
        comment="When VODLoft last looked the episode up at its Source, by a refresh or a manual Refresh now",
    )
    video_url: Mapped[Optional[str]]
    audio_url: Mapped[Optional[str]]
    sharing_url: Mapped[str]
    site_key: Mapped[Optional[str]] = mapped_column(
        ForeignKey("sites.key"), index=True,
        comment="The Site the episode's video is on, which is not always the collection's: a custom collection holds "
                "links of several Sites. Filled in the background for older episodes",
    )
    chosen_tag: Mapped[Optional[str]] = mapped_column(
        comment="The episode type set by hand, which VODLoft keeps instead of its Site's; None follows the Site",
    )
    site_tag: Mapped[Optional[str]] = mapped_column(
        comment="The type the episode's Site gave it, while it has one set by hand",
    )
    went_live_date: Mapped[Optional[datetime]]
    published_date: Mapped[Optional[datetime]]
    scheduled_date: Mapped[Optional[datetime]]
    part_of: Mapped[Optional[str]] = mapped_column(
        comment="The Source's slug of the video the episode is one part of, when its collection splits videos by chapter",
    )
    part_start: Mapped[Optional[float]] = mapped_column(comment="Where the part starts in its video, in seconds")
    part_end: Mapped[Optional[float]] = mapped_column(comment="Where the part ends in its video, in seconds")
    from_link_season: Mapped[bool] = mapped_column(
        default=False, server_default="0",
        comment="Added because a playlist that is a season lists it, not the collection's own link",
    )
    left_collection: Mapped[bool] = mapped_column(
        default=False, server_default="0",
        comment=(
            "Left the collection on its own, such as a second copy of a video or one a playlist no longer lists; "
            "downloaded files are kept until the Home page's question is answered"
        ),
    )

    # Relationships
    collection: Mapped["Collection"] = relationship(back_populates="episodes")
    season: Mapped["Season"] = relationship(back_populates="episodes")
    site: Mapped[Optional["Site"]] = relationship()

    @hybrid_property
    def video_slug(self) -> str:
        """The Source's slug of the video the episode comes from: the whole video's, for a part of one."""
        return self.part_of or self.source_slug

    @video_slug.inplace.expression
    @classmethod
    def _video_slug_expression(cls):
        return func.coalesce(cls.part_of, cls.source_slug)

    @property
    def safe_live_ended(self) -> datetime | None:
        """Trusted observed end of LIVE, or None when VODLoft cannot prove it."""
        return safe_live_ended_from_meta(
            self.get_meta(TRUSTED_LIVE_ENDED_META_KEY)
        )

    @property
    def safe_published_final(self) -> datetime | None:
        """Trusted observed transition to PUBLISHED_FINAL, or None if unknown."""
        return safe_published_final_from_meta(
            self.get_meta(TRUSTED_PUBLISHED_FINAL_META_KEY)
        )

    @property
    def last_known_pending(self) -> datetime | None:
        """Last pending observation preserved when monitoring continuity was lost."""
        return last_known_pending_from_meta(
            self.get_meta(LAST_KNOWN_PENDING_META_KEY)
        )

    @property
    def recorded_published_final(self) -> datetime | None:
        """First time VODLoft recorded this lifecycle as PUBLISHED_FINAL."""
        return recorded_published_final_from_meta(
            self.get_meta(RECORDED_PUBLISHED_FINAL_META_KEY)
        )

    @property
    def episode_identifier_info(self) -> EpisodeIdentifierInfo:
        return EpisodeIdentifierInfo.from_identifier(self.episode_identifier)

    @property
    def episode_type(self) -> str | None:
        return self.episode_identifier_info.type

    @property
    def episode_extra_type(self) -> str | None:
        return self.episode_identifier_info.extra_type

    @property
    def episode_number(self) -> str | None:
        return self.episode_identifier_info.episode_number

    @property
    def episode_sub_number(self) -> str | None:
        return self.episode_identifier_info.sub_episode_number

    @property
    def episode_label(self) -> str:
        return self.episode_identifier_info.label

    def download_dismissed(self, local_media_profile_id: int) -> bool:
        """Whether the user deleted this episode's download record for the Local Media Profile."""
        return self.get_meta(f"{DOWNLOAD_DISMISSED_META_PREFIX}{local_media_profile_id}") is not None

    def set_download_dismissed(self, local_media_profile_id: int, dismissed: bool) -> None:
        key = f"{DOWNLOAD_DISMISSED_META_PREFIX}{local_media_profile_id}"
        if dismissed:
            self.set_meta(key, datetime.now(timezone.utc).isoformat())
        elif self.get_meta(key) is not None:
            self.set_meta(key, None)

    def __repr__(self) -> str:
        return f"<Episode(id={self.id}, slug={self.slug}, collection_id={self.collection_id}, title={self.title}, created_at={self.created_at}, updated_at={self.updated_at})>"
