from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from .StreamProfileBase import StreamProfileBase
from .StreamProfileSite import StreamProfileSite
from backend.types.local_media_profile_types import PreferredFormat
from backend.types.stream_profile_types import RSS_OUTPUT_MODE_MEDIA_KINDS, StreamMediaKind, StreamProfileType


class RssStreamProfile(StreamProfileBase):
    __tablename__ = "stream_profiles_rss"
    __mapper_args__ = {"polymorphic_identity": StreamProfileType.RSS.value}

    video_outputs = True

    id: Mapped[int] = mapped_column(
        ForeignKey("stream_profiles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    feed_url: Mapped[str]

    def media_kinds(self, settings: StreamProfileSite) -> tuple[StreamMediaKind, ...]:
        if settings.preferred_format == PreferredFormat.FORMAT_AUDIO_ONLY.value:
            return ("audio",)
        return RSS_OUTPUT_MODE_MEDIA_KINDS.get(settings.video_output_mode, ("mp4",))

    def __repr__(self) -> str:
        return (
            f"<RssStreamProfile(id={self.id}, feed_url={self.feed_url}, "
            f"max_items={self.max_items}, "
            f"enable_profile={self.enable_profile}, created_at={self.created_at}, "
            f"updated_at={self.updated_at})>"
        )
