"""How yt-dlp does on YouTube what YouTube's contract says it has: a channel, its tabs and its playlists."""
from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from urllib.parse import parse_qs, urlsplit, urlunsplit

import requests

from config import get_settings
from progress_plan import PlanTracker, StageSpec

from ...contract import (
    LIST_TYPE, MAIN_TAG, ApiKeyRejected, ApiQuotaShare, ApiStatus, CollectionDetails, CreatorDetails, ItemRef,
    ItemRefresh, LinkKind, LinkPreview, LiveStream, MediaStream, MediaTracks, QuickCheckCollection, QuickCheckCost, SearchResults, SectionRef, SourceProblem,
    VideoDetails, link_host, on_domain,
)
from ... import ytdlp_runner as runner
from .. import sites, thumbnails, youtube_rss, youtube_search
from ..shared_lookups import SharedLookups
from ..youtube_api import (
    ApiKeyError, QuotaExceededError, Share, YouTubeApiClient, YouTubeApiError, key as api_key, mapping, quota,
)
from ..youtube_api.catalogue import Catalogue
from ..youtube_api.client import MAX_RESULTS
from .other_sites import OtherSitesImplementation, YtDlp, access_of, counting
from .youtube_streams import live_of, stream_of, tracks_of
from sources.ytdlp_options import keep_call_options

logger = logging.getLogger(__name__)

_YOUTUBE_CHANNEL = re.compile(r"^/(@[^/]+|channel/[^/]+|c/[^/]+|user/[^/]+)/?$")
_CHANNEL_PAGE = re.compile(r"^/(@[^/]+|channel/[^/]+|c/[^/]+|user/[^/]+)(?:/(?:videos|shorts|streams|playlists|featured))?/?$")
# A playlist's own picture on YouTube. YouTube serves it only under the signed link it lists it with; yt-dlp adds a
# widest form without the signature, which YouTube answers with a grey placeholder.
_UNSIGNED_PLAYLIST_PICTURE = re.compile(r"^https?://i\d?\.ytimg\.com/s_p/[^?]+$")
_LIVE_STATUSES = {"is_live", "is_upcoming", "was_live", "post_live"}
_OEMBED_URL = "https://www.youtube.com/oembed"
_OEMBED_TIMEOUT_SECONDS = 5


def collection_url(url: str) -> str:
    """A YouTube channel's link lists its tabs; the collection is its Videos tab."""
    parts = urlsplit(url)
    if on_domain(link_host(url), "youtube.com") and _YOUTUBE_CHANNEL.match(parts.path):
        return urlunsplit(parts._replace(path=parts.path.rstrip("/") + "/videos"))
    return url


def channel_root(url: str) -> str | None:
    """A YouTube channel's own link, without a tab, or None when the link is not a channel."""
    parts = urlsplit(url)
    if not on_domain(link_host(url), "youtube.com"):
        return None
    match = _CHANNEL_PAGE.match(parts.path)
    if not match:
        return None
    return urlunsplit(("https", "www.youtube.com", f"/{match.group(1)}", "", ""))


def pictures(info: dict) -> list[str]:
    """The pictures yt-dlp names for a video or playlist, the one it prefers first, without the unsigned forms of a
    playlist's picture that YouTube does not serve."""
    named = [
        t["url"] for t in reversed(info.get("thumbnails") or [])
        if isinstance(t, dict) and t.get("url") and not _UNSIGNED_PLAYLIST_PICTURE.match(t["url"])
    ]
    return [info["thumbnail"], *named] if info.get("thumbnail") else named


def picture(info: dict) -> str | None:
    """The picture yt-dlp names for a video or playlist, as it names it."""
    return next(iter(pictures(info)), None)


def video_id(url: str) -> str | None:
    """The id of the YouTube video a link is to, by whichever of its links, or None for any other link."""
    host = link_host(url)
    if not (on_domain(host, "youtube.com") or host == "youtu.be") or mapping.youtube_ref(url) is not None:
        return None
    from yt_dlp.extractor.youtube import YoutubeIE

    if YoutubeIE.suitable(url):
        return YoutubeIE.get_temp_id(url)
    # A video in a playlist, which yt-dlp looks up as the video alone.
    return (parse_qs(urlsplit(url).query).get("v") or [None])[0]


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


def _count(number: int) -> str:
    """A large count the way YouTube shows it, such as 1.2M."""
    for size, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if number >= size:
            return f"{number / size:.1f}".rstrip("0").rstrip(".") + suffix
    return str(number)


class YouTubeImplementation(OtherSitesImplementation):
    """YouTube, through the YouTube Data API when a key is set, its RSS feeds, and yt-dlp for the rest.

    The Source keeps one for as long as it runs, so what it keeps is shared: a collection looked up through the API, a
    channel's ID by its handle, and the quick-check interval of the quota day."""

    key = "youtube"
    list_keys = frozenset({LIST_TYPE})
    # YouTube's videos were VODLoft's first, so their ids are their slugs.
    own_slugs = "youtube"
    # A channel's ID is all VODLoft needs to know a channel by.
    creators_by_id = True
    # YouTube's listing only says how long ago a video came out, which yt-dlp turns into a date when asked: the only
    # date a video it cannot look up has.
    listing_options = ("--extractor-args", "youtubetab:approximate_date")

    def __init__(self, site, ytdlp: YtDlp) -> None:
        super().__init__(site, ytdlp)
        self._api_collections: SharedLookups[CollectionDetails | None] = SharedLookups()
        # A channel's handle never changes its ID, so it is looked up once.
        self._channel_ids: dict[str, str] = {}
        # The check interval of a quota day, worked out once when that day starts, with the checks share it was for.
        self._check_interval: tuple[tuple[date, int], int] | None = None

    def search(self, query: str) -> SearchResults:
        """Through the YouTube Data API while the search share has room, else through yt-dlp."""
        key = api_key.load()
        if key is None:
            reason = "no_key"
        elif quota.status().usage(Share.SEARCH).limit == 0:
            reason = "off"
        else:
            try:
                catalogue = Catalogue(YouTubeApiClient(key), (Share.SEARCH,))
                return SearchResults(youtube_search.search_api(catalogue, query), youtube_search.api_notice())
            except QuotaExceededError as exc:
                logger.info("Searching YouTube with yt-dlp, because the API quota is used up: %s", exc)
                reason = "quota"
            except YouTubeApiError as exc:
                logger.info("Searching YouTube with yt-dlp, because the API could not: %s", exc)
                reason = "error"
        return SearchResults(youtube_search.search_ytdlp(query), youtube_search.ytdlp_notice(reason))

    def collection_link(self, url: str) -> str:
        return collection_url(url)

    def lookup_key(self, url: str) -> str:
        """A video by its own link, so its short, live and shared links are one lookup."""
        found = video_id(url)
        return mapping.video_url(found) if found else url

    def info_pictures(self, info: dict) -> list[str]:
        return pictures(info)

    def listed_open(self, entry: dict) -> bool:
        """YouTube marks every video in a listing that only members or paying subscribers can watch, so a video
        without that mark is open."""
        return super().listed_open(entry) or access_of(entry) is None

    def quick_preview(self, url: str) -> LinkPreview | None:
        """The title and thumbnail of a video or playlist from YouTube's oEmbed, in well under a second, with what the
        link is, told from the link alone. A channel has no oEmbed."""
        found, ref = video_id(url), mapping.youtube_ref(url)
        if found is not None:
            kind, slug, link = LinkKind.VIDEO, found, mapping.video_url(found)
        elif ref is not None and ref.kind == "playlist":
            kind, slug, link = LinkKind.COLLECTION, ref.value, collection_url(url)
        else:
            return super().quick_preview(url)
        try:
            response = requests.get(_OEMBED_URL, params={"url": url, "format": "json"}, timeout=_OEMBED_TIMEOUT_SECONDS)
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.debug("No quick preview for %s: %s", url, exc)
            return None
        title = data.get("title") if isinstance(data, dict) else None
        if not title:
            return None
        return LinkPreview(
            title=str(title), image_url=data.get("thumbnail_url"), author_name=data.get("author_name"),
            site=self.site.name, kind=kind, slug=slug, url=link,
        )

    def episode_tag(self, info: dict, url: str) -> str:
        """Short and Livestream, as yt-dlp's full extraction of a YouTube video says.

        yt-dlp calls a premiere a video, also while it is upcoming or playing for
        the first time, so then a live status alone does not make it a livestream.
        A finished broadcast does.
        """
        if not str(info.get("extractor_key") or "").startswith("Youtube"):
            return MAIN_TAG
        media_type = info.get("media_type")
        if media_type in {"short", "livestream"}:
            return media_type
        live_status = info.get("live_status")
        if live_status == "was_live" or (media_type is None and live_status in _LIVE_STATUSES):
            return "livestream"
        if "/shorts/" in (info.get("webpage_url") or url):
            return "short"
        return MAIN_TAG

    def creator_root(self, url: str) -> str | None:
        return channel_root(collection_url(url))

    def creator_of(self, url: str) -> str | None:
        """A channel's tab is the channel, and a playlist belongs to the channel that made it."""
        if root := self.creator_root(url):
            return root
        if mapping.youtube_ref(collection_url(url)) is None:
            return None
        author = self.ytdlp.collection_details(url).author_url
        return self.creator_root(author) if author else None

    def is_creator_page(self, url: str) -> bool:
        """A channel's own link or its Videos tab, which stand for all its uploads. Not one playlist, nor only a
        channel's Shorts or Live tab."""
        ref = mapping.youtube_ref(collection_url(url))
        return ref is not None and ref.kind != "playlist" and ref.tab == "videos" and channel_root(collection_url(url)) is not None

    def is_list(self, url: str) -> bool:
        """A playlist, such as an album on YouTube Music."""
        ref = mapping.youtube_ref(collection_url(url))
        return ref is not None and ref.kind == "playlist"

    def creator_details(self, ref: str, plan: PlanTracker) -> CreatorDetails:
        """A channel through yt-dlp, which costs no API quota: its details, the feeds it has, and its playlists.
        ``ref`` is the channel's link or its ID.

        Each of the channel's pages is a lookup of its own, of a second or more, so they are all looked up at once."""
        root = channel_root(ref) if ref.startswith("http") else mapping.channel_url(ref)
        if root is None:
            raise runner.YtDlpError("This link is not a YouTube channel")
        main = next(type_ for type_ in self.feed_types if type_.key == "videos")
        with ThreadPoolExecutor(max_workers=len(self.feed_types) + 2, thread_name_prefix="channel-lookup", **keep_call_options()) as pool:
            listings = self.read_feeds(root, pool, plan)
            # The playlists take longest, so their step comes last.
            plan.add(
                StageSpec(id="releases", code="read_releases", label="Checking for releases"),
                StageSpec(id="playlists", code="read_lists", label=f"Reading the {self.site.section_list_names.plural}"),
            )
            playlists = plan.follow("playlists", pool.submit(self.playlists, root))
            releases = plan.follow("releases", pool.submit(self.has_releases, root))
            info = listings[main.key].result()
            channel_id = str(info.get("channel_id") or "")
            if not channel_id:
                raise runner.YtDlpError("YouTube did not say which channel this is")
            handle = info.get("uploader_id") if str(info.get("uploader_id") or "").startswith("@") else None
            # The handle's link is the one people paste, so a collection added from it before is recognised.
            root = f"https://www.youtube.com/{handle}" if handle else mapping.channel_url(channel_id)
            sections = self.feed_sections(root, listings) + playlists.result()
            has_releases = releases.result()
        pictures = {str(item.get("id")): item.get("url") for item in info.get("thumbnails") or [] if isinstance(item, dict)}
        followers = info.get("channel_follower_count")
        return CreatorDetails(
            ref=channel_id, url=root, title=str(info.get("channel") or info.get("uploader") or channel_id),
            handle=handle, description=info.get("description") or None,
            avatar_url=pictures.get("avatar_uncropped"), banner_url=pictures.get("banner_uncropped"),
            facts=(f"{_count(followers)} subscribers",) if isinstance(followers, int) else (),
            sections=tuple(sections),
            music=has_releases, music_reason="It has releases on YouTube Music" if has_releases else None,
        )

    def season_lists(self, url: str) -> list[SectionRef]:
        """A channel's playlists, newest first."""
        root = channel_root(collection_url(url))
        if root is None:
            raise runner.YtDlpError("This link is not a YouTube channel")
        return self.playlists(root)

    def playlists(self, root: str) -> list[SectionRef]:
        """The playlists a channel lists, newest first."""
        try:
            # A page YouTube refuses part way still leaves the playlists of the pages before it.
            listing = runner.run_json(
                "--flat-playlist", "--ignore-errors", f"{root}/playlists", cookies=sites.cookies_for(root), partial=True,
            )
        except runner.YtDlpError as exc:
            logger.info("Not listing the playlists of %s: %s", root, exc)
            return []
        entries = [
            entry for entry in listing.get("entries") or []
            if isinstance(entry, dict) and entry.get("id") and entry.get("title")
        ]
        # A channel may list hundreds of playlists, whose pictures are checked all at once.
        images = thumbnails.widest_stills([picture(entry) for entry in entries])
        found = []
        for entry, image in zip(entries, images):
            count = entry.get("playlist_count")
            found.append(self.section(
                str(entry["id"]), f"https://www.youtube.com/playlist?list={entry['id']}", LIST_TYPE, title=str(entry["title"]),
                item_count=count if isinstance(count, int) else None, image_url=image,
                description=entry.get("description") or None,
            ))
        return found

    def has_releases(self, root: str) -> bool:
        """Whether a channel has a Releases tab, which only music artists have. yt-dlp can't always list what is on
        it, but says when a channel has none. It is a guess the user can change: a channel can be an artist's and
        still be more than their music."""
        try:
            self.read(f"{root}/releases")
            return True
        except runner.YtDlpError as exc:
            logger.debug("%s has no releases: %s", root, exc)
            return False

    def listing_urls(self, url: str, feeds: frozenset[str] | None = None) -> list[str]:
        """For a channel's Videos tab, the tab of each of its feeds, of only ``feeds`` when given."""
        url = collection_url(url)
        ref = mapping.youtube_ref(url)
        if ref is None or ref.kind == "playlist" or ref.tab != "videos":
            return [url]
        parts = urlsplit(url)
        base = parts.path.rstrip("/").removesuffix("/videos")
        return [
            urlunsplit(parts._replace(path=f"{base}/{type_.path}")) for type_ in self.feed_types
            if feeds is None or type_.path in feeds
        ]

    def music_reason(self, url: str, details: CollectionDetails) -> str | None:
        """An album on YouTube Music, or a collection whose channel has releases on YouTube Music, as a music
        artist's has (see ``has_releases``)."""
        if parse_qs(urlsplit(url).query).get("list", [""])[0].startswith("OLAK5uy_"):
            return "It is an album on YouTube Music"
        root = channel_root(collection_url(url)) or (channel_root(details.author_url) if details.author_url else None)
        if root is not None and self.has_releases(root):
            return "Its channel has releases on YouTube Music"
        return None

    # Streams

    def stream_of(self, info: dict, *, audio: bool) -> MediaStream | None:
        return stream_of(info, audio=audio)

    def tracks_of(self, info: dict) -> MediaTracks | None:
        return tracks_of(info, self.site.stream_video_heights)

    def live_of(self, info: dict) -> LiveStream | None:
        return live_of(info, self.site.stream_video_heights)

    # The YouTube Data API and RSS feeds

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
            channel_id = self.read(url).get("channel_id")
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
                channel_id = self.read(url).get("channel_id")
            if not channel_id:
                return None
            self._channel_ids[name] = str(channel_id)
        return mapping.YouTubeRef("channel", self._channel_ids[name], ref.tab)

    def api_collection(self, url: str, plan: PlanTracker | None = None) -> CollectionDetails | None:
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
            with (plan or PlanTracker()).step("ytdlp_api", "Asking the YouTube API"):
                return self._api_collections.get(url, look_up, also_by=lambda collection: collection and collection.url)
        except (YouTubeApiError, runner.YtDlpError) as exc:
            logger.info("Looking %s up with yt-dlp, because the YouTube API could not: %s", url, exc)
            return None

    def list_episodes(
        self, url: str, known: frozenset[str], feeds: frozenset[str] | None,
        listed: Callable[[int, int | None], None] | None,
        looking_up: Callable[[int, int], None] | None = None,
    ) -> Iterator[VideoDetails] | None:
        """A collection's videos through the API when a key is set, which lists all of a channel's uploads in seconds.

        A channel's uploads playlist leaves out the videos only its members can
        watch, so the channel's tabs are listed with yt-dlp after the API too,
        which costs no quota. What that finds is asked of the API first, which
        still describes such a video by its ID, and only the rest is looked up.
        """
        catalogue = self._catalogue(adding=not known) if mapping.youtube_ref(collection_url(url)) else None
        if catalogue is None:
            return None
        try:
            ref = self._channel_ref(collection_url(url), catalogue)
            if ref is None:
                return None
            ids = [
                found for playlist_id in catalogue.playlist_ids(ref, feeds) for found in catalogue.video_ids(playlist_id)
            ]
        except (YouTubeApiError, runner.YtDlpError) as exc:
            logger.info("Listing %s with yt-dlp, because the YouTube API could not: %s", url, exc)
            return None
        return self._listed_through_api(url, catalogue, ref, ids, known, feeds, listed, looking_up)

    def _listed_through_api(
        self, url: str, catalogue: Catalogue, ref: mapping.YouTubeRef, ids: list[str], known: frozenset[str],
        feeds: frozenset[str] | None, listed: Callable[[int, int | None], None] | None,
        looking_up: Callable[[int, int], None] | None = None,
    ) -> Iterator[VideoDetails]:
        logger.info("Listing %s through the YouTube API", url)
        if listed is not None:
            listed(len(ids), len(ids))
        seen = set(known)
        new = [found for found in ids if found not in known]
        for details in self._details_from_api(catalogue, new, counting(looking_up, len(new))):
            seen.add(details.slug)
            yield details
        if ref.kind == "playlist":
            return
        try:
            # Also what the API listed but would not give details of, which yt-dlp may still see. The API's count
            # already says how many videos were listed.
            entries = self.ytdlp.unseen_entries(url, frozenset(seen), feeds, listed)
        except runner.YtDlpError as exc:
            logger.info("Not listing %s's members-only videos: %s", url, exc)
            return
        for details in self._details_from_api(catalogue, list(entries)):
            entry = entries.pop(details.slug, {})
            yield details if details.access else replace(details, access=access_of(entry))
        # Only what the API would not describe takes a while: a yt-dlp lookup each.
        yield from self.ytdlp.from_entries(list(entries.values()), counting(looking_up, len(entries)))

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
                for found in batch:
                    details = self.ytdlp.look_up(mapping.video_url(found))
                    one_more()
                    if details:
                        yield details
                continue
            for item in items:
                if mapping.is_pending(item):
                    # Only yt-dlp tells when an upcoming video starts and whether it is a premiere.
                    details = self.ytdlp.look_up(mapping.video_url(item["id"]))
                elif mapping.may_be_premiere(item):
                    # yt-dlp calls a finished premiere a video and a livestream a livestream.
                    details = self.ytdlp.look_up(mapping.video_url(item["id"])) or mapping.video(item, short=False)
                else:
                    details = mapping.video(item, short=item["id"] in shorts)
                one_more()
                if details:
                    yield details
            # What the API would not describe is done too.
            done = max(done, min(len(ids), start + MAX_RESULTS))
            if looked_up is not None:
                looked_up(done)

    def latest_items(self, url: str, feeds: frozenset[str] | None) -> list[ItemRef] | None:
        """A collection's 50 newest videos through the API, else its RSS feed's 15."""
        url = collection_url(url)
        if mapping.youtube_ref(url) is None:
            return None
        catalogue = self._catalogue(adding=False)
        if catalogue is not None:
            try:
                ref = self._channel_ref(url, catalogue)
                if ref is not None:
                    return [ItemRef(found, mapping.video_url(found))
                            for playlist_id in catalogue.playlist_ids(ref, feeds) for found in catalogue.latest_ids(playlist_id)]
            except (YouTubeApiError, runner.YtDlpError) as exc:
                logger.info("Checking %s without the YouTube API, because it could not: %s", url, exc)
        try:
            ref = self._channel_ref(url, None)
            if ref is not None:
                ids = [found for feed in _feeds(ref, feeds) for found in youtube_rss.latest_video_ids(**feed)]
                return [ItemRef(found, mapping.video_url(found)) for found in ids]
        except (youtube_rss.FeedError, runner.YtDlpError) as exc:
            logger.info("Checking %s with yt-dlp, because its RSS feed could not be read: %s", url, exc)
        return None

    def newest_episodes(self, url: str) -> list[VideoDetails] | None:
        """A collection's 50 newest videos through the API, for 2 units, else its RSS feed's 15."""
        url = collection_url(url)
        if mapping.youtube_ref(url) is None:
            return None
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
        return None

    def item_details(self, items: Sequence[ItemRef]) -> dict[str, VideoDetails | None] | None:
        """The videos through the API, 50 a unit."""
        catalogue = self._catalogue(adding=False)
        if catalogue is None:
            return None
        details: dict[str, VideoDetails | None] = {item.slug: None for item in items}
        for video in self._details_from_api(catalogue, [item.slug for item in items]):
            details[video.slug] = video
        return details

    def refresh_items(self, url: str, items: Sequence[ItemRef]) -> ItemRefresh | None:
        """The videos through the API, 50 a unit; a batch the API could not answer from yt-dlp's listing.

        A video the API leaves out may be gone, and yt-dlp is asked whether it is
        (see ``_missing_from_api``).

        The API cannot tell a members-only video, so the listing is read for
        those too: it marks the videos only members or paying subscribers can
        watch, and a video it marks keeps that access in the API's details.
        """
        catalogue = self._catalogue(adding=False)
        if catalogue is None:
            return None
        details: dict[str, VideoDetails] = {}
        missing: list[ItemRef] = []
        listing, listed_open = self.ytdlp.listing_details(url, frozenset(item.slug for item in items))
        listed: list[str] = []
        slugs = [item.slug for item in items]
        for start in range(0, len(slugs), MAX_RESULTS):
            batch = slugs[start:start + MAX_RESULTS]
            try:
                found = {item["id"]: item for item in catalogue.videos(batch)}
            except YouTubeApiError as exc:
                logger.info("Refreshing %d videos with yt-dlp, because the YouTube API could not: %s", len(batch), exc)
                listed += batch
                continue
            for slug in batch:
                if slug in found:
                    details[slug] = mapping.video(found[slug], short=False)
                    if (listed_video := listing.get(slug)) is not None and listed_video.access is not None:
                        details[slug] = replace(details[slug], access=listed_video.access)
                else:
                    missing.append(ItemRef(slug, mapping.video_url(slug)))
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
        return self.ytdlp.look_up_each(items, gone_removed=True)

    def refresh_metadata(self, items: Sequence[ItemRef]) -> ItemRefresh | None:
        """The videos through the API, 50 a unit; a batch the API could not answer one by one with yt-dlp.

        A video the API leaves out may be gone, and yt-dlp is asked whether it is
        (see ``_missing_from_api``).

        The API has no chapters, which YouTube often adds hours after a stream ends, and cannot
        tell a members-only video, so a video it answered is looked up with yt-dlp as well, for
        its chapters and its access.
        """
        catalogue = self._catalogue(adding=False)
        if catalogue is None:
            return None
        details: dict[str, VideoDetails] = {}
        missing: list[ItemRef] = []
        refused: dict[str, str] = {}
        # What yt-dlp could look up and says needs no access.
        looked_open: set[str] = set()
        looked_up: list[ItemRef] = []
        for start in range(0, len(items), MAX_RESULTS):
            batch = items[start:start + MAX_RESULTS]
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
                        info = self.ytdlp.pending_info(ref.url)
                    except runner.YtDlpError as exc:
                        if (key := self.ytdlp.refused_access(str(exc))) is not None:
                            refused[ref.slug] = key
                        continue
                    details[ref.slug] = replace(details[ref.slug], chapters=self.ytdlp.video(info, ref.url).chapters)
                    access = access_of(info)
                    if access is not None:
                        details[ref.slug] = replace(details[ref.slug], access=access)
                    else:
                        looked_open.add(ref.slug)
        each = self.ytdlp.look_up_each(looked_up)
        checked = self._missing_from_api(missing)
        return ItemRefresh(
            details=details | each.details | checked.details, removed=checked.removed,
            refused=refused | each.refused | checked.refused, open=frozenset(looked_open) | each.open | checked.open,
        )

    # The API key

    def quick_check_minutes(self, collections: Sequence[QuickCheckCollection]) -> int | None:
        """With a key, as often as the checks share allows after the daily re-scan, worked out once a quota day, when
        Google resets the quota, or when the checks share changes; RSS needs no quota."""
        settings = get_settings().youtube_api
        if api_key.load() is None:
            return None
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

    def api_problems(self) -> list[SourceProblem]:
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

    def api_status(self, collections: Sequence[QuickCheckCollection]) -> ApiStatus:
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
