from datetime import datetime, timezone
from typing import List, Optional, TYPE_CHECKING

from sqlalchemy import JSON, ForeignKey, String, and_, false, func
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db import Base
from backend.db.datetime_types import UTCDateTime, utc_datetime
from backend.types.media_types import MediaType

if TYPE_CHECKING:
    from backend.db.models.CreatorTier import CreatorTier
    from backend.db.models.media_download import MediaDownloadBase


class MediaItemBase(Base):
    """Polymorphic VODLoft identity for a downloadable media placement."""

    __tablename__ = "media_items"
    __mapper_args__ = {
        "polymorphic_on": "type",
        "polymorphic_identity": MediaType.BASE.value,
    }

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(index=True, unique=True)
    source_key: Mapped[str] = mapped_column(index=True, comment="Id of the Source this comes from, as registered in sources")
    type: Mapped[str]
    drm_protected: Mapped[bool] = mapped_column(
        default=False, server_default=false(), comment="The media is protected by DRM and cannot be downloaded",
    )
    unplayable_formats: Mapped[bool] = mapped_column(
        default=False, server_default=false(),
        comment="yt-dlp found no playable formats for the media for another reason than DRM",
    )
    """yt-dlp found no playable formats without --allow-unplayable-formats, though the media is not protected by DRM.
    Only a Collection whose own yt-dlp options allow unplayable formats finds this out, and downloads it with them."""
    access: Mapped[Optional[str]] = mapped_column(
        String(40), comment="Key of the Source's Access the media needs, such as NPO Plus or a channel membership",
    )
    creator_tier_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("creator_tiers.id", ondelete="SET NULL"), index=True,
        comment="The creator's tier the media needs, when ``access`` is a tier creators on the Site set up themselves",
    )
    creator_tier: Mapped[Optional["CreatorTier"]] = relationship(lazy="selectin")
    access_refused_at: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime(), comment="When the Source last refused to give VODLoft the media for lack of its access",
    )
    access_check_at: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime(), index=True, comment="When VODLoft next checks whether locked media opened up",
    )
    access_checks: Mapped[int] = mapped_column(
        default=0, server_default="0", comment="How often VODLoft checked whether the locked media opened up",
    )
    removed_from_source: Mapped[bool] = mapped_column(
        default=False, server_default=false(), comment="The Source no longer has the media; downloaded files are kept",
    )
    retention_due_at: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime(),
        comment=(
            "While the Source no longer has the media: from when its Site's retention may have removed it, the least "
            "time the Site keeps media after publication, less a little leeway"
        ),
    )

    site_chapters: Mapped[Optional[list[dict]]] = mapped_column(
        JSON, nullable=True,
        comment="The video's chapters at its Site, as VODLoft last looked it up; None when it does not know them",
    )
    custom_chapters: Mapped[Optional[list[dict]]] = mapped_column(
        JSON, nullable=True,
        comment="The chapters set by hand in VODLoft, which the video has instead of its Site's; None follows the Site",
    )
    files_outdated: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=false(),
        comment="Its downloaded files may hold older information than VODLoft has now, until they are updated",
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.now(), onupdate=func.now()
    )

    downloads: Mapped[List["MediaDownloadBase"]] = relationship(
        back_populates="media", cascade="all, delete-orphan"
    )

    @property
    def chapters_in_use(self) -> Optional[list[dict]]:
        """The chapters the video has in VODLoft: the ones set by hand, or else its Site's; None when it knows none."""
        return self.custom_chapters if self.custom_chapters is not None else self.site_chapters

    @hybrid_property
    def removed_by_retention(self) -> bool:
        """The Site removed the media itself, as it removes all its media after a while (its retention): it left the
        Source once it was old enough for that. Media that leaves sooner is missing until then."""
        return (
            bool(self.removed_from_source) and self.retention_due_at is not None
            and utc_datetime(self.retention_due_at) <= datetime.now(timezone.utc)
        )

    @removed_by_retention.inplace.expression
    @classmethod
    def _removed_by_retention_expression(cls):
        return and_(
            cls.removed_from_source.is_(True), cls.retention_due_at.is_not(None),
            cls.retention_due_at <= datetime.now(timezone.utc),
        )

    def __repr__(self) -> str:
        return (
            f"<MediaItem(id={self.id}, type={self.type}, created_at={self.created_at}, updated_at={self.updated_at})>"
        )
