"""How yt-dlp fetches, on each site, what that site's contract says it has: one implementation per site VODLoft
treats its own way, and ``OtherSitesImplementation`` for every other site. Each answers for the section types of its
site's contract by their keys. Only the yt-dlp Source uses them."""
from __future__ import annotations

from .artists import BandcampImplementation, SoundCloudImplementation
from .curiositystream import CuriosityStreamImplementation
from .dailymotion import DailymotionImplementation
from .dropout import DropoutImplementation
from .facebook import FacebookImplementation
from .kick import KickImplementation
from .nebula import NebulaImplementation
from .niconico import NiconicoImplementation
from .odysee import OdyseeImplementation
from .other_sites import OtherSitesImplementation, YtDlp
from .patreon import PatreonImplementation
from .peertube import PeerTubeImplementation
from .reddit import RedditImplementation
from .rumble import RumbleImplementation
from .tiktok import TikTokImplementation
from .twitch import TwitchImplementation
from .vimeo import VimeoImplementation
from .youtube import YouTubeImplementation

IMPLEMENTATIONS: dict[str, type[OtherSitesImplementation]] = {implementation.key: implementation for implementation in (
    YouTubeImplementation, TwitchImplementation, TikTokImplementation, SoundCloudImplementation, BandcampImplementation,
    NebulaImplementation, CuriosityStreamImplementation, DropoutImplementation, NiconicoImplementation,
    DailymotionImplementation, KickImplementation, OdyseeImplementation, PeerTubeImplementation, PatreonImplementation,
    VimeoImplementation, FacebookImplementation, RedditImplementation, RumbleImplementation,
)}

# The extractors whose video ids are slugs as they are (``own_slugs``).
OWN_SLUG_EXTRACTORS = tuple(
    implementation.own_slugs for implementation in IMPLEMENTATIONS.values() if implementation.own_slugs
)

__all__ = ["IMPLEMENTATIONS", "OWN_SLUG_EXTRACTORS", "OtherSitesImplementation", "YtDlp"]
