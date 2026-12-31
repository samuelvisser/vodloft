from __future__ import annotations

import json
import logging
import threading
import time

import requests
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from downloader.ytdlp import is_drm_message, is_unsupported_url_message

from progress_plan import PlanTracker

from ..contract import (
    AccountStatus, DeviceCode, SignInKind, SignInRejected,
    Chapter,
    ANY_DOMAIN, ApiKeyRejected, CookiesStatus, combined_tags, CreatorDetails, CreatorTier, SectionRef, EpisodePublishStatus, EpisodeTag, ItemRef, ItemRefresh, ApiQuotaShare, ApiStatus, QuickCheckCollection, QuickCheckCost, DownloadOptions, Feature, LinkKind, LinkPreview, LiveStream, MediaStream, MediaTracks, Playback, PlaybackKind, ProgramStatus,
    ResolvedLink, SearchResults, CollectionDetails, Site, SiteApiStatus, SiteSetting, Source, SourceProblem, SponsorBlockSegment, StreamMethod, UpgradeOffer, VideoDetails, VideoFormat, VideoFormats,
    link_host, on_domain,
)
from .. import pacing, site_accounts, site_api_keys, ytdlp_runner as runner
from ..ytdlp_options import runs_shown_in
from . import sites, thumbnails
from .embedded import embedded_link
from .shared_lookups import SharedLookups
from .site_contracts import CONTRACTS
from .site_implementations import IMPLEMENTATIONS, OWN_SLUG_EXTRACTORS, OtherSitesImplementation
from .site_implementations.other_sites import access_of, counting

logger = logging.getLogger(__name__)

GENERIC_SITE = "Other sites · best effort"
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
# How often a collection can get a quick check through yt-dlp, unless a Site's API allows less often.
_QUICK_CHECK_MINUTES = 10


def _site(info: dict, site: Site) -> str:
    """What a looked-up link says it is on: the name of its Site, such as SoundCloud, or that only yt-dlp's generic
    extractor reads it."""
    if str(info.get("extractor_key") or "") == "Generic":
        return GENERIC_SITE
    return site.name


def video_slug(info: dict) -> str:
    """The id yt-dlp gives the video, prefixed by its extractor, except on a Site whose ids are slugs as they are
    (``own_slugs``)."""
    extractor = str(info.get("extractor_key") or info.get("ie_key") or "").lower()
    video_id = str(info["id"])
    if extractor.startswith(OWN_SLUG_EXTRACTORS):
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


_SPONSORBLOCK_URL = "https://sponsor.ajay.app/api/skipSegments"
_SPONSORBLOCK_TIMEOUT_SECONDS = 15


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


_reach, _reached = sites.reach, sites.reached


def _lookup(*args: str) -> dict:
    """Look up a link, the last argument, signed in on its Site. A video protected by DRM is looked up
    again for its details alone: with its protected formats, or without any where the Site gives none, such as a
    track on SoundCloud."""
    url, cookies = args[-1], sites.cookies_for(args[-1])
    try:
        return _reached(url, lambda reach: runner.run_json(*reach, *args, cookies=cookies))
    except runner.YtDlpError as exc:
        if not is_drm_message(str(exc)):
            raise
    info = _reached(url, lambda reach: runner.run_json(
        *reach, "--allow-unplayable-formats", "--ignore-no-formats-error", *args, cookies=cookies,
    ))
    return {**info, "_has_drm": True}


def _named_id(info: dict) -> str | None:
    """The id yt-dlp gives a list it tells no title of, where the id is a name, such as a Rumble channel's
    StevenCrowder; a number names nothing."""
    found = str(info.get("id") or "")
    return found if found and not found.isdigit() else None


def _thumbnail(info: dict, implementation: OtherSitesImplementation) -> str | None:
    # A playlist's own picture may be listed in sizes the Site never made; one without any it serves gets the still of
    # its first video.
    served = thumbnails.first_served(implementation.info_pictures(info))
    if served is None:
        first = next((entry for entry in info.get("entries") or [] if isinstance(entry, dict)), None)
        served = next(iter(implementation.info_pictures(first)), None) if first is not None else None
    return thumbnails.widest_still(served)


# What yt-dlp says when a video needs someone signed in: a bot check, an age check, members-only videos. Every
# extractor that asks for a sign-in through yt-dlp's own way of asking adds its hint about cookies or an account
# ("Use --cookies-from-browser or --cookies ...", "Use --username and --password ..."); the rest are the words of
# extractors that ask in their own.
_SIGN_IN_ERRORS = (
    "--cookies", "--username and --password", "sign in to confirm", "login required", "login_required",
    "authentication is required", "members-only", "members only", "join this channel", "registered users",
    "private video", "age-restricted",
)
# What yt-dlp says about a video that only the channel's members can watch.
# Patreon's posts for patrons only are the creator's members' too.
_MEMBERS_ERRORS = (
    "join this channel", "members-only", "members only", "available to this channel's members",
    "you do not have access to this post",
)
# What yt-dlp calls a video only the channel's members can watch.
_MEMBERS_AVAILABILITY = "subscriber_only"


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


def _refused_access(error: str) -> str | None:
    """The access yt-dlp says a video needs, from the error it gave for the video."""
    text = error.lower()
    return sites.MEMBERS_KEY if any(sign in text for sign in _MEMBERS_ERRORS) else None


def _entries(listing: dict) -> list[dict]:
    """The entries of a flat listing. Some extractors list each video by its link alone; such an entry gets the id the
    video's own extractor takes from that link, so it has the slug a lookup gives it."""
    return _identified(listing.get("entries") or [])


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
        # yt-dlp's info for a link, kept a while by link.
        self._infos: SharedLookups[dict] = SharedLookups()
        self._searches: dict[tuple[str, str], tuple[float, SearchResults]] = {}
        self._cache_lock = threading.Lock()
        # The implementation of each Site that has one of its own, made once: it may keep what it looked up.
        self._implementations: dict[str, OtherSitesImplementation] = {}

    @property
    def download_options(self) -> DownloadOptions:
        return sites.download_options()

    def site_for(self, url: str) -> Site:
        """The site of the yt-dlp extractor that handles the link: one Site for all of YouTube's domains."""
        return sites.site_for(url)

    def site_of(self, site_key: str) -> Site:
        return sites.site_of(site_key)

    def collection_link(self, url: str) -> str:
        return self._implementation(url).collection_link(url)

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

    # What Site implementations use to do part of their work the generic yt-dlp way (``site_implementations.YtDlp``)

    def info(self, url: str) -> dict:
        """The video info for a link. Adding a video right after looking up its link reuses the lookup, and asking
        for a link that is being looked up waits for that lookup, such as adding a video while Add media still looks
        it up. A video is the same lookup by whichever of its links its Site's implementation names one lookup."""
        return self._infos.get(
            self._lookup_key(url),
            lambda: (self._implementation(url).listing(url, 0) if "://" in url else None)
            or _lookup("--no-playlist", "--flat-playlist", "--playlist-items", "1", url),
            # The link yt-dlp found it at is the same lookup, such as the one Add collection asks with next.
            also_by=lambda info: self._lookup_key(info["webpage_url"]) if isinstance(info.get("webpage_url"), str) else None,
        )

    def _lookup_key(self, url: str) -> str:
        return self._implementation(url).lookup_key(url)

    def preview(self, url: str) -> LinkPreview | None:
        """What the link is, told quickly, as its Site's implementation can: such as the title and thumbnail of a
        YouTube video from YouTube's oEmbed, in well under a second.

        yt-dlp's full lookup takes several seconds; this shows the video while it runs, and lets the user go on
        with it. A video already looked up is answered from that lookup.
        """
        implementation = self._implementation(url)
        info = self._infos.kept(self._lookup_key(implementation.collection_link(url)))
        if info is not None and info.get("_type") != "playlist":
            return LinkPreview(
                title=info.get("title") or url, image_url=_thumbnail(info, implementation),
                author_name=info.get("uploader") or info.get("channel"), site=_site(info, implementation.site),
                kind=LinkKind.VIDEO, slug=video_slug(info), url=info.get("webpage_url") or url,
            )
        return implementation.quick_preview(url)

    def resolve(self, url: str, plan: PlanTracker | None = None) -> ResolvedLink | None:
        plan = plan or PlanTracker()
        with runs_shown_in(plan):
            return self._resolve(url, plan)

    def _resolve(self, url: str, plan: PlanTracker) -> ResolvedLink | None:
        implementation = self._implementation(url)
        url = implementation.collection_link(implementation.full_link(url))
        if sites.no_page_of_its_site(url):
            # Such as a YouTube video link without its id: not something to add, whatever the page leads to.
            return None
        if (link := implementation.api_link(url, plan)) is not None:
            return link
        if collection := implementation.api_collection(url, plan):
            return ResolvedLink(
                kind=LinkKind.COLLECTION, slug=collection.slug, url=collection.url, title=collection.title,
                description=collection.description, image_url=collection.image_url,
                author_name=collection.author_name, site=implementation.site.name,
            )
        with plan.step("ytdlp_info", f"Reading the link at {implementation.site.name} with yt-dlp"):
            try:
                info = self.info(url)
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
            implementation = self._implementation(embedded)
            url = implementation.played_on(embedded, url)
            with plan.step("ytdlp_embedded_info", f"Reading the video at {implementation.site.name} with yt-dlp"):
                info = self.info(url)
        site = _site(info, implementation.site)
        if info.get("_type") == "playlist":
            # Named and pictured as Add collection will name and picture it, such as by a SoundCloud artist's own.
            collection = implementation.complete_collection(self._collection(info, url, implementation), url)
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
            image_url=_thumbnail(info, implementation),
            author_name=info.get("uploader") or info.get("channel"),
            site=site,
            drm_protected=_drm_protected(info),
            live=info.get("live_status") == "is_live",
            access=access_of(info),
        )

    def _implementation(self, url: str) -> OtherSitesImplementation:
        """How yt-dlp does things on the link's Site, as that Site's implementation says. A bare id is a creator's on
        the Site whose creators VODLoft may know by their id alone (``creators_by_id``)."""
        if "://" in url:
            return self._implementation_for(sites.site_for(url))
        by_id = next(implementation for implementation in IMPLEMENTATIONS.values() if implementation.creators_by_id)
        return self._implementation_for(sites.site_of(by_id.key))

    def _implementation_for(self, site: Site) -> OtherSitesImplementation:
        own = IMPLEMENTATIONS.get(site.key)
        if own is None:
            return OtherSitesImplementation(site, self)
        with self._cache_lock:
            if site.key not in self._implementations:
                self._implementations[site.key] = own(sites.site_of(site.key), self)
            return self._implementations[site.key]

    def _flat(self, url: str, *options: str, limit: int | None = None) -> dict:
        """The page's flat listing: the one its Site's implementation makes itself, else yt-dlp's. ``limit`` is how
        many of its videos are wanted, the first first."""
        if (listing := self._implementation(url).listing(url, limit)) is not None:
            return listing
        items = ("--playlist-items", f"1:{limit}") if limit else ()
        cookies = sites.cookies_for(url)
        return _reached(url, lambda reach: runner.run_json(
            *reach, "--flat-playlist", *options, *items, url, cookies=cookies,
        ))

    def _listed_entries(self, url: str, *options: str, listed: Callable[[int], None] | None = None) -> list[dict]:
        """The entries of the page's whole flat listing, as ``_flat`` gives them, with ``listed`` hearing how many
        yt-dlp listed so far while it lists them."""
        if (listing := self._implementation(url).listing(url, None)) is not None:
            return _entries(listing)
        cookies = sites.cookies_for(url)
        return _identified(_reached(url, lambda reach: runner.run_listing(
            *reach, *options, url, cookies=cookies, listed=listed,
        )))

    def creator_of(self, url: str) -> str | None:
        """A channel's tab is the channel; an album belongs to its artist, and a playlist to the channel that made
        it."""
        implementation = self._implementation(url)
        return implementation.creator_of(url) if implementation.site.creators else None

    def creator_details(self, ref: str, plan: PlanTracker | None = None) -> CreatorDetails:
        """A creator and the sections of their page, as their Site's implementation finds them: a YouTube channel's
        tabs and playlists, or a Bandcamp or SoundCloud artist's albums, by the implementation's plan of steps.
        ``ref`` is the creator's link, or a YouTube channel's ID."""
        plan = plan or PlanTracker()
        with runs_shown_in(plan):
            return self._implementation(ref).creator_details(ref, plan)

    def creator_identity(self, ref: str, plan: PlanTracker | None = None) -> CreatorDetails:
        plan = plan or PlanTracker()
        with runs_shown_in(plan):
            return self._implementation(ref).creator_identity(ref, plan)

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
                entry_url = isinstance(entry, dict) and (entry.get("webpage_url") or entry.get("url"))
                if entry_url and entry.get("id"):
                    # A video a playlist lists twice keeps its first place.
                    slug = video_slug(entry)
                    items.setdefault(slug, ItemRef(slug, entry_url))
        return tuple(items.values())

    def video_details(self, url: str) -> VideoDetails:
        if (video := self._implementation(url).api_video(url)) is not None:
            return video
        info = self.info(url)
        if info.get("_type") == "playlist":
            raise runner.YtDlpError("This link is a playlist or channel, not a single video")
        return self.video(info, url)

    def creator_tiers(self, url: str) -> tuple[CreatorTier, ...]:
        return self._implementation(url).creator_tiers(url)

    def own_picture(self, url: str, image_url: str | None, *, locked: bool = False) -> bytes | None:
        if image_url and sites.site_for(url).copy_pictures:
            # A link that stopped working before it was copied leaves the video without a picture.
            if (copy := thumbnails.as_jpeg(image_url)) is not None:
                return copy
        elif not thumbnails.still_missing(image_url):
            return None
        return None if locked else thumbnails.first_frame(url, _reach(url))

    def video_formats(self, url: str) -> VideoFormats:
        if (formats := self._implementation(url).formats(url)) is not None:
            return formats
        info = self.info(url)
        if info.get("_type") == "playlist":
            raise runner.YtDlpError("This link is a playlist or channel, not a single video")
        return video_formats(info)

    def upgrade_offer(self, url: str, *, sponsorblock_categories: Sequence[str] = ()) -> UpgradeOffer:
        if (offer := self._implementation(url).upgrade_offer(url)) is not None:
            return offer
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

    def video(self, info: dict, url: str) -> VideoDetails:
        duration = info.get("duration")
        implementation = self._implementation(info.get("webpage_url") or url)
        return VideoDetails(
            slug=video_slug(info),
            url=info.get("webpage_url") or url,
            title=info.get("title") or url,
            description=info.get("description"),
            duration=float(duration) if isinstance(duration, (int, float)) else None,
            image_url=implementation.served_picture(_thumbnail(info, implementation)),
            author_name=info.get("uploader") or info.get("channel"),
            author_url=info.get("uploader_url") or info.get("channel_url"),
            published_at=_published_at(info),
            drm_protected=_drm_protected(info),
            access=access_of(info),
            access_refused=bool(info.get("_access_refused")),
            tag=implementation.episode_tag(info, url),
            publish_status=_publish_status(info),
            scheduled_at=_scheduled_at(info),
            chapters=_chapters(info),
        )

    @staticmethod
    def _collection(info: dict, url: str, implementation: OtherSitesImplementation) -> CollectionDetails:
        channel = info.get("channel") or info.get("uploader")
        # A channel's Videos tab is titled "<channel> - Videos"; the collection is the channel.
        is_channel = bool(info.get("channel_id")) and info.get("channel_id") == info.get("id")
        return CollectionDetails(
            slug=str(info.get("id") or url),
            url=info.get("webpage_url") or url,
            title=(channel if is_channel else info.get("title")) or channel or _named_id(info) or url,
            description=info.get("description") or None,
            image_url=_thumbnail(info, implementation),
            author_name=channel,
            author_url=info.get("channel_url") or info.get("uploader_url"),
        )

    def collection_details(self, url: str) -> CollectionDetails:
        implementation = self._implementation(url)
        url = implementation.collection_link(url)
        if collection := implementation.api_collection(url):
            return collection
        info = self.info(url)
        if info.get("_type") != "playlist":
            raise runner.YtDlpError("This link is a single video, not a channel or playlist")
        details = replace(self._collection(info, url, implementation), list_type=implementation.list_type(info, url))
        return implementation.complete_collection(details, url)

    def list_episodes(
        self, url: str, *, known: frozenset[str], feeds: frozenset[str] | None = None,
        listed: Callable[[int, int | None], None] | None = None,
        looking_up: Callable[[int, int], None] | None = None,
    ) -> Iterator[VideoDetails]:
        """A collection's videos, as its Site's implementation lists them, such as YouTube's through its API when a
        key is set; otherwise its listing, with every new video looked up on its own."""
        found = self._implementation(url).list_episodes(url, known, feeds, listed, looking_up)
        yield from found if found is not None else self._list_with_ytdlp(url, known, feeds, listed, looking_up)

    def look_up(self, url: str) -> VideoDetails | None:
        """One video through its Site's own API or yt-dlp, or None when it cannot be looked up."""
        try:
            if (video := self._implementation(url).api_video(url)) is not None:
                return video
            info = self.pending_info(url)
        except runner.YtDlpError as exc:
            logger.info("Skipping %s for now: %s", url, exc)
            return None
        return self.video(info, url)

    def pending_info(self, url: str) -> dict:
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
            cookies = sites.cookies_for(url)
            info = _reached(url, lambda reach: runner.run_json(
                *reach, "--no-playlist", "--ignore-no-formats-error", url, cookies=cookies,
            ))
        except runner.YtDlpError:
            raise error from None
        finally:
            pacing.pause(_LISTING_PAUSE_SECONDS, "lookup_spacing")
        if info.get("live_status") == "is_upcoming":
            return info
        if (locked := self._locked(info, str(error))) is not None:
            return locked
        raise error

    def _locked(self, info: dict, error: str) -> dict | None:
        """The info of a video yt-dlp described but gave no formats of because it needs an access the cookies don't
        have, such as a Patreon post for patrons only: kept as locked until VODLoft can download it."""
        if (key := _refused_access(error)) is None:
            return None
        url = str(info.get("webpage_url") or info.get("original_url") or "")
        if "://" in url:
            # The Site may tell more exactly what unlocks it.
            key = self._implementation(url).refused_access(info, key)
        return {**info, "availability": _MEMBERS_AVAILABILITY, "_access": key, "_access_refused": True}

    def check_pending(self, items: Sequence[ItemRef]) -> ItemRefresh:
        """Each item looked up through its Site's own API, or else with yt-dlp, which works for every site. A lookup
        that fails is only a removal when yt-dlp says the site no longer has the video."""
        details: dict[str, VideoDetails] = {}
        removed: set[str] = set()
        for ref in items:
            try:
                if (video := self._implementation(ref.url).api_video(ref.url)) is not None:
                    details[ref.slug] = video
                    continue
                info = self.pending_info(ref.url)
            except runner.YtDlpError as exc:
                if is_gone_message(str(exc)):
                    removed.add(ref.slug)
                else:
                    logger.info("Could not check %s: %s", ref.url, exc)
                continue
            details[ref.slug] = self.video(info, ref.url)
        return ItemRefresh(details=details, removed=frozenset(removed))

    def _list_with_ytdlp(
        self, url: str, known: frozenset[str], feeds: frozenset[str] | None = None,
        listed: Callable[[int, int | None], None] | None = None,
        looking_up: Callable[[int, int], None] | None = None,
    ) -> Iterator[VideoDetails]:
        entries = list(self.unseen_entries(url, known, feeds, listed).values())
        yield from self.from_entries(entries, counting(looking_up, len(entries)))

    def _batch_lookup(self, urls: list[str], looked_up: Callable[[int], None] | None = None) -> dict[str, dict]:
        """The info of each of the links that one yt-dlp run could look up, by link. What it couldn't is looked up
        again in one run that also takes videos without playable formats, of which only those protected by DRM
        (marked as ``_lookup`` marks them), upcoming ones and ones locked for members count, as a lookup on its own
        would take them. ``looked_up`` hears how many links the first run has looked up so far, as it goes."""
        cookies, reach = sites.cookies_for(urls[0]), _reach(urls[0])
        timeout = runner.LOOKUP_TIMEOUT_SECONDS + 15 * len(urls)

        def run(
            *options: str, links: list[str], heard: Callable[[int], None] | None = None,
        ) -> tuple[dict[str, dict], dict[str, str]]:
            try:
                infos, errors = runner.run_json_lines(
                    *reach, *options, "--no-playlist", *links, cookies=cookies, timeout=timeout, looked_up=heard,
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
                elif (locked := self._locked(info, errors.get(str(info.get("id")), ""))) is not None:
                    found[url] = locked
        return found

    def from_entries(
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
                    details = self.video(entry, entry_url)
                elif (info := found.get(entry_url)) is not None:
                    details = self.video(info, entry_url)
                else:
                    details = self._from_entry(entry)
                    done += 1
                    heard(done)
                if details:
                    yield details
            heard(min(len(entries), start + _LOOKUP_BATCH))

    def unseen_entries(
        self, url: str, known: frozenset[str], feeds: frozenset[str] | None = None,
        listed: Callable[[int, int | None], None] | None = None,
    ) -> dict[str, dict]:
        """The collection's listed videos VODLoft does not know yet, by slug, in the listing's order. ``listed`` hears
        how many videos the pages listed so far, known ones too, and of how many once they are all listed."""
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
                    listing_url, *implementation.listing_options,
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
        if details := self.look_up(entry_url):
            return details
        if access_of(entry):
            # yt-dlp cannot look up a members-only or premium video without the right cookies,
            # so it is kept from the listing, locked until VODLoft can download it.
            return self.video(entry, entry_url)
        return None

    def latest_items(self, url: str, *, feeds: frozenset[str] | None = None) -> list[ItemRef]:
        """A collection's newest videos as its Site's implementation finds them quickly, such as YouTube's through its
        API or RSS feed, else yt-dlp's listing."""
        found = self._implementation(url).latest_items(url, feeds)
        return found if found is not None else self._latest_with_ytdlp(url, feeds)

    def newest_episodes(self, url: str) -> list[VideoDetails]:
        """A collection's newest videos as its Site's implementation finds them quickly, else the first 15 of yt-dlp's
        listing without looking each one up."""
        implementation = self._implementation(url)
        if (found := implementation.newest_episodes(url)) is not None:
            return found
        url = implementation.collection_link(url)
        listing = self._flat(implementation.listing_urls(url)[0], limit=_LATEST_COUNT)
        return [
            self.video(entry, entry.get("url") or entry.get("webpage_url"))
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

    def _by_implementation(self, items: Sequence[ItemRef]) -> list[tuple[OtherSitesImplementation, list[ItemRef]]]:
        """The items by the implementation of their Site, in the order of the first of each."""
        groups: dict[int, tuple[OtherSitesImplementation, list[ItemRef]]] = {}
        for item in items:
            implementation = self._implementation(item.url)
            groups.setdefault(id(implementation), (implementation, []))[1].append(item)
        return list(groups.values())

    def item_details(self, items: Sequence[ItemRef]) -> dict[str, VideoDetails | None]:
        """Each item as its Site's implementation looks videos up, such as YouTube's through its API, else each looked
        up with yt-dlp."""
        details: dict[str, VideoDetails | None] = {item.slug: None for item in items}
        for implementation, group in self._by_implementation(items):
            found = implementation.item_details(group)
            details.update(found if found is not None else {item.slug: self.look_up(item.url) for item in group})
        return details

    def refresh_items(self, url: str, items: Sequence[ItemRef]) -> ItemRefresh:
        """What the collection's Site's implementation says of its videos, such as YouTube's through its API; else
        what the collection's flat listing says. A video missing from the listing may just be on a tab or page it did
        not list, so it stays as it is."""
        if (found := self._implementation(url).refresh_items(url, items)) is not None:
            return found
        listing, listed_open = self.listing_details(url, frozenset(item.slug for item in items))
        return ItemRefresh(details={item.slug: listing[item.slug] for item in items if item.slug in listing}, open=listed_open)

    def refresh_metadata(self, items: Sequence[ItemRef]) -> ItemRefresh:
        """What each item's Site's implementation says of its videos, such as YouTube's through its API; else each
        looked up with yt-dlp. A lookup that fails may just have been refused this time, so the video stays as it is,
        unless yt-dlp says it is for members."""
        refreshes = []
        for implementation, group in self._by_implementation(items):
            found = implementation.refresh_metadata(group)
            refreshes.append(found if found is not None else self.look_up_each(group))
        return ItemRefresh(
            details={slug: found for refresh in refreshes for slug, found in refresh.details.items()},
            removed=frozenset(slug for refresh in refreshes for slug in refresh.removed),
            refused={slug: key for refresh in refreshes for slug, key in refresh.refused.items()},
            open=frozenset(slug for refresh in refreshes for slug in refresh.open),
        )

    def look_up_each(self, items: Sequence[ItemRef], *, gone_removed: bool = False) -> ItemRefresh:
        """Each video looked up on its own. A video yt-dlp refuses for lack of an access is refused; with
        ``gone_removed``, one it says the Site no longer has is removed. One it can look up is still there, and open
        when it needs no access."""
        details: dict[str, VideoDetails] = {}
        removed: set[str] = set()
        refused: dict[str, str] = {}
        for ref in items:
            try:
                details[ref.slug] = self.video(self.pending_info(ref.url), ref.url)
            except runner.YtDlpError as exc:
                if gone_removed and is_gone_message(str(exc)):
                    removed.add(ref.slug)
                elif (key := self.refused_access(str(exc))) is not None:
                    refused[ref.slug] = key
                else:
                    logger.info("Skipping %s for now: %s", ref.url, exc)
        return ItemRefresh(
            details=details, removed=frozenset(removed), refused=refused,
            open=frozenset(slug for slug, found in details.items() if found.access is None),
        )

    def listing_details(self, url: str, wanted: frozenset[str]) -> tuple[dict[str, VideoDetails], frozenset[str]]:
        """Titles from the collection's flat listing, which takes one request a page instead of one a video.

        The listing has no reliable description or picture, so those are kept. It
        has the length of most videos, the uploader when the site says, and the
        access a Site marks a video with, such as YouTube's badge on a video only
        members or paying subscribers can watch.
        Returns those details, and which of the videos the listing says are open.
        """
        details: dict[str, VideoDetails] = {}
        listed_open: set[str] = set()
        implementation = self._implementation(url)
        for listing_url in implementation.listing_urls(url):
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
                        access=access_of(entry),
                    ))
                    if implementation.listed_open(entry):
                        listed_open.add(slug)
        return details, frozenset(listed_open)

    @property
    def search_sites(self) -> tuple[Site, ...]:
        return sites.search_sites()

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
        self._implementation_for(site).test_api(cleaned)
        site_api_keys.save(site.key, cleaned)

    def test_site_api(self, site: Site) -> None:
        values = site_api_keys.load(site.key)
        if values is None:
            raise ApiKeyRejected(f"The {site.site_api.name if site.site_api else 'API'} is not set up")
        try:
            self._implementation_for(site).test_api(values)
        except ApiKeyRejected as exc:
            site_api_keys.record_problem(site.key, str(exc))
            raise
        site_api_keys.record_problem(site.key, None)

    def remove_site_api(self, site: Site) -> None:
        site_api_keys.remove(site.key)

    def _signing_in(self, site: Site, *kinds: SignInKind) -> OtherSitesImplementation:
        if site.account_sign_in is None or site.account_sign_in.kind not in kinds:
            raise SignInRejected(f"VODLoft can't sign in on {site.name} this way")
        return self._implementation_for(site)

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
        answer = self._implementation_for(site).search(query)
        with self._cache_lock:
            self._searches = {k: v for k, v in self._searches.items() if now - v[0] < _SEARCH_CACHE_SECONDS}
            self._searches[key] = (now, answer)
        return answer

    def _api_key_implementations(self) -> list[OtherSitesImplementation]:
        """The implementations of the Sites whose contract ``takes_api_key``, such as YouTube's."""
        return [self._implementation_for(site) for site in self.api_key_sites]

    def _api_key_implementation(self) -> OtherSitesImplementation:
        """The implementation of the one Site yt-dlp's API key is for."""
        implementations = self._api_key_implementations()
        if len(implementations) != 1:
            raise NotImplementedError("yt-dlp takes an API key for exactly one Site")
        return implementations[0]

    def quick_check_minutes(self, collections: Sequence[QuickCheckCollection]) -> int:
        """As often as the API of a Site allows, where its implementation checks through it; else as often as yt-dlp
        and RSS allow, which need no quota."""
        minutes = [
            found for implementation in self._api_key_implementations()
            if (found := implementation.quick_check_minutes(collections)) is not None
        ]
        return max(minutes, default=_QUICK_CHECK_MINUTES)

    def video_playback(self, *, slug: str, url: str, use_cookies: bool = True) -> Playback:
        if (playback := self._implementation(url).playback(url, use_cookies)) is not None:
            return playback
        command = runner.command(cookies=sites.cookies_for(url, use_cookies), warnings=True)
        return Playback(url=url, kind=PlaybackKind.YTDLP, command=(*command, *_reach(url)))

    def media_stream(self, url: str, *, audio: bool, use_cookies: bool = True) -> MediaStream | None:
        implementation = self._implementation(url)
        if not implementation.site.streams:
            raise NotImplementedError(f"{implementation.site.name} cannot stream episodes")
        return implementation.stream_of(self._full_info(url, use_cookies), audio=audio)

    def live_stream(self, url: str, *, use_cookies: bool = True) -> LiveStream | None:
        implementation = self._implementation(url)
        if StreamMethod.LIVE not in implementation.site.stream_methods:
            raise NotImplementedError(f"{implementation.site.name} cannot stream live episodes")
        return implementation.live_of(self._full_info(url, use_cookies))

    def media_tracks(self, url: str, *, use_cookies: bool = True) -> MediaTracks | None:
        implementation = self._implementation(url)
        if StreamMethod.HLS not in implementation.site.stream_methods:
            raise NotImplementedError(f"{implementation.site.name} cannot stream episodes as tracks")
        return implementation.tracks_of(self._full_info(url, use_cookies))

    @staticmethod
    def _full_info(url: str, use_cookies: bool) -> dict:
        """A fresh lookup of the video with its formats, whose links run out."""
        cookies = sites.cookies_for(url, use_cookies)
        return _reached(url, lambda reach: runner.run_json(*reach, "--no-playlist", url, cookies=cookies))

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

    def _own_implementations(self) -> list[OtherSitesImplementation]:
        """The implementation of every Site that has one of its own."""
        return [self._implementation_for(sites.site_of(key)) for key in IMPLEMENTATIONS]

    def problems(self) -> list[SourceProblem]:
        found = [problem for implementation in self._api_key_implementations() for problem in implementation.api_problems()]
        return found + [problem for implementation in self._own_implementations() for problem in implementation.sign_in_problems()]

    def cookies_status(self, site_key: str) -> CookiesStatus | None:
        return self._implementation_for(sites.site_of(site_key)).cookies_status()

    def cookies_changed(self, site_key: str) -> None:
        self._implementation_for(sites.site_of(site_key)).cookies_changed()

    def download_lane(self, url: str) -> tuple[str, int] | None:
        implementation = self._implementation(url)
        streams = implementation.download_streams
        return (f"site:{implementation.site.key}", streams) if streams else None

    def has_access(self, key: str) -> bool | None:
        """What the implementation of the Site the access is its own of says, such as NPO Start's of NPO Plus."""
        return next((
            found for implementation in self._own_implementations()
            if any(access.key == key for access in CONTRACTS[implementation.site.key].accesses)
            and (found := implementation.has_access(key)) is not None
        ), None)

    def api_status(self, collections: Sequence[QuickCheckCollection] = ()) -> ApiStatus:
        return self._api_key_implementation().api_status(collections)

    def save_api_key(self, key: str) -> None:
        self._api_key_implementation().save_api_key(key)

    def test_api_key(self) -> None:
        self._api_key_implementation().test_api_key()

    def remove_api_key(self) -> None:
        self._api_key_implementation().remove_api_key()
