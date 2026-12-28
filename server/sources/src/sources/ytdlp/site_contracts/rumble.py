from ...contract import (
    VIDEO_TAGS,
    EpisodeTag,
    ListOrder,
    Names,
    RssEpisodeType,
    SectionRole,
)
from .feed_section_type import YtdlpFeedSectionType
from .other_sites import OtherSites


class Rumble(OtherSites):
    key, name = "rumble", "Rumble"
    initials = "RU"
    domains = ("rumble.com",)
    pitch = "Channels and videos"
    creators = True
    # VODLoft lists a channel's videos newest first, as Rumble shows them.
    list_order = ListOrder.NEWEST_FIRST
    # Rumble tells its Shorts and livestreams apart from its videos.
    episode_tags = (
        *VIDEO_TAGS,
        EpisodeTag("short", "Short", "A Rumble Short", Names("short", "shorts"), selected_by_default=False, rss_episode_type=RssEpisodeType.BONUS),
        EpisodeTag(
            "livestream", "Livestream", "A livestream: upcoming, live now or finished. Finishing does not change the tag.",
            Names("livestream", "livestreams"),
        ),
    )
    # A channel's Videos, Live and Shorts tabs.
    section_types = (
        YtdlpFeedSectionType("videos", Names("video", "videos"), "videos"),
        YtdlpFeedSectionType("shorts", Names("short", "shorts"), "shorts", role=SectionRole.SHORT, episode_tag="short"),
        YtdlpFeedSectionType(
            "live", Names("livestream", "livestreams"), "livestreams", role=SectionRole.LIVE, episode_tag="livestream",
        ),
    )
