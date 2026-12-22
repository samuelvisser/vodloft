from __future__ import annotations

import json
import math
import logging
import threading
import time
from concurrent.futures import Future

import requests
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Generic, TypeVar
from urllib.parse import parse_qs, urlsplit

from config import get_settings
from downloader.ytdlp import is_drm_message, is_unsupported_url_message

from progress_plan import PlanTracker

from ..contract import (
    AccountStatus, DeviceCode, SignInKind, SignInRejected,
    Chapter,
    ANY_DOMAIN, ApiKeyRejected, combined_tags, CreatorDetails, CreatorTier, SectionRef, EpisodePublishStatus, EpisodeTag, ItemRef, ItemRefresh, ApiQuotaShare, ApiStatus, QuickCheckCollection, QuickCheckCost, DownloadOptions, Feature, LinkKind, LinkPreview, LiveStream, MediaStream, MediaTracks, Playback, PlaybackKind, ProgramStatus,
    ResolvedLink, SearchResults, CollectionDetails, Site, SiteApiStatus, SiteSetting, Source, SourceProblem, SponsorBlockSegment, StreamMethod, UpgradeOffer, VideoDetails, VideoFormat, VideoFormats,
    link_host, on_domain,
)
from .. import pacing, site_accounts, site_api_keys, ytdlp_runner as runner
from . import sites, thumbnails, youtube_rss
from .embedded import embedded_link
from .site_contracts import CONTRACTS
from .site_implementations import IMPLEMENTATIONS, OtherSitesImplementation
from .site_implementations.youtube import collection_url, picture, pictures
from .youtube_api import ApiKeyError, Share, YouTubeApiClient, YouTubeApiError, key as api_key, mapping, quota
from .youtube_api.catalogue import Catalogue
from .youtube_api.client import MAX_RESULTS

logger = logging.getLogger(__name__)

GENERIC_SITE = "Other sites · best effort"
_CACHE_SECONDS = 300
# Pause between per-video lookups while listing a collection, so a large channel
# does not look like a scraper to the site.
_LISTING_PAUSE_SECONDS = 1.0
# How many new videos one yt-dlp run looks up while listing a collection. Starting yt-dlp takes longer than looking
# up a video, so a batch saves most of the time; the pause comes after each batch.
_LOOKUP_BATCH = 25
_UNAVAILABLE_TITLES = {"[Private video]", "[Deleted video]"}
# yt-dlp reports a livestream that is still live, upcoming or long finished alike.
# Where a video is in its life, as yt-dlp's live_status says. An upcoming video past its start is delayed.
_PUBLISH_STATUSES = {
    "is_upcoming": EpisodePublishStatus.SCHEDULED,
    "is_live": EpisodePublishStatus.LIVE,
    "post_live": EpisodePublishStatus.SOURCE_PROCESSING,
}
# What yt-dlp says about a video the site no longer has, such as a cancelled stream. A video
# blocked in this country, or one that needs signing in, is still there, unless it went private.
# So is one the site only would not show for now: YouTube puts its rate limit and captcha under
# "Video unavailable" too.
_GONE_ERRORS = ("video unavailable", "has been removed", "no longer available", "does not exist")
_STILL_THERE_ERRORS = ("country", "sign in", "--cookies", "members", "try again later", "rate-limited", "captcha")
_PRIVATE_ERRORS = ("private video", "this video is private")
# The same search within an hour is answered from memory, so going back to the results costs nothing.
_SEARCH_CACHE_SECONDS = 3600
# How many of a collection's newest videos a quick check through yt-dlp looks at, per tab.
_LATEST_COUNT = 15


def _site(info: dict, site: Site) -> str:
    """What a looked-up link says it is on: the name of its Site, such as SoundCloud, or that only yt-dlp's generic
    extractor reads it."""
    if str(info.get("extractor_key") or "") == "Generic":
        return GENERIC_SITE
    return site.name


def video_slug(info: dict) -> str:
    """The id yt-dlp gives the video, prefixed by its extractor except on YouTube."""
    extractor = str(info.get("extractor_key") or info.get("ie_key") or "").lower()
    video_id = str(info["id"])
    if extractor.startswith("youtube"):
        return video_id
    return f"{extractor or 'site'}-{video_id}"


def _published_at(info: dict) -> datetime | None:
    for key in ("release_timestamp", "timestamp"):
        if isinstance(info.get(key), (int, float)):
            return datetime.fromtimestamp(info[key], tz=timezone.utc)
    for key in ("release_date", "upload_date"):
        value = info.get(key)
        if isinstance(value, str) and len(value) == 8 and value.isdigit():
            return datetime.strptime(value, "%Y%m%d").replace(tzinfo=timezone.utc)
    return None


_OEMBED_URL = "https://www.youtube.com/oembed"
_OEMBED_TIMEOUT_SECONDS = 5
_SPONSORBLOCK_URL = "https://sponsor.ajay.app/api/skipSegments"
_SPONSORBLOCK_TIMEOUT_SECONDS = 15


def _feed(ref: mapping.YouTubeRef) -> dict[str, str]:
    """Which RSS feed lists a YouTube channel's or playlist's newest videos."""
    if ref.kind == "channel" and ref.tab == "videos":
        return {"channel_id": ref.value}
    return {"playlist_id": ref.value if ref.kind == "playlist" else ref.uploads_playlist(ref.value)}


def _feeds(ref: mapping.YouTubeRef, feeds: frozenset[str] | None) -> list[dict[str, str]]:
    """The RSS feeds that list the newest videos of a YouTube collection, of only ``feeds`` when given."""
    if feeds is None or ref.kind != "channel" or ref.tab != "videos":
        return [_feed(ref)]
    return [{"playlist_id": playlist_id} for playlist_id in ref.feed_playlists(ref.value, feeds)]


def _is_youtube(url: str) -> bool:
    host = link_host(url)
    return on_domain(host, "youtube.com") or host == "youtu.be"


def _youtube_video_id(url: str) -> str | None:
    """The id of the YouTube video a link is to, by whichever of its links, or None for any other link."""
    if not _is_youtube(url) or mapping.youtube_ref(url) is not None:
        return None
    from yt_dlp.extractor.youtube import YoutubeIE

    if YoutubeIE.suitable(url):
        return YoutubeIE.get_temp_id(url)
    # A video in a playlist, which yt-dlp looks up as the video alone.
    return (parse_qs(urlsplit(url).query).get("v") or [None])[0]


T = TypeVar("T")


class _SharedLookups(Generic[T]):
    """Lookups kept a while by link. Asking for one again reuses it, and asking for one that is still running waits
    for it instead of asking the Site again, such as Add collection asking for a link Add media is still looking up.
    A failed lookup is not kept: whoever waited for it gets its error, and the next ask tries again."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kept: dict[str, tuple[float, T]] = {}
        self._running: dict[str, Future[T]] = {}

    def kept(self, key: str) -> T | None:
        """The answer kept for the key, without asking for it."""
        with self._lock:
            found = self._kept.get(key)
        return found[1] if found is not None and time.monotonic() - found[0] < _CACHE_SECONDS else None

    def get(self, key: str, look_up: Callable[[], T], *, also_by: Callable[[T], str | None] = lambda _: None) -> T:
        """The answer for the key: kept, from the lookup running for it, or from ``look_up``, which then keeps it by
        ``also_by`` of the answer too, such as the link the Site answered at."""
        now = time.monotonic()
        with self._lock:
            self._kept = {kept: value for kept, value in self._kept.items() if now - value[0] < _CACHE_SECONDS}
            if key in self._kept:
                return self._kept[key][1]
            running = self._running.get(key)
            ours = None if running is not None else self._running.setdefault(key, Future())
        if ours is None:
            return running.result()
        try:
            value = look_up()
        except BaseException as exc:
            with self._lock:
                del self._running[key]
            ours.set_exception(exc)
            raise
        with self._lock:
            self._kept[key] = (now, value)
            if (other := also_by(value)) is not None:
                self._kept.setdefault(other, (now, value))
            del self._running[key]
        ours.set_result(value)
        return value


def _lookup_key(url: str) -> str:
    """What a lookup of the link is kept by: a YouTube video by its own link, so its short, live and shared links
    are one lookup."""
    video_id = _youtube_video_id(url)
    return mapping.video_url(video_id) if video_id else url


def _scheduled_at(info: dict) -> datetime | None:
    if info.get("live_status") == "is_upcoming" and isinstance(info.get("release_timestamp"), (int, float)):
        return datetime.fromtimestamp(info["release_timestamp"], tz=timezone.utc)
    return None


def _publish_status(info: dict) -> EpisodePublishStatus:
    status = _PUBLISH_STATUSES.get(info.get("live_status"), EpisodePublishStatus.PUBLISHED_FINAL)
    scheduled_at = _scheduled_at(info)
    if status is EpisodePublishStatus.SCHEDULED and scheduled_at is not None and scheduled_at < datetime.now(timezone.utc):
        return EpisodePublishStatus.DELAYED
    return status


def is_gone_message(message: str) -> bool:
    """Whether yt-dlp's error says the site no longer has the video."""
    message = message.lower()
    if any(text in message for text in _PRIVATE_ERRORS):
        return True
    return any(text in message for text in _GONE_ERRORS) and not any(text in message for text in _STILL_THERE_ERRORS)


def _drm_protected(info: dict) -> bool:
    """yt-dlp marks a video, or each of its formats, that is protected by DRM."""
    if info.get("_has_drm"):
        return True
    formats = [f for f in info.get("formats") or [] if isinstance(f, dict)]
    return bool(formats) and all(f.get("has_drm") for f in formats)


_CODECS = (("avc", "h264"), ("h264", "h264"), ("hev", "h265"), ("hvc", "h265"), ("h265", "h265"),
           ("vp09", "vp9"), ("vp9", "vp9"), ("av01", "av1"), ("av1", "av1"))


def _codec(vcodec: str) -> str:
    name = vcodec.lower()
    for prefix, codec in _CODECS:
        if name.startswith(prefix):
            return codec
    return name.split(".")[0]


def _format_size(entry: dict, duration) -> int | None:
    size = entry.get("filesize") or entry.get("filesize_approx")
    if isinstance(size, (int, float)) and size > 0:
        return int(size)
    rate = entry.get("tbr")
    if isinstance(rate, (int, float)) and rate > 0 and isinstance(duration, (int, float)) and duration > 0:
        return int(rate * 1000 / 8 * duration)
    return None


def video_formats(info: dict) -> VideoFormats:
    """The downloadable streams in yt-dlp's info for a video, without storyboards or DRM."""
    duration = info.get("duration")
    videos: list[VideoFormat] = []
    audio: list[int | None] = []
    for entry in info.get("formats") or []:
        if not isinstance(entry, dict) or entry.get("has_drm") or entry.get("format_note") == "storyboard":
            continue
        vcodec, acodec = entry.get("vcodec") or "none", entry.get("acodec") or "none"
        if vcodec != "none":
            sides = [side for side in (entry.get("width"), entry.get("height")) if isinstance(side, int) and side > 0]
            if not sides:
                continue
            videos.append(VideoFormat(height=min(sides), codec=_codec(vcodec), size_bytes=_format_size(entry, duration)))
        elif acodec != "none":
            audio.append(_format_size(entry, duration))
    sizes = [size for size in audio if size]
    return VideoFormats(
        videos=tuple(videos),
        audio_size_bytes=max(sizes) if sizes else None,
        duration=float(duration) if isinstance(duration, (int, float)) else None,
    )


# The formats a feed can pass on as they are: YouTube's M4A audio, and its one MP4 with sound (360p).
_READY_AUDIO_FORMAT = "140"
# The sound of YouTube's live streams is AAC, which yt-dlp does not say.
_LIVE_AUDIO_CODECS = "mp4a.40.2"
_READY_VIDEO_FORMAT = "18"
_DIRECT_PROTOCOLS = {"http", "https"}


def _direct(entry: dict) -> bool:
    """A format VODLoft can fetch with plain HTTP range requests: no playlist, no DRM, no storyboard."""
    return (
        isinstance(entry, dict) and bool(entry.get("url")) and entry.get("protocol") in _DIRECT_PROTOCOLS
        and not entry.get("has_drm") and entry.get("format_note") != "storyboard"
    )


def _expires_at(url: str) -> float | None:
    """When a googlevideo URL stops working, from its own ``expire`` parameter."""
    values = parse_qs(urlsplit(url).query).get("expire")
    try:
        return float(values[0]) if values else None
    except ValueError:
        return None


def _media_stream(entry: dict, *, ready: bool) -> MediaStream:
    size = entry.get("filesize")
    codecs = [entry.get(kind) for kind in ("vcodec", "acodec") if (entry.get(kind) or "none") != "none"]
    bitrate = entry.get("tbr") or entry.get("abr")
    return MediaStream(
        url=entry["url"], headers=dict(entry.get("http_headers") or {}), expires_at=_expires_at(entry["url"]),
        size_bytes=int(size) if isinstance(size, (int, float)) and size > 0 else None, ready=ready,
        codecs=",".join(codecs) or None, bitrate=int(bitrate * 1000) if bitrate else None,
        width=entry.get("width"), height=entry.get("height"),
    )


def _original_language(entries: list[dict]) -> dict | None:
    """A video with dubbed audio lists each format once per language, as 140-0, 140-1 and so on, and
    also as 140-drc with its loudness evened out. Take the original language as it was made."""
    versions = [entry for entry in entries if not str(entry.get("format_id")).endswith("-drc")]
    return max(versions, key=lambda entry: entry.get("language_preference") or 0, default=None)


def stream_of(info: dict, *, audio: bool) -> MediaStream | None:
    """The stream a feed plays from yt-dlp's info for a video.

    Audio is YouTube's M4A when it is offered, and otherwise the best audio for VODLoft to
    transcode. Video is only the MP4 that already has sound in it.
    """
    formats = [entry for entry in info.get("formats") or [] if _direct(entry)]
    wanted = _READY_AUDIO_FORMAT if audio else _READY_VIDEO_FORMAT
    ready = _original_language([entry for entry in formats if str(entry.get("format_id")).split("-")[0] == wanted])
    if ready is not None:
        return _media_stream(ready, ready=True)
    if not audio:
        return None
    sound_only = [
        entry for entry in formats
        if (entry.get("vcodec") or "none") == "none" and (entry.get("acodec") or "none") != "none"
        and not str(entry.get("format_id")).endswith("-drc")
    ]
    if not sound_only:
        return None
    best = max(sound_only, key=lambda entry: (entry.get("language_preference") or 0, entry.get("abr") or entry.get("tbr") or 0))
    return _media_stream(best, ready=False)


def tracks_of(info: dict, heights: Sequence[int]) -> MediaTracks | None:
    """The H.264 video without sound at each of ``heights`` that YouTube has, and the M4A audio, from
    yt-dlp's info for a video. None without audio or video."""
    formats = [entry for entry in info.get("formats") or [] if _direct(entry)]
    audio = _original_language([
        entry for entry in formats if str(entry.get("format_id")).split("-")[0] == _READY_AUDIO_FORMAT
    ])
    video = []
    for height in sorted(heights, reverse=True):
        candidates = [
            entry for entry in formats
            if entry.get("height") == height and entry.get("ext") == "mp4" and (entry.get("acodec") or "none") == "none"
            and str(entry.get("vcodec") or "").startswith("avc1")
        ]
        best = max(candidates, key=lambda entry: entry.get("tbr") or 0, default=None)
        if best is not None:
            video.append(_media_stream(best, ready=False))
    if audio is None or not video:
        return None
    return MediaTracks(video=tuple(video), audio=_media_stream(audio, ready=True))


def _live_playlist(entry: dict) -> bool:
    return isinstance(entry, dict) and bool(entry.get("url")) and "m3u8" in str(entry.get("protocol") or "") and not entry.get("has_drm")


def live_of(info: dict, heights: Sequence[int]) -> LiveStream | None:
    """The HLS playlists of a video while it is live, from yt-dlp's info: one per resolution up to the
    highest of ``heights``, and the sound when YouTube lists it apart from the video. None when the
    video is not live."""
    if info.get("live_status") != "is_live":
        return None
    playlists = [entry for entry in info.get("formats") or [] if _live_playlist(entry)]
    best: dict[int, dict] = {}
    for entry in playlists:
        height = entry.get("height") or 0
        if (entry.get("vcodec") or "none") == "none" or not height or height > max(heights):
            continue
        if height not in best or (entry.get("tbr") or 0) > (best[height].get("tbr") or 0):
            best[height] = entry
    video = [_media_stream(best[height], ready=True) for height in sorted(best, reverse=True)]
    if not video:
        return None
    if all((best[height].get("acodec") or "none") != "none" for height in best):
        return LiveStream(video=tuple(video))
    # YouTube lists the sound of most live streams apart, as 233 and 234 without a codec or bitrate:
    # the higher number is the better one.
    sound = max(
        (entry for entry in playlists if entry.get("vcodec") == "none" and entry.get("acodec") != "none"),
        key=lambda entry: (entry.get("language_preference") or 0, entry.get("tbr") or entry.get("abr") or 0, str(entry.get("format_id"))),
        default=None,
    )
    if sound is None:
        return None
    audio = _media_stream(sound, ready=True)
    if audio.codecs is None:
        audio = replace(audio, codecs=_LIVE_AUDIO_CODECS)
    return LiveStream(video=tuple(video), audio=audio)


def _sponsorblock_segments(video_id: str, categories: Sequence[str]) -> tuple[SponsorBlockSegment, ...]:
    """The video's SponsorBlock segments of the given types; a video nobody submitted segments for has none."""
    response = requests.get(
        _SPONSORBLOCK_URL, params={
            "videoID": video_id, "categories": json.dumps(list(categories)),
            # The highlight and viewer chapters have action types of their own, which SponsorBlock leaves out unless asked.
            "actionTypes": json.dumps(["skip", "mute", "poi", "chapter"]),
        },
        timeout=_SPONSORBLOCK_TIMEOUT_SECONDS,
    )
    if response.status_code == 404:
        return ()
    response.raise_for_status()
    segments = []
    for entry in response.json() or ():
        span = entry.get("segment") if isinstance(entry, dict) else None
        if isinstance(span, list) and len(span) == 2 and all(isinstance(value, (int, float)) for value in span):
            segments.append(SponsorBlockSegment(str(entry.get("category")), float(span[0]), float(span[1])))
    return tuple(sorted(segments, key=lambda segment: (segment.start, segment.end)))


def _lookup(*args: str) -> dict:
    """Look up a link, the last argument, signed in on its Site. A video protected by DRM is looked up
    again for its details alone: with its protected formats, or without any where the Site gives none, such as a
    track on SoundCloud."""
    cookies = sites.cookies_for(args[-1])
    try:
        return runner.run_json(*args, cookies=cookies)
    except runner.YtDlpError as exc:
        if not is_drm_message(str(exc)):
            raise
    info = runner.run_json("--allow-unplayable-formats", "--ignore-no-formats-error", *args, cookies=cookies)
    return {**info, "_has_drm": True}


def _thumbnail(info: dict) -> str | None:
    # A playlist's own picture is listed in sizes YouTube never made; one without any it serves gets the still of its
    # first video.
    served = thumbnails.first_served(pictures(info))
    if served is None:
        first = next((entry for entry in info.get("entries") or [] if isinstance(entry, dict)), None)
        served = picture(first) if first is not None else None
    return thumbnails.widest_still(served)


# What yt-dlp says when a video needs someone signed in: a bot check, an age check, members-only videos.
_SIGN_IN_ERRORS = (
    "--cookies", "sign in to confirm", "login required", "login_required", "members-only", "members only",
    "join this channel", "registered users", "private video", "age-restricted",
)
# What yt-dlp says about a video that only the channel's members can watch.
# Patreon's posts for patrons only are the creator's members' too.
_MEMBERS_ERRORS = (
    "join this channel", "members-only", "members only", "available to this channel's members",
    "you do not have access to this post",
)
_ACCESS_BY_AVAILABILITY = {"subscriber_only": sites.MEMBERS_KEY, "premium_only": sites.PREMIUM_KEY}
_AVAILABILITY_BY_ACCESS = {key: availability for availability, key in _ACCESS_BY_AVAILABILITY.items()}
_OPEN_AVAILABILITIES = frozenset({"public", "unlisted"})


def _chapters(info: dict) -> tuple[Chapter, ...] | None:
    """The chapters of a video yt-dlp looked up. A listing's entry has no formats and says nothing about them."""
    if "chapters" not in info and not info.get("formats"):
        return None
    chapters = []
    for number, chapter in enumerate(info.get("chapters") or [], start=1):
        start, end = chapter.get("start_time"), chapter.get("end_time")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end > start:
            chapters.append(Chapter(title=str(chapter.get("title") or f"Chapter {number}"), start=float(start), end=float(end)))
    return tuple(chapters)


def _access(info: dict) -> str | None:
    """yt-dlp marks a video only the channel's members can watch as ``subscriber_only``, and one only
    the site's paying subscribers can watch as ``premium_only``. A Site that tells more exactly what unlocks a video
    gives its ``_access``."""
    return info.get("_access") or _ACCESS_BY_AVAILABILITY.get(info.get("availability"))


def _refused_access(error: str) -> str | None:
    """The access yt-dlp says a video needs, from the error it gave for the video."""
    text = error.lower()
    return sites.MEMBERS_KEY if any(sign in text for sign in _MEMBERS_ERRORS) else None


def _locked(info: dict, error: str) -> dict | None:
    """The info of a video yt-dlp described but gave no formats of because it needs an access the cookies don't
    have, such as a Patreon post for patrons only: kept as locked until VODLoft can download it."""
    if (key := _refused_access(error)) is None:
        return None
    url = str(info.get("webpage_url") or info.get("original_url") or "")
    site = sites.site_for(url) if "://" in url else None
    if site is not None and (implementation := IMPLEMENTATIONS.get(site.key)) is not None:
        # The Site may tell more exactly what unlocks it.
        key = implementation(site, lambda link: {}).refused_access(info, key)
    return {**info, "availability": _AVAILABILITY_BY_ACCESS[sites.MEMBERS_KEY], "_access": key, "_access_refused": True}


def _entries(listing: dict) -> list[dict]:
    """The entries of a flat listing. Some extractors list each video by its link alone; such an entry gets the id the
    video's own extractor takes from that link, so it has the slug a lookup gives it."""
    return _identified(listing.get("entries") or [])


def _counting(looking_up: Callable[[int, int], None] | None, total: int) -> Callable[[int], None] | None:
    """``looking_up`` told how many of the ``total`` new videos are looked up."""
    if looking_up is None:
        return None
    return lambda done: looking_up(done, total)


def _identified(listed: Sequence) -> list[dict]:
    """The listed entries, each with the id its video's slug is made of."""
    entries = []
    for entry in listed:
        if not isinstance(entry, dict):
            continue
        entry_url = entry.get("url") or entry.get("webpage_url")
        if not entry.get("id") and entry.get("ie_key") and entry_url:
            from yt_dlp.extractor import get_info_extractor

            try:
                video_id = get_info_extractor(str(entry["ie_key"])).get_temp_id(entry_url)
            except (AttributeError, KeyError):
                video_id = None
            if video_id:
                entry = {**entry, "id": video_id}
        entries.append(entry)
    return entries


def _listed_open(entry: dict) -> bool:
    """Whether a listing says anyone may watch the video.

    YouTube marks every video in a listing that only members or paying
    subscribers can watch, so there a video without that mark is open. Other
    sites are only open when yt-dlp says so.
    """
    if entry.get("availability") in _OPEN_AVAILABILITIES:
        return True
    extractor = str(entry.get("ie_key") or entry.get("extractor_key") or "").lower()
    return extractor.startswith("youtube") and _access(entry) is None


class YtDlpSource(Source):
    """Every site yt-dlp supports, and any page with a plain video on it."""

    id = "ytdlp"
    name = "yt-dlp"
    looks_up_listed = True
    domains = (ANY_DOMAIN,)
    features = frozenset({
        Feature.COLLECTIONS, Feature.EPISODE_LISTS, Feature.COLLECTION_DETAILS, Feature.PAGE_STREAMS, Feature.VIDEOS, Feature.PROGRAM_UPDATES, Feature.COOKIES, Feature.OPTIONAL_COOKIES, Feature.API_KEY, Feature.SITE_API, Feature.ACCOUNT_SIGN_IN,
        Feature.QUICK_CHECK, Feature.CATALOGUE_REFRESH, Feature.SEARCH,
        Feature.FORMAT_CHOICES, Feature.YTDLP_OPTIONS, Feature.METADATA_REFRESH,
        Feature.PENDING_CHECKS, Feature.CREATORS, Feature.CHAPTERS, Feature.LINK_COLLECTIONS,
    })
    sites_label = "YouTube, and many more"
    api_key_sites = sites.api_key_sites()

    def __init__(self):
        # yt-dlp's info for a link, and a YouTube collection from the API, each kept a while by link.
        self._infos: _SharedLookups[dict] = _SharedLookups()
        self._api_collections: _SharedLookups[CollectionDetails] = _SharedLookups()
        self._searches: dict[tuple[str, str], tuple[float, SearchResults]] = {}
        self._cache_lock = threading.Lock()
        # A channel's handle never changes its ID, so it is looked up once.
        self._channel_ids: dict[str, str] = {}
        # The check interval of a quota day, worked out once when that day starts, with the checks share it was for.
        self._check_interval: tuple[tuple[date, int], int] | None = None

    @property
    def download_options(self) -> DownloadOptions:
        return sites.download_options()

    def site_for(self, url: str) -> Site:
        """The site of the yt-dlp extractor that handles the link: one Site for all of YouTube's domains."""
        return sites.site_for(url)

    def site_of(self, site_key: str) -> Site:
        return sites.site_of(site_key)

    def has_site_contract(self, site_key: str) -> bool:
        return site_key in CONTRACTS

    def site_contracts(self) -> tuple[Site, ...]:
        return tuple(sites.site_of(key) for key in CONTRACTS)

    def episode_tags_for(self, url: str | None) -> tuple[EpisodeTag, ...]:
        """The tags of the link's Site, or without a link, of every site with a contract of its own, such as
        YouTube's Shorts and Livestreams."""
        if url is not None:
            return sites.site_for(url).episode_tags
        return combined_tags(sites.site_of(key).episode_tags for key in CONTRACTS)

    def _info(self, url: str) -> dict:
        """The video info for a link. Adding a video right after looking up its link reuses the lookup, and asking
        for a link that is being looked up waits for that lookup, such as adding a video while Add media still looks
        it up. A YouTube video is the same lookup by whichever of its links."""
        return self._infos.get(
            _lookup_key(url),
            lambda: (self._implementation(url).listing(url, 0) if "://" in url else None)
            or _lookup("--no-playlist", "--flat-playlist", "--playlist-items", "1", url),
            # The link yt-dlp found it at is the same lookup, such as the one Add collection asks with next.
            also_by=lambda info: _lookup_key(info["webpage_url"]) if isinstance(info.get("webpage_url"), str) else None,
        )

    @staticmethod
    def _catalogue(*, adding: bool) -> Catalogue | None:
        """The YouTube Data API, when a key is set. Adding a collection is paid from the units kept free first."""
        key = api_key.load()
        if key is None:
            return None
        return Catalogue(YouTubeApiClient(key), (Share.RESERVE, Share.CHECKS) if adding else (Share.CHECKS,))

    def _youtube_ref(self, url: str) -> mapping.YouTubeRef | None:
        """The channel or playlist a link points at, with an old /c/ link's channel ID looked up by yt-dlp."""
        ref = mapping.youtube_ref(url)
        if ref is not None and ref.kind == "custom":
            channel_id = self._info(url).get("channel_id")
            ref = mapping.YouTubeRef("channel", str(channel_id), ref.tab) if channel_id else None
        return ref

    def _channel_ref(self, url: str, catalogue: Catalogue | None) -> mapping.YouTubeRef | None:
        """The channel or playlist a collection link points at, with a channel always by its ID.

        A handle or user name is looked up through the API when there is one, and
        through yt-dlp otherwise, once.
        """
        ref = mapping.youtube_ref(url)
        if ref is None or ref.kind in {"playlist", "channel"}:
            return ref
        name = f"{ref.kind}:{ref.value}"
        if name not in self._channel_ids:
            if catalogue is not None and ref.kind != "custom":
                channel_id = catalogue.channel(ref)["id"]
            else:
                channel_id = self._info(url).get("channel_id")
            if not channel_id:
                return None
            self._channel_ids[name] = str(channel_id)
        return mapping.YouTubeRef("channel", self._channel_ids[name], ref.tab)

    def _api_collection(self, url: str) -> CollectionDetails | None:
        """The collection through the YouTube Data API, or None to ask yt-dlp."""
        catalogue = self._catalogue(adding=True)
        if catalogue is None or mapping.youtube_ref(url) is None:
            return None
        def look_up() -> CollectionDetails | None:
            ref = self._youtube_ref(url)
            return catalogue.collection(ref, url) if ref is not None else None

        try:
            # Add media looks the link up and then the collection, and Add collection asks for both again, often
            # while Add media's are still running: they all share one answer, which also spends the quota once.
            return self._api_collections.get(url, look_up, also_by=lambda collection: collection and collection.url)
        except (YouTubeApiError, runner.YtDlpError) as exc:
            logger.info("Looking %s up with yt-dlp, because the YouTube API could not: %s", url, exc)
            return None

    def preview(self, url: str) -> LinkPreview | None:
        """The title and thumbnail of a YouTube video or playlist from YouTube's oEmbed, in well under a second, with
        what the link is, told from the link alone.

        yt-dlp's full lookup takes several seconds; this shows the video while it runs, and lets the user go on
        with it. A video already looked up is answered from that lookup. A channel has no oEmbed.
        """
        info = self._infos.kept(_lookup_key(collection_url(url)))
        if info is not None and info.get("_type") != "playlist":
            return LinkPreview(
                title=info.get("title") or url, image_url=_thumbnail(info),
                author_name=info.get("uploader") or info.get("channel"), site=_site(info, self._implementation(url).site),
                kind=LinkKind.VIDEO, slug=video_slug(info), url=info.get("webpage_url") or url,
            )
        video_id = _youtube_video_id(url)
        ref = mapping.youtube_ref(url)
        if video_id is not None:
            kind, slug, link = LinkKind.VIDEO, video_id, mapping.video_url(video_id)
        elif ref is not None and ref.kind == "playlist":
            kind, slug, link = LinkKind.COLLECTION, ref.value, collection_url(url)
        else:
            implementation = self._implementation(url)
            link = implementation.collection_link(url)
            if not (implementation.is_creator_page(link) or implementation.is_list(link)):
                return None
            # A channel or an artist's page, as its link alone says. There is no quick title for it; the full lookup
            # gives that, and the id the collection is known by.
            return LinkPreview(title=None, site=implementation.site.name, kind=LinkKind.COLLECTION, url=link)
        try:
            response = requests.get(
                _OEMBED_URL, params={"url": url, "format": "json"}, timeout=_OEMBED_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.debug("No quick preview for %s: %s", url, exc)
            return None
        title = data.get("title") if isinstance(data, dict) else None
        if not title:
            return None
        return LinkPreview(
            title=str(title), image_url=data.get("thumbnail_url"), author_name=data.get("author_name"), site="YouTube",
            kind=kind, slug=slug, url=link,
        )

    def resolve(self, url: str, plan: PlanTracker | None = None) -> ResolvedLink | None:
        plan = plan or PlanTracker()
        implementation = self._implementation(url)
        url = implementation.collection_link(implementation.full_link(url))
        if sites.no_page_of_its_site(url):
            # Such as a YouTube video link without its id: not something to add, whatever the page leads to.
            return None
        if self._catalogue(adding=True) is not None and mapping.youtube_ref(url) is not None:
            with plan.step("ytdlp_api", "Asking the YouTube API"):
                collection = self._api_collection(url)
            if collection:
                return ResolvedLink(
                    kind=LinkKind.COLLECTION, slug=collection.slug, url=collection.url, title=collection.title,
                    description=collection.description, image_url=collection.image_url,
                    author_name=collection.author_name, site="YouTube",
                )
        with plan.step("ytdlp_info", f"Reading the link at {implementation.site.name} with yt-dlp"):
            try:
                info = self._info(url)
            except runner.YtDlpError as exc:
                if not is_unsupported_url_message(str(exc)):
                    raise
                info = None
        if info is None:
            # A page with a player yt-dlp does not see, such as a film's page that opens Vimeo's player when clicked,
            # is the page of the video it plays.
            with plan.step("ytdlp_embedded", "Looking for the video the page plays"):
                embedded = embedded_link(url)
            if embedded is None:
                return None
            url, implementation = embedded, self._implementation(embedded)
            with plan.step("ytdlp_embedded_info", f"Reading the video at {implementation.site.name} with yt-dlp"):
                info = self._info(url)
        site = _site(info, implementation.site)
        if info.get("_type") == "playlist":
            # Named and pictured as Add collection will name and picture it, such as by a SoundCloud artist's own.
            collection = implementation.complete_collection(self._collection(info, url), url)
            return ResolvedLink(
                kind=LinkKind.COLLECTION, slug=collection.slug, url=collection.url, title=collection.title,
                description=collection.description, image_url=collection.image_url, author_name=collection.author_name,
                site=site,
            )
        return ResolvedLink(
            kind=LinkKind.VIDEO,
            slug=video_slug(info),
            url=info.get("webpage_url") or url,
            title=info.get("title") or url,
            description=info.get("description"),
            image_url=_thumbnail(info),
            author_name=info.get("uploader") or info.get("channel"),
            site=site,
            drm_protected=_drm_protected(info),
            access=_access(info),
        )

    def _implementation(self, url: str) -> OtherSitesImplementation:
        """How yt-dlp does things on the link's Site, as that Site's implementation says. A bare id is a YouTube
        channel's, the only Site whose creators VODLoft may know by their id alone."""
        site = sites.site_for(url) if "://" in url else sites.site_of("youtube")
        return IMPLEMENTATIONS.get(site.key, OtherSitesImplementation)(site, self._info)

    def _flat(self, url: str, *options: str, limit: int | None = None) -> dict:
        """The page's flat listing: the one its Site's implementation makes itself, else yt-dlp's. ``limit`` is how
        many of its videos are wanted, the first first."""
        if (listing := self._implementation(url).listing(url, limit)) is not None:
            return listing
        items = ("--playlist-items", f"1:{limit}") if limit else ()
        return runner.run_json("--flat-playlist", *options, *items, url, cookies=sites.cookies_for(url))

    def _listed_entries(self, url: str, *options: str, listed: Callable[[int], None] | None = None) -> list[dict]:
        """The entries of the page's whole flat listing, as ``_flat`` gives them, with ``listed`` hearing how many
        yt-dlp listed so far while it lists them."""
        if (listing := self._implementation(url).listing(url, None)) is not None:
            return _entries(listing)
        return _identified(runner.run_listing(*options, url, cookies=sites.cookies_for(url), listed=listed))

    def creator_of(self, url: str) -> str | None:
        """A channel's tab is the channel; an album belongs to its artist, and a playlist to the channel that made
        it."""
        implementation = self._implementation(url)
        if root := implementation.creator_root(url):
            return root
        if not implementation.site.creators or mapping.youtube_ref(collection_url(url)) is None:
            return None
        author = self.collection_details(url).author_url
        return implementation.creator_root(author) if author else None

    def creator_details(self, ref: str, plan: PlanTracker | None = None) -> CreatorDetails:
        """A creator and the sections of their page, as their Site's implementation finds them: a YouTube channel's
        tabs and playlists, or a Bandcamp or SoundCloud artist's albums, by the implementation's plan of steps.
        ``ref`` is the creator's link, or a YouTube channel's ID."""
        return self._implementation(ref).creator_details(ref, plan or PlanTracker())

    def music_reason(self, url: str, details: CollectionDetails) -> str | None:
        """A link on a Site of music, such as Bandcamp, or a link its Site's implementation can tell is music, such as
        an album on YouTube Music."""
        return self._implementation(url).music_reason(url, details)

    def is_creator_page(self, url: str) -> bool:
        """A link that stands for all of a creator's uploads: a YouTube channel's own link or its Videos tab, or a
        Bandcamp or SoundCloud artist's page of all their music."""
        return self._implementation(url).is_creator_page(url)

    def is_list(self, url: str) -> bool:
        """A YouTube playlist, or a Bandcamp or SoundCloud album or set."""
        return self._implementation(url).is_list(url)

    def season_lists(self, url: str) -> list[SectionRef]:
        """A YouTube channel's playlists, or an artist's albums, newest first."""
        return self._implementation(url).season_lists(url)

    def list_items(self, url: str) -> tuple[ItemRef, ...]:
        """A playlist's or album's videos; a channel's uploads, for a link that is another channel; or the video
        itself, for a link to one video."""
        items: dict[str, ItemRef] = {}
        implementation = self._implementation(url)
        for listing_url in implementation.listing_urls(url) if implementation.is_creator_page(url) else [url]:
            listing = self._flat(listing_url)
            if listing.get("_type") != "playlist" and listing.get("id"):
                slug = video_slug(listing)
                return (ItemRef(slug, listing.get("webpage_url") or url),)
            for entry in _entries(listing):
                if isinstance(entry, dict) and entry.get("id"):
                    # A video a playlist lists twice keeps its first place.
                    slug = video_slug(entry)
                    items.setdefault(slug, ItemRef(slug, entry.get("webpage_url") or entry.get("url") or mapping.video_url(entry["id"])))
        return tuple(items.values())

    def video_details(self, url: str) -> VideoDetails:
        info = self._info(url)
        if info.get("_type") == "playlist":
            raise runner.YtDlpError("This link is a playlist or channel, not a single video")
        return self._video(info, url)

    def creator_tiers(self, url: str) -> tuple[CreatorTier, ...]:
        return self._implementation(url).creator_tiers(url)

    def own_picture(self, url: str, image_url: str | None, *, locked: bool = False) -> bytes | None:
        if image_url and sites.site_for(url).pictures_expire:
            return thumbnails.as_jpeg(image_url)
        if locked or not thumbnails.still_missing(image_url):
            return None
        return thumbnails.first_frame(url)

    def video_formats(self, url: str) -> VideoFormats:
        info = self._info(url)
        if info.get("_type") == "playlist":
            raise runner.YtDlpError("This link is a playlist or channel, not a single video")
        return video_formats(info)

    def upgrade_offer(self, url: str, *, sponsorblock_categories: Sequence[str] = ()) -> UpgradeOffer:
        # A fresh lookup: what the site offered when the link was last looked up may have changed.
        info = _lookup("--no-playlist", url)
        if info.get("_type") == "playlist":
            raise runner.YtDlpError("This link is a playlist or channel, not a single video")
        languages = frozenset(
            str(language) for language, tracks in (info.get("subtitles") or {}).items()
            if language != "live_chat" and tracks
        )
        sponsorblock = None
        if sponsorblock_categories and self.site_for(url).settings.offers(SiteSetting.SPONSORBLOCK) and info.get("id"):
            sponsorblock = _sponsorblock_segments(str(info["id"]), sponsorblock_categories)
        formats = video_formats(info)
        return UpgradeOffer(
            videos=formats.videos, subtitle_languages=languages, sponsorblock=sponsorblock, duration=formats.duration,
        )

    def _video(self, info: dict, url: str) -> VideoDetails:
        duration = info.get("duration")
        implementation = self._implementation(info.get("webpage_url") or url)
        return VideoDetails(
            slug=video_slug(info),
            url=info.get("webpage_url") or url,
            title=info.get("title") or url,
            description=info.get("description"),
            duration=float(duration) if isinstance(duration, (int, float)) else None,
            image_url=implementation.served_picture(_thumbnail(info)),
            author_name=info.get("uploader") or info.get("channel"),
            author_url=info.get("uploader_url") or info.get("channel_url"),
            published_at=_published_at(info),
            drm_protected=_drm_protected(info),
            access=_access(info),
            access_refused=bool(info.get("_access_refused")),
            tag=implementation.episode_tag(info, url),
            publish_status=_publish_status(info),
            scheduled_at=_scheduled_at(info),
            chapters=_chapters(info),
        )

    @staticmethod
    def _collection(info: dict, url: str) -> CollectionDetails:
        channel = info.get("channel") or info.get("uploader")
        # A channel's Videos tab is titled "<channel> - Videos"; the collection is the channel.
        is_channel = bool(info.get("channel_id")) and info.get("channel_id") == info.get("id")
        return CollectionDetails(
            slug=str(info.get("id") or url),
            url=info.get("webpage_url") or url,
            title=(channel if is_channel else info.get("title")) or channel or url,
            description=info.get("description") or None,
            image_url=_thumbnail(info),
            author_name=channel,
            author_url=info.get("channel_url") or info.get("uploader_url"),
        )

    def collection_details(self, url: str) -> CollectionDetails:
        url = self._implementation(url).collection_link(url)
        if collection := self._api_collection(url):
            return collection
        info = self._info(url)
        if info.get("_type") != "playlist":
            raise runner.YtDlpError("This link is a single video, not a channel or playlist")
        implementation = self._implementation(url)
        details = replace(self._collection(info, url), list_type=implementation.list_type(info, url))
        return implementation.complete_collection(details, url)

    def list_episodes(
        self, url: str, *, known: frozenset[str], feeds: frozenset[str] | None = None,
        listed: Callable[[int, int | None], None] | None = None,
        looking_up: Callable[[int, int], None] | None = None,
    ) -> Iterator[VideoDetails]:
        """A YouTube collection's videos come through the API when a key is set, and through yt-dlp otherwise.

        The API lists all of a channel's uploads in seconds. yt-dlp lists the
        Videos, Shorts and Live tabs and looks every new video up on its own.

        A channel's uploads playlist leaves out the videos only its members can
        watch, so the channel's tabs are listed with yt-dlp after the API too,
        which costs no quota. What that finds is asked of the API first, which
        still describes such a video by its ID, and only the rest is looked up.
        """
        catalogue = self._catalogue(adding=not known) if mapping.youtube_ref(collection_url(url)) else None
        if catalogue is not None:
            try:
                ref = self._channel_ref(collection_url(url), catalogue)
                ids = (
                    [video_id for playlist_id in catalogue.playlist_ids(ref, feeds) for video_id in catalogue.video_ids(playlist_id)]
                    if ref is not None else None
                )
            except (YouTubeApiError, runner.YtDlpError) as exc:
                logger.info("Listing %s with yt-dlp, because the YouTube API could not: %s", url, exc)
                ids = None
            if ids is not None:
                logger.info("Listing %s through the YouTube API", url)
                if listed is not None:
                    listed(len(ids), len(ids))
                seen = set(known)
                new = [video_id for video_id in ids if video_id not in known]
                for details in self._details_from_api(catalogue, new, _counting(looking_up, len(new))):
                    seen.add(details.slug)
                    yield details
                if ref.kind != "playlist":
                    try:
                        # Also what the API listed but would not give details of, which yt-dlp may still see. The
                        # API's count already says how many videos were listed.
                        entries = self._unseen_entries(url, frozenset(seen), feeds, listed)
                    except runner.YtDlpError as exc:
                        logger.info("Not listing %s's members-only videos: %s", url, exc)
                        return
                    for details in self._details_from_api(catalogue, list(entries)):
                        entry = entries.pop(details.slug, {})
                        yield details if details.access else replace(details, access=_access(entry))
                    # Only what the API would not describe takes a while: a yt-dlp lookup each.
                    yield from self._from_entries(list(entries.values()), _counting(looking_up, len(entries)))
                return
        yield from self._list_with_ytdlp(url, known, feeds, listed, looking_up)

    def _details_from_api(
        self, catalogue: Catalogue, ids: list[str], looked_up: Callable[[int], None] | None = None,
    ) -> Iterator[VideoDetails]:
        """The videos the API describes, a page of them at a time. ``looked_up`` hears how many of ``ids`` are done."""
        done = 0

        def one_more() -> None:
            nonlocal done
            done += 1
            if looked_up is not None:
                looked_up(done)

        if looked_up is not None:
            looked_up(0)
        for start in range(0, len(ids), MAX_RESULTS):
            batch = ids[start:start + MAX_RESULTS]
            try:
                items = catalogue.videos(batch)
                shorts = catalogue.shorts_among(items)
            except YouTubeApiError as exc:
                # Only this batch falls back to yt-dlp; the next one tries the API again.
                logger.info("Looking %d videos up with yt-dlp, because the YouTube API could not: %s", len(batch), exc)
                for video_id in batch:
                    details = self._look_up(mapping.video_url(video_id))
                    one_more()
                    if details:
                        yield details
                continue
            for item in items:
                if mapping.is_pending(item):
                    # Only yt-dlp tells when an upcoming video starts and whether it is a premiere.
                    details = self._look_up(mapping.video_url(item["id"]))
                elif mapping.may_be_premiere(item):
                    # yt-dlp calls a finished premiere a video and a livestream a livestream.
                    details = self._look_up(mapping.video_url(item["id"])) or mapping.video(item, short=False)
                else:
                    details = mapping.video(item, short=item["id"] in shorts)
                one_more()
                if details:
                    yield details
            # What the API would not describe is done too.
            done = max(done, min(len(ids), start + MAX_RESULTS))
            if looked_up is not None:
                looked_up(done)

    def _look_up(self, url: str) -> VideoDetails | None:
        """One video through yt-dlp, or None when it cannot be looked up."""
        try:
            info = self._pending_info(url)
        except runner.YtDlpError as exc:
            logger.info("Skipping %s for now: %s", url, exc)
            return None
        return self._video(info, url)

    @staticmethod
    def _pending_info(url: str) -> dict:
        """The video info. An upcoming video has no formats yet, which yt-dlp calls an error
        unless told not to. A video that failed is looked up that way once more, unless it is
        clearly gone or needs signing in, and only an upcoming one, or one locked for its members, is taken from that
        lookup: for any other video a missing format is still an error."""
        try:
            return _lookup("--no-playlist", url)
        except runner.YtDlpError as exc:
            message = str(exc).lower()
            if is_gone_message(message) or any(text in message for text in _SIGN_IN_ERRORS):
                raise
            error = exc
        finally:
            pacing.pause(_LISTING_PAUSE_SECONDS, "lookup_spacing")
        try:
            info = runner.run_json("--no-playlist", "--ignore-no-formats-error", url, cookies=sites.cookies_for(url))
        except runner.YtDlpError:
            raise error from None
        finally:
            pacing.pause(_LISTING_PAUSE_SECONDS, "lookup_spacing")
        if info.get("live_status") == "is_upcoming":
            return info
        if (locked := _locked(info, str(error))) is not None:
            return locked
        raise error

    def check_pending(self, items: Sequence[ItemRef]) -> ItemRefresh:
        """Each item looked up with yt-dlp, which works for every site. A lookup that fails is
        only a removal when yt-dlp says the site no longer has the video."""
        details: dict[str, VideoDetails] = {}
        removed: set[str] = set()
        for ref in items:
            try:
                info = self._pending_info(ref.url)
            except runner.YtDlpError as exc:
                if is_gone_message(str(exc)):
                    removed.add(ref.slug)
                else:
                    logger.info("Could not check %s: %s", ref.url, exc)
                continue
            details[ref.slug] = self._video(info, ref.url)
        return ItemRefresh(details=details, removed=frozenset(removed))

    def _list_with_ytdlp(
        self, url: str, known: frozenset[str], feeds: frozenset[str] | None = None,
        listed: Callable[[int, int | None], None] | None = None,
        looking_up: Callable[[int, int], None] | None = None,
    ) -> Iterator[VideoDetails]:
        entries = list(self._unseen_entries(url, known, feeds, listed).values())
        yield from self._from_entries(entries, _counting(looking_up, len(entries)))

    @staticmethod
    def _batch_lookup(urls: list[str], looked_up: Callable[[int], None] | None = None) -> dict[str, dict]:
        """The info of each of the links that one yt-dlp run could look up, by link. What it couldn't is looked up
        again in one run that also takes videos without playable formats, of which only those protected by DRM
        (marked as ``_lookup`` marks them), upcoming ones and ones locked for members count, as a lookup on its own
        would take them. ``looked_up`` hears how many links the first run has looked up so far, as it goes."""
        cookies = sites.cookies_for(urls[0])
        timeout = runner.LOOKUP_TIMEOUT_SECONDS + 15 * len(urls)

        def run(
            *options: str, links: list[str], heard: Callable[[int], None] | None = None,
        ) -> tuple[dict[str, dict], dict[str, str]]:
            try:
                infos, errors = runner.run_json_lines(
                    *options, "--no-playlist", *links, cookies=cookies, timeout=timeout, looked_up=heard,
                )
            except runner.YtDlpError as exc:
                logger.info("Looking up %d videos one at a time: %s", len(links), exc)
                return {}, {}
            finally:
                pacing.pause(_LISTING_PAUSE_SECONDS, "lookup_spacing")
            return {info["original_url"]: info for info in infos if info.get("original_url") in links}, errors

        found, errors = run(links=urls, heard=looked_up)
        drm = {video_id for video_id, message in errors.items() if is_drm_message(message)}
        missing = [url for url in urls if url not in found]
        if missing and errors:
            for url, info in run("--allow-unplayable-formats", "--ignore-no-formats-error", links=missing)[0].items():
                if str(info.get("id")) in drm:
                    found[url] = {**info, "_has_drm": True}
                elif info.get("live_status") == "is_upcoming":
                    found[url] = info
                elif (locked := _locked(info, errors.get(str(info.get("id")), ""))) is not None:
                    found[url] = locked
        return found

    def _from_entries(
        self, entries: list[dict], looked_up: Callable[[int], None] | None = None,
    ) -> Iterator[VideoDetails]:
        """Listed videos, looked up a batch at a time with one yt-dlp run each, in the listing's order. A video the
        batch could not look up, such as an upcoming one or one with DRM, is looked up on its own as before. A video the
        listing says the Site locks is taken as listed. ``looked_up`` hears how many of the entries are done, as
        yt-dlp gets through them."""

        def heard(done: int) -> None:
            if looked_up is not None:
                looked_up(done)

        heard(0)
        for start in range(0, len(entries), _LOOKUP_BATCH):
            batch = [entry for entry in entries[start:start + _LOOKUP_BATCH] if entry.get("url") or entry.get("webpage_url")]
            urls = [entry.get("url") or entry.get("webpage_url") for entry in batch]
            wanted = [entry_url for entry, entry_url in zip(batch, urls) if not entry.get("_access_refused")]
            # What the listing says all of is done at once; what the batch's run looks up counts as it goes, and a
            # video the run could not look up counts once it is looked up on its own.
            done = start + len(batch) - len(wanted)
            found = (
                self._batch_lookup(wanted, lambda count, before=done: heard(before + count))
                if len(wanted) > 1 else {}
            )
            done += len(found)
            heard(done)
            for entry, entry_url in zip(batch, urls):
                if entry.get("_access_refused"):
                    # The Site's listing says all a lookup would of a video it locks.
                    details = self._video(entry, entry_url)
                elif (info := found.get(entry_url)) is not None:
                    details = self._video(info, entry_url)
                else:
                    details = self._from_entry(entry)
                    done += 1
                    heard(done)
                if details:
                    yield details
            heard(min(len(entries), start + _LOOKUP_BATCH))

    def _unseen_entries(
        self, url: str, known: frozenset[str], feeds: frozenset[str] | None = None,
        listed: Callable[[int, int | None], None] | None = None,
    ) -> dict[str, dict]:
        """The collection's listed videos VODLoft does not know yet, by slug, in the listing's order. ``listed`` hears
        how many videos the pages listed so far, known ones too, and of how many once they are all listed.

        YouTube's listing only says how long ago a video came out, which yt-dlp
        turns into a date when asked: the only date a video it cannot look up has.
        """
        entries: dict[str, dict] = {}
        implementation = self._implementation(url)
        if (music := implementation.all_music(url)) is not None:
            for entry in music:
                if video_slug(entry) not in known:
                    entries.setdefault(video_slug(entry), entry)
            return entries
        so_far = 0
        for index, listing_url in enumerate(implementation.listing_urls(url, feeds)):
            try:
                listing = self._listed_entries(
                    listing_url, "--extractor-args", "youtubetab:approximate_date",
                    listed=None if listed is None else lambda count, before=so_far: listed(before + count, None),
                )
            except runner.YtDlpError as exc:
                if index == 0:
                    raise
                logger.info("Not listing %s: %s", listing_url, exc)
                continue
            so_far += len(listing)
            for entry in listing:
                if not isinstance(entry, dict) or not entry.get("id") or entry.get("title") in _UNAVAILABLE_TITLES:
                    continue
                if (entry.get("url") or entry.get("webpage_url")) and video_slug(entry) not in known:
                    entries.setdefault(video_slug(entry), entry)
        if listed is not None:
            listed(so_far, so_far)
        return entries

    def _from_entry(self, entry: dict) -> VideoDetails | None:
        """A listed video, looked up with yt-dlp."""
        entry_url = entry.get("url") or entry.get("webpage_url")
        if details := self._look_up(entry_url):
            return details
        if _access(entry):
            # yt-dlp cannot look up a members-only or premium video without the right cookies,
            # so it is kept from the listing, locked until VODLoft can download it.
            return self._video(entry, entry_url)
        return None

    def latest_items(self, url: str, *, feeds: frozenset[str] | None = None) -> list[ItemRef]:
        """A YouTube collection's 50 newest videos through the API, else its RSS feed's 15, else yt-dlp's listing."""
        url = collection_url(url)
        if mapping.youtube_ref(url) is None:
            return self._latest_with_ytdlp(url, feeds)
        catalogue = self._catalogue(adding=False)
        if catalogue is not None:
            try:
                ref = self._channel_ref(url, catalogue)
                if ref is not None:
                    return [ItemRef(video_id, mapping.video_url(video_id))
                            for playlist_id in catalogue.playlist_ids(ref, feeds) for video_id in catalogue.latest_ids(playlist_id)]
            except (YouTubeApiError, runner.YtDlpError) as exc:
                logger.info("Checking %s without the YouTube API, because it could not: %s", url, exc)
        try:
            ref = self._channel_ref(url, None)
            if ref is not None:
                ids = [video_id for feed in _feeds(ref, feeds) for video_id in youtube_rss.latest_video_ids(**feed)]
                return [ItemRef(video_id, mapping.video_url(video_id)) for video_id in ids]
        except (youtube_rss.FeedError, runner.YtDlpError) as exc:
            logger.info("Checking %s with yt-dlp, because its RSS feed could not be read: %s", url, exc)
        return self._latest_with_ytdlp(url, feeds)

    def newest_episodes(self, url: str) -> list[VideoDetails]:
        """A YouTube collection's 50 newest videos through the API, for 2 units, else its RSS feed's 15,
        else the first 15 of yt-dlp's listing without looking each one up."""
        url = collection_url(url)
        if mapping.youtube_ref(url) is not None:
            catalogue = self._catalogue(adding=False)
            if catalogue is not None:
                try:
                    ref = self._channel_ref(url, catalogue)
                    if ref is not None:
                        ids = catalogue.latest_ids(catalogue.playlist_id(ref))
                        return list(self._details_from_api(catalogue, ids))
                except (YouTubeApiError, runner.YtDlpError) as exc:
                    logger.info("Reading the newest videos of %s without the YouTube API, because it could not: %s", url, exc)
            try:
                ref = self._channel_ref(url, None)
                if ref is not None:
                    return youtube_rss.latest_videos(**_feed(ref))
            except (youtube_rss.FeedError, runner.YtDlpError) as exc:
                logger.info("Reading the newest videos of %s with yt-dlp, because its RSS feed could not be read: %s", url, exc)
        listing = self._flat(self._implementation(url).listing_urls(url)[0], limit=_LATEST_COUNT)
        return [
            self._video(entry, entry.get("url") or entry.get("webpage_url"))
            for entry in _entries(listing)
            if isinstance(entry, dict) and entry.get("id") and (entry.get("url") or entry.get("webpage_url"))
            and entry.get("title") not in _UNAVAILABLE_TITLES
        ]

    def _latest_with_ytdlp(self, url: str, feeds: frozenset[str] | None = None) -> list[ItemRef]:
        implementation = self._implementation(url)
        if (music := implementation.all_music(url, newest_albums=1)) is not None:
            # An artist's newest music is on their newest album.
            return [ItemRef(video_slug(entry), entry["url"]) for entry in music[:_LATEST_COUNT] if entry.get("url")]
        items: dict[str, ItemRef] = {}
        for index, listing_url in enumerate(implementation.listing_urls(url, feeds)):
            try:
                listing = self._flat(listing_url, limit=_LATEST_COUNT)
            except runner.YtDlpError as exc:
                if index == 0:
                    raise
                logger.info("Not checking %s: %s", listing_url, exc)
                continue
            for entry in _entries(listing):
                entry_url = isinstance(entry, dict) and (entry.get("url") or entry.get("webpage_url"))
                if entry_url and entry.get("id") and entry.get("title") not in _UNAVAILABLE_TITLES:
                    items.setdefault(video_slug(entry), ItemRef(video_slug(entry), entry_url))
        return list(items.values())

    def item_details(self, items: Sequence[ItemRef]) -> dict[str, VideoDetails | None]:
        details: dict[str, VideoDetails | None] = {item.slug: None for item in items}
        youtube = [item for item in items if _is_youtube(item.url)]
        catalogue = self._catalogue(adding=False) if youtube else None
        others = [item for item in items if item not in youtube] if catalogue is not None else list(items)
        if catalogue is not None:
            for video in self._details_from_api(catalogue, [item.slug for item in youtube]):
                details[video.slug] = video
        for item in others:
            details[item.slug] = self._look_up(item.url)
        return details

    def refresh_items(self, url: str, items: Sequence[ItemRef]) -> ItemRefresh:
        """YouTube videos through the API, 50 a unit; the rest, or a batch the API could not answer, from yt-dlp's listing.

        A video the API leaves out may be gone, and yt-dlp is asked whether it is
        (see ``_missing_from_api``). A video missing from yt-dlp's listing may
        just be on a tab or page it did not list, so it stays as it is.

        The API cannot tell a members-only video, so the listing is read for
        those too: it marks the videos only members or paying subscribers can
        watch, and a video it marks keeps that access in the API's details.
        """
        details: dict[str, VideoDetails] = {}
        missing: list[ItemRef] = []
        listing, listed_open = self._refresh_from_listing(url, frozenset(item.slug for item in items))
        youtube = [item.slug for item in items if _is_youtube(item.url)]
        catalogue = self._catalogue(adding=False) if youtube else None
        listed = [item.slug for item in items] if catalogue is None else [item.slug for item in items if not _is_youtube(item.url)]
        if catalogue is not None:
            for start in range(0, len(youtube), MAX_RESULTS):
                batch = youtube[start:start + MAX_RESULTS]
                try:
                    found = {item["id"]: item for item in catalogue.videos(batch)}
                except YouTubeApiError as exc:
                    logger.info("Refreshing %d videos with yt-dlp, because the YouTube API could not: %s", len(batch), exc)
                    listed += batch
                    continue
                for video_id in batch:
                    if video_id in found:
                        details[video_id] = mapping.video(found[video_id], short=False)
                        if (listed_video := listing.get(video_id)) is not None and listed_video.access is not None:
                            details[video_id] = replace(details[video_id], access=listed_video.access)
                    else:
                        missing.append(ItemRef(video_id, mapping.video_url(video_id)))
        details.update((slug, listing[slug]) for slug in listed if slug in listing)
        checked = self._missing_from_api(missing)
        return ItemRefresh(
            details=details | checked.details, removed=checked.removed, refused=checked.refused,
            open=listed_open | checked.open,
        )

    def _missing_from_api(self, items: Sequence[ItemRef]) -> ItemRefresh:
        """What yt-dlp says about videos the YouTube API left out of its answer.

        The API leaves deleted and private videos out, but not only those: it may
        also keep back what only a channel's members can watch. So a video is only
        gone when yt-dlp says so too. A video yt-dlp refuses for lack of a
        membership is refused, and one it can look up is still there.
        """
        details: dict[str, VideoDetails] = {}
        removed: set[str] = set()
        refused: dict[str, str] = {}
        for ref in items:
            try:
                details[ref.slug] = self._video(self._pending_info(ref.url), ref.url)
            except runner.YtDlpError as exc:
                if is_gone_message(str(exc)):
                    removed.add(ref.slug)
                elif (key := self.refused_access(str(exc))) is not None:
                    refused[ref.slug] = key
                else:
                    logger.info("Could not check %s, which the YouTube API left out: %s", ref.url, exc)
        return ItemRefresh(
            details=details, removed=frozenset(removed), refused=refused,
            open=frozenset(slug for slug, found in details.items() if found.access is None),
        )

    def refresh_metadata(self, items: Sequence[ItemRef]) -> ItemRefresh:
        """YouTube videos through the API, 50 a unit; the rest, or a batch the API could not answer, one by one with yt-dlp.

        A video the API leaves out may be gone, and yt-dlp is asked whether it is
        (see ``_missing_from_api``). Any other yt-dlp lookup that fails may just have
        been refused this time, so the video stays as it is, unless yt-dlp says it is
        for members.

        The API cannot tell a members-only video, so a video it answered is looked
        up with yt-dlp as well, for the access it needs.
        """
        details: dict[str, VideoDetails] = {}
        missing: list[ItemRef] = []
        refused: dict[str, str] = {}
        # What yt-dlp could look up and says needs no access.
        looked_open: set[str] = set()
        youtube = [item for item in items if _is_youtube(item.url)]
        catalogue = self._catalogue(adding=False) if youtube else None
        looked_up = [item for item in items if catalogue is None or item not in youtube]
        if catalogue is not None:
            for start in range(0, len(youtube), MAX_RESULTS):
                batch = youtube[start:start + MAX_RESULTS]
                try:
                    found = {item["id"]: item for item in catalogue.videos([ref.slug for ref in batch])}
                except YouTubeApiError as exc:
                    logger.info("Refreshing %d videos with yt-dlp, because the YouTube API could not: %s", len(batch), exc)
                    looked_up += batch
                    continue
                for ref in batch:
                    item = found.get(ref.slug)
                    if item is None:
                        missing.append(ref)
                    elif not mapping.is_pending(item):
                        details[ref.slug] = mapping.video(item, short=False)
                        try:
                            info = self._pending_info(ref.url)
                        except runner.YtDlpError as exc:
                            if (key := self.refused_access(str(exc))) is not None:
                                refused[ref.slug] = key
                            continue
                        # The API has no chapters; yt-dlp's lookup does.
                        details[ref.slug] = replace(details[ref.slug], chapters=_chapters(info))
                        access = _access(info)
                        if access is not None:
                            details[ref.slug] = replace(details[ref.slug], access=access)
                        else:
                            looked_open.add(ref.slug)
        for ref in looked_up:
            try:
                details[ref.slug] = self._video(self._pending_info(ref.url), ref.url)
                if details[ref.slug].access is None:
                    looked_open.add(ref.slug)
            except runner.YtDlpError as exc:
                if (key := self.refused_access(str(exc))) is not None:
                    refused[ref.slug] = key
                else:
                    logger.info("Skipping %s for now: %s", ref.url, exc)
        checked = self._missing_from_api(missing)
        return ItemRefresh(
            details=details | checked.details, removed=checked.removed, refused=refused | checked.refused,
            open=frozenset(looked_open) | checked.open,
        )

    def _refresh_from_listing(self, url: str, wanted: frozenset[str]) -> tuple[dict[str, VideoDetails], frozenset[str]]:
        """Titles from the collection's flat listing, which takes one request a page instead of one a video.

        The listing has no reliable description or picture, so those are kept. It
        has the length of most YouTube videos, the uploader when the site says, and
        the badge YouTube shows on a video only members or paying subscribers can watch.
        Returns those details, and which of the videos the listing says are open.
        """
        details: dict[str, VideoDetails] = {}
        listed_open: set[str] = set()
        for listing_url in self._implementation(url).listing_urls(url):
            try:
                listing = self._flat(listing_url)
            except runner.YtDlpError as exc:
                logger.info("Not refreshing from %s: %s", listing_url, exc)
                continue
            for entry in _entries(listing):
                if not isinstance(entry, dict) or not entry.get("id") or not entry.get("title"):
                    continue
                slug = video_slug(entry)
                entry_url = entry.get("url") or entry.get("webpage_url")
                if slug in wanted and entry_url and entry["title"] not in _UNAVAILABLE_TITLES:
                    duration = entry.get("duration")
                    details.setdefault(slug, VideoDetails(
                        slug=slug, url=entry_url, title=entry["title"], description=entry.get("description") or None,
                        duration=float(duration) if isinstance(duration, (int, float)) and duration > 0 else None,
                        author_name=entry.get("uploader") or entry.get("channel") or None,
                        access=_access(entry),
                    ))
                    if _listed_open(entry):
                        listed_open.add(slug)
        return details, frozenset(listed_open)

    @property
    def search_sites(self) -> tuple[Site, ...]:
        return sites.search_sites()

    def _site_implementation(self, site: Site) -> OtherSitesImplementation:
        return IMPLEMENTATIONS.get(site.key, OtherSitesImplementation)(site, self._info)

    def site_api_status(self, site: Site) -> SiteApiStatus:
        if site.site_api is None:
            raise ApiKeyRejected(f"VODLoft uses no API of {site.name}")
        return site_api_keys.status(site.key, site.site_api)

    def save_site_api(self, site: Site, values: Mapping[str, str]) -> None:
        if site.site_api is None:
            raise ApiKeyRejected(f"VODLoft uses no API of {site.name}")
        known = site_api_keys.load(site.key) or {}
        # A secret left empty keeps the one stored, so changing only the ID does not ask for the secret again.
        cleaned = {field.key: (values.get(field.key) or "").strip() or known.get(field.key, "") for field in site.site_api.fields}
        if missing := next((field for field in site.site_api.fields if not cleaned[field.key]), None):
            raise ApiKeyRejected(f"Fill in the {missing.label[:1].lower()}{missing.label[1:]}", field=missing.key)
        self._site_implementation(site).test_api(cleaned)
        site_api_keys.save(site.key, cleaned)

    def test_site_api(self, site: Site) -> None:
        values = site_api_keys.load(site.key)
        if values is None:
            raise ApiKeyRejected(f"The {site.site_api.name if site.site_api else 'API'} is not set up")
        try:
            self._site_implementation(site).test_api(values)
        except ApiKeyRejected as exc:
            site_api_keys.record_problem(site.key, str(exc))
            raise
        site_api_keys.record_problem(site.key, None)

    def remove_site_api(self, site: Site) -> None:
        site_api_keys.remove(site.key)

    def _signing_in(self, site: Site, *kinds: SignInKind) -> OtherSitesImplementation:
        if site.account_sign_in is None or site.account_sign_in.kind not in kinds:
            raise SignInRejected(f"VODLoft can't sign in on {site.name} this way")
        return self._site_implementation(site)

    def account_status(self, site: Site) -> AccountStatus:
        signed_in = site_accounts.load(site.key)
        if signed_in is None:
            return AccountStatus(signed_in=False)
        return AccountStatus(signed_in=True, account=signed_in.account, problem=signed_in.problem)

    def sign_in(self, site: Site, values: Mapping[str, str]) -> AccountStatus:
        signed_in = self._signing_in(site, SignInKind.PASSWORD, SignInKind.TOKEN).sign_in(values)
        site_accounts.save(site.key, signed_in)
        return self.account_status(site)

    def start_code_sign_in(self, site: Site) -> DeviceCode:
        return self._signing_in(site, SignInKind.DEVICE_CODE).start_code_sign_in()

    def finish_code_sign_in(self, site: Site, code: DeviceCode, stop: Callable[[float], bool]) -> AccountStatus:
        signed_in = self._signing_in(site, SignInKind.DEVICE_CODE).finish_code_sign_in(code, stop)
        site_accounts.save(site.key, signed_in)
        return self.account_status(site)

    def sign_out(self, site: Site) -> None:
        site_accounts.remove(site.key)

    def search(self, site: Site, query: str) -> SearchResults:
        """The Site's search, as its implementation does it. The same search within an hour is answered from memory."""
        query = " ".join(query.split())
        if not query:
            return SearchResults([])
        key = (site.key, query.casefold())
        now = time.monotonic()
        with self._cache_lock:
            cached = self._searches.get(key)
        if cached is not None and now - cached[0] < _SEARCH_CACHE_SECONDS:
            return cached[1]
        answer = self._site_implementation(site).search(query)
        with self._cache_lock:
            self._searches = {k: v for k, v in self._searches.items() if now - v[0] < _SEARCH_CACHE_SECONDS}
            self._searches[key] = (now, answer)
        return answer

    def quick_check_minutes(self, collections: Sequence[QuickCheckCollection]) -> int:
        """With a key, as often as the checks share allows after the daily re-scan, worked out once a quota day, when
        Google resets the quota, or when the checks share changes; RSS needs no quota."""
        settings = get_settings().youtube_api
        if api_key.load() is None:
            return quota.MIN_CHECK_MINUTES
        day = (quota.pacific_day(), settings.checks_quota)
        if self._check_interval is None or self._check_interval[0] != day:
            youtube = self._youtube_collections(collections)
            interval = quota.check_interval_minutes(
                self._check_costs(youtube), self._rescan_units(youtube), settings.checks_quota,
            )
            self._check_interval = (day, interval or quota.MIN_CHECK_MINUTES)
            logger.info("Quick checks of %d YouTube collections every %d minutes today", len(youtube), self._check_interval[1])
        return self._check_interval[1]

    @staticmethod
    def _youtube_collections(collections: Sequence[QuickCheckCollection]) -> list[QuickCheckCollection]:
        return [collection for collection in collections if mapping.youtube_ref(collection_url(collection.url)) is not None]

    @staticmethod
    def _rescan_units(collections: Sequence[QuickCheckCollection]) -> int:
        return quota.rescan_units([collection.episode_count for collection in collections])

    @staticmethod
    def _check_costs(collections: Sequence[QuickCheckCollection]) -> tuple[QuickCheckCost, ...]:
        """What a quick check of each YouTube collection costs: a call for each playlist it reads, or for one that
        holds only its lists, the call that finds them and a page of each 50 of its videos."""
        costs = []
        for collection in collections:
            if collection.lists_only:
                costs.append(QuickCheckCost(1 + max(math.ceil(collection.episode_count / 50), 1), collection.least_minutes))
            else:
                feeds = mapping.youtube_ref(collection_url(collection.url)).feed_playlist_count(collection.feeds)
                costs.append(QuickCheckCost(feeds, collection.least_minutes, feeds))
        return tuple(costs)

    def video_playback(self, *, slug: str, url: str, use_cookies: bool = True) -> Playback:
        return Playback(url=url, kind=PlaybackKind.YTDLP, command=runner.command(cookies=sites.cookies_for(url, use_cookies), warnings=True))

    def media_stream(self, url: str, *, audio: bool, use_cookies: bool = True) -> MediaStream | None:
        if not self.site_for(url).streams:
            raise NotImplementedError(f"{self.site_for(url).name} cannot stream episodes")
        return stream_of(runner.run_json("--no-playlist", url, cookies=sites.cookies_for(url, use_cookies)), audio=audio)

    def live_stream(self, url: str, *, use_cookies: bool = True) -> LiveStream | None:
        site = self.site_for(url)
        if StreamMethod.LIVE not in site.stream_methods:
            raise NotImplementedError(f"{site.name} cannot stream live episodes")
        return live_of(runner.run_json("--no-playlist", url, cookies=sites.cookies_for(url, use_cookies)), site.stream_video_heights)

    def media_tracks(self, url: str, *, use_cookies: bool = True) -> MediaTracks | None:
        site = self.site_for(url)
        if StreamMethod.HLS not in site.stream_methods:
            raise NotImplementedError(f"{site.name} cannot stream episodes as tracks")
        return tracks_of(runner.run_json("--no-playlist", url, cookies=sites.cookies_for(url, use_cookies)), site.stream_video_heights)

    def needs_cookies(self, error: str) -> bool:
        text = error.lower()
        return any(sign in text for sign in _SIGN_IN_ERRORS)

    def refused_access(self, error: str) -> str | None:
        return _refused_access(error)

    def program_status(self) -> ProgramStatus:
        last_update_at, last_update_error = runner.last_update()
        return ProgramStatus(
            name="yt-dlp", version=runner.version(),
            last_update_at=last_update_at, last_update_error=last_update_error,
        )

    def program_update_due(self) -> bool:
        return runner.update_due()

    def update_program(self) -> ProgramStatus:
        runner.update()
        return self.program_status()

    def problems(self) -> list[SourceProblem]:
        if api_key.load() is None:
            return []
        problems = []
        if problem := api_key.problem():
            problems.append(SourceProblem("YouTube API key does not work", problem.message, problem.fix_url))
        status = quota.status()
        if status.exhausted:
            problems.append(SourceProblem(
                "YouTube API quota used up",
                "Google says today's quota is used up. VODLoft uses RSS and yt-dlp until it resets at midnight "
                "Pacific time. Nothing is lost; checks are slower.",
            ))
        return problems

    def api_status(self, collections: Sequence[QuickCheckCollection] = ()) -> ApiStatus:
        key = api_key.load()
        youtube = self._youtube_collections(collections)
        status = quota.status()
        problem = api_key.problem() if key else None
        return ApiStatus(
            key_hint=api_key.hint(key) if key else None,
            shares=tuple(ApiQuotaShare(usage.share.value, usage.used, usage.limit) for usage in status.shares),
            daily_quota=status.daily_quota,
            exhausted=status.exhausted,
            resets_at=status.resets_at,
            problem=problem.message if problem else None,
            problem_fix_url=problem.fix_url if problem else None,
            collection_count=len(youtube),
            rescan_units=self._rescan_units(youtube),
            check_costs=self._check_costs(youtube),
        )

    @staticmethod
    def _test_key(key: str, *, stored: bool) -> None:
        try:
            YouTubeApiClient(key, stored=stored).test()
        except ApiKeyError as exc:
            raise ApiKeyRejected(str(exc), exc.fix_url) from exc
        except YouTubeApiError as exc:
            # The key may be fine; Google could not say right now.
            logger.info("Could not test the YouTube API key: %s", exc)

    def save_api_key(self, key: str) -> None:
        key = key.strip()
        if not key:
            raise ApiKeyRejected("Paste an API key")
        self._test_key(key, stored=False)
        api_key.save(key)

    def test_api_key(self) -> None:
        key = api_key.load()
        if key is None:
            raise ApiKeyRejected("No API key is set")
        self._test_key(key, stored=True)

    def remove_api_key(self) -> None:
        api_key.remove()
