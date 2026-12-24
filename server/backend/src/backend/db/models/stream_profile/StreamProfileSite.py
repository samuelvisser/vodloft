from typing import Optional, TYPE_CHECKING

from sqlalchemy import ForeignKey, JSON, UniqueConstraint
from sqlalchemy.ext.mutable import MutableList
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db import Base

if TYPE_CHECKING:
    from .StreamProfileBase import StreamProfileBase


class StreamProfileSite(Base):
    """What a stream profile does with the episodes of one of its collection's Sites, such as streaming YouTube's
    and serving Vimeo's from their downloads. Every setting whose choices come from a Site is kept here, one row per
    Site, also when the form shows it once for every Site."""

    __tablename__ = "stream_profile_sites"
    __table_args__ = (UniqueConstraint("stream_profile_id", "site_key", name="uq_stream_profile_site"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    stream_profile_id: Mapped[int] = mapped_column(
        ForeignKey("stream_profiles.id", ondelete="CASCADE"), index=True,
    )
    site_key: Mapped[str] = mapped_column(ForeignKey("sites.key"), comment="The Site these settings are for")
    use_downloads: Mapped[bool] = mapped_column(comment="Serve the Site's episodes from their downloads")
    use_source_stream: Mapped[bool] = mapped_column(
        comment="Stream the Site's episodes straight from it when they are not downloaded; only where the Site streams",
    )
    stream_live_episodes: Mapped[bool] = mapped_column(default=False, comment="Offer the Site's episodes while they are live")
    proxy_source_stream: Mapped[bool] = mapped_column(
        default=True, comment="Pass the Site's stream on through VODLoft instead of sending apps to the Site",
    )
    prefer_exact_match: Mapped[bool] = mapped_column(
        default=False, comment="Stream from the Site when the preferred resolution is not downloaded, even if another one is",
    )
    preferred_format: Mapped[str] = mapped_column(
        comment="The format to serve: which download to choose, and whether to stream audio or video from the Site",
    )
    video_output_mode: Mapped[Optional[str]] = mapped_column(
        comment="How an RSS feed serves the Site's video: an RssVideoOutputMode value; empty for audio and other types",
    )
    ep_id_type_list: Mapped[list[str]] = mapped_column(
        MutableList.as_mutable(JSON), comment="The episode types of the Site the profile offers",
    )

    profile: Mapped["StreamProfileBase"] = relationship(back_populates="sites")

    def __repr__(self) -> str:
        return (
            f"<StreamProfileSite(stream_profile_id={self.stream_profile_id}, site_key={self.site_key}, "
            f"use_downloads={self.use_downloads}, use_source_stream={self.use_source_stream}, "
            f"preferred_format={self.preferred_format}, video_output_mode={self.video_output_mode})>"
        )
