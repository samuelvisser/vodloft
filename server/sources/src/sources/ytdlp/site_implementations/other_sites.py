"""OtherSitesImplementation: how yt-dlp does on any site what that site's contract says it has.

A site's contract (``site_contracts``) says what the site has; its implementation here says how yt-dlp gets it there.
``OtherSitesImplementation`` does everything the generic yt-dlp way, for every site without an implementation of its
own; a site's own implementation subclasses it and overrides only what yt-dlp has to do differently there, the way
its contract subclasses ``OtherSites``. Only the yt-dlp Source uses implementations.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Executor, Future
from typing import ClassVar, Protocol
from urllib.parse import urljoin, urlsplit

from progress_plan import PlanTracker, StageSpec

from ...contract import (
    MAIN_TAG, ApiKeyRejected, ApiStatus, CollectionDetails, CookiesStatus, CreatorDetails, CreatorTier, DeviceCode, ItemRef,
    ItemRefresh, LinkKind, LinkPreview, LiveStream, MediaStream, MediaTracks, Playback, QuickCheckCollection, ResolvedLink,
    SearchResults, SectionRef, SectionRole, SignInRejected, Site, SourceProblem, UpgradeOffer, VideoDetails, VideoFormats,
    link_host,
)
from ...site_accounts import SignedIn
import requests

from ... import ytdlp_runner as runner
from .. import sites
from ..site_contracts import YtdlpFeedSectionType

logger = logging.getLogger(__name__)

_SHARE_TIMEOUT_SECONDS = 15
_BROWSER = "Mozilla/5.0"
_OPEN_AVAILABILITIES = frozenset({"public", "unlisted"})
# A part of a link's path that names a playlist, such as "playlist" or "video-playlists". Not a query, which often
# names the playlist a single video is played from.
_PLAYLIST_PART = re.compile(r"(?:^|[-_])playlists?$", re.IGNORECASE)
_ACCESS_BY_AVAILABILITY = {"subscriber_only": sites.MEMBERS_KEY, "premium_only": sites.PREMIUM_KEY}


def counting(looking_up: Callable[[int, int], None] | None, total: int) -> Callable[[int], None] | None:
    """``looking_up`` told how many of the ``total`` new videos are looked up."""
    if looking_up is None:
        return None
    return lambda done: looking_up(done, total)


def access_of(info: dict) -> str | None:
    """yt-dlp marks a video only the channel's members can watch as ``subscriber_only``, and one only
    the site's paying subscribers can watch as ``premium_only``. A Site that tells more exactly what unlocks a video
    gives its ``_access``."""
    return info.get("_access") or _ACCESS_BY_AVAILABILITY.get(info.get("availability"))


class YtDlp(Protocol):
    """What the yt-dlp Source does the generic yt-dlp way, for an implementation that does part of the work its own
    way and the rest as any site."""

    def info(self, url: str) -> dict:
        """Looks a link up: its first item, or the video itself, kept a while."""

    def pending_info(self, url: str) -> dict:
        """Looks a video up afresh, also one that is upcoming or locked for members."""

    def look_up(self, url: str) -> VideoDetails | None:
        """One video, or None when it cannot be looked up."""

    def video(self, info: dict, url: str) -> VideoDetails:
        """A video as yt-dlp's info describes it."""

    def collection_details(self, url: str) -> CollectionDetails:
        """The collection at the link."""

    def unseen_entries(
        self, url: str, known: frozenset[str], feeds: frozenset[str] | None = None,
        listed: Callable[[int, int | None], None] | None = None,
    ) -> dict[str, dict]:
        """The collection's listed videos not in ``known``, by slug, in the listing's order."""

    def from_entries(
        self, entries: list[dict], looked_up: Callable[[int], None] | None = None,
    ) -> Iterator[VideoDetails]:
        """Listed videos, each looked up. ``looked_up`` hears how many of them are done."""

    def listing_details(self, url: str, wanted: frozenset[str]) -> tuple[dict[str, VideoDetails], frozenset[str]]:
        """What the collection's flat listing says of the wanted videos, and which of them it says are open."""

    def refused_access(self, error: str) -> str | None:
        """The access yt-dlp's error says a video needs."""

    def look_up_each(self, items: Sequence[ItemRef], *, gone_removed: bool = False) -> ItemRefresh:
        """Each video looked up on its own. A video yt-dlp refuses for lack of an access is refused; with
        ``gone_removed``, one it says the Site no longer has is removed."""


class OtherSitesImplementation:
    key: ClassVar[str | None] = None
    """The key of the Site the implementation is for; None for every site without one of its own."""
    list_keys: ClassVar[frozenset[str]] = frozenset()
    """The keys of the Site's section types besides its feeds that ``creator_details`` finds, such as playlists.
    Feeds are read by their path, so each section type of the Site's contract is a feed or one of these."""
    own_slugs: ClassVar[str | None] = None
    """The yt-dlp extractor whose video ids are the videos' slugs as they are, without the extractor's name in front."""
    creators_by_id: ClassVar[bool] = False
    """Whether VODLoft may know a creator on the Site by their id alone, without a link."""
    listing_options: ClassVar[tuple[str, ...]] = ()
    """What yt-dlp is told when it lists a collection's videos, such as to work out a date the listing only says
    roughly."""

    def __init__(self, site: Site, ytdlp: YtDlp) -> None:
        self.site = site
        self.ytdlp = ytdlp

    def read(self, url: str) -> dict:
        """Looks a link up through yt-dlp: its first item, or the video itself."""
        return self.ytdlp.info(url)

    def full_link(self, url: str) -> str:
        """The page a share link of the Site (``share_hosts``, ``share_paths``) leads to, when that is one of the Site's
        own pages with media; any other link as it is, such as a share link that leads to a sign-in page."""
        if sites.share_link_site(url) != self.site.key:
            return url
        try:
            response = requests.head(url, headers={"User-Agent": _BROWSER}, timeout=_SHARE_TIMEOUT_SECONDS, allow_redirects=False)
        except requests.RequestException as exc:
            logger.info("Could not follow the share link %s: %s", url, exc)
            return url
        target = urljoin(url, response.headers.get("Location") or "")
        if (
            not response.is_redirect or sites.share_link_site(target) or sites.site_for(target).key != self.site.key
            or sites.no_page_of_its_site(target)
        ):
            return url
        return self.shared_page(target)

    def shared_page(self, url: str) -> str:
        """The page a share link led to, as VODLoft keeps it."""
        return url

    def collection_link(self, url: str) -> str:
        """The page a collection of the link lists, such as a channel's videos for its front page; the link itself
        when it lists one already."""
        return url

    def lookup_key(self, url: str) -> str:
        """What a lookup of the link is kept by: the link, or one link for all the links of one video."""
        return url

    def played_on(self, link: str, page: str) -> str:
        """The link of a player that the page at ``page`` plays, as yt-dlp is to read it: the link itself."""
        return link

    def info_pictures(self, info: dict) -> list[str]:
        """The pictures yt-dlp names for a video or playlist, the one it prefers first."""
        named = [t["url"] for t in reversed(info.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
        return [info["thumbnail"], *named] if info.get("thumbnail") else named

    def quick_preview(self, url: str) -> LinkPreview | None:
        """What the link is, told quickly while yt-dlp looks it up: a creator's page or a list, as its link alone says.
        There is no quick title for it; the full lookup gives that, and the id the collection is known by."""
        link = self.collection_link(url)
        if not (self.is_creator_page(link) or self.is_list(link)):
            return None
        return LinkPreview(title=None, site=self.site.name, kind=LinkKind.COLLECTION, url=link)

    def api_collection(self, url: str, plan: PlanTracker | None = None) -> CollectionDetails | None:
        """The collection through the Site's own API, or None to ask yt-dlp."""
        return None

    def api_link(self, url: str, plan: PlanTracker | None = None) -> ResolvedLink | None:
        """What the link is, through the Site's own API, or None to ask yt-dlp."""
        return None

    def api_video(self, url: str) -> VideoDetails | None:
        """The video, looked up afresh through the Site's own API, or None to ask yt-dlp."""
        return None

    def listed_open(self, entry: dict) -> bool:
        """Whether a listing says anyone may watch the video: only when yt-dlp says so."""
        return entry.get("availability") in _OPEN_AVAILABILITIES

    def listing(self, url: str, limit: int | None = None) -> dict | None:
        """A page's videos, as yt-dlp's flat listing of it gives them, for a page the implementation lists itself
        because yt-dlp can't, or can only slowly, such as Patreon's; None for yt-dlp to list it. ``limit`` is how many
        videos are wanted, the first first, and 0 for the page alone. An entry may be complete, such as a video the
        Site locks, with what a lookup would give: its ``_access`` and ``_access_refused``; it is then not looked up."""
        return None

    def refused_access(self, info: dict, key: str) -> str:
        """The access a video needs that yt-dlp could not get for lack of ``key``, where the Site tells it more
        exactly, such as the cheapest of the creator's tiers that unlocks a Patreon post."""
        return key

    def creator_tiers(self, url: str) -> tuple[CreatorTier, ...]:
        """The paid tiers of the creator a link is of, on a Site whose creators set up tiers of their own."""
        return ()

    def served_picture(self, url: str | None) -> str | None:
        """The picture yt-dlp gives a video, or None when the Site is known not to serve it, so that VODLoft shows its
        own picture instead of an empty one."""
        return url

    def episode_tag(self, info: dict, url: str) -> str:
        """Which of the Site's episode tags yt-dlp's full lookup of a video gives it."""
        return MAIN_TAG

    def test_api(self, values: dict[str, str]) -> None:
        """Ask the Site's own API (``Site.site_api``) once with these values. Raises ApiKeyRejected when the Site does
        not accept them."""
        raise runner.YtDlpError(f"VODLoft uses no API of {self.site.name}")

    def sign_in(self, values: Mapping[str, str]) -> SignedIn:
        """Sign in on the Site with what the user filled in for its ``PASSWORD`` or ``TOKEN`` account sign-in
        (``Site.account_sign_in``). Raises SignInRejected when the Site does not accept it."""
        raise SignInRejected(f"VODLoft can't sign in on {self.site.name} with an account")

    def start_code_sign_in(self) -> DeviceCode:
        """Ask the Site for a code the user enters on its own page, for a ``DEVICE_CODE`` account sign-in."""
        raise SignInRejected(f"VODLoft can't sign in on {self.site.name} with a code")

    def finish_code_sign_in(self, code: DeviceCode, stop: Callable[[float], bool]) -> SignedIn:
        """Wait until the user entered the code; ``stop`` waits the seconds it is given and tells whether to give up.
        Raises SignInCodeEnded when the code ran out or the user turned it down."""
        raise SignInRejected(f"VODLoft can't sign in on {self.site.name} with a code")

    def renew_sign_in(self, signed_in: SignedIn) -> SignedIn:
        """The sign-in again, before it runs out (``SignedIn.renew_at``). Raises SignInRejected when the Site no
        longer accepts it."""
        raise SignInRejected(f"VODLoft can't renew a sign-in on {self.site.name}")

    def search(self, query: str) -> SearchResults:
        """The Site's collections and videos whose name matches the query, on a Site whose contract makes it
        ``searchable``."""
        raise runner.YtDlpError(f"VODLoft can't search {self.site.name}")

    # Creators

    def creator_root(self, url: str) -> str | None:
        """The creator's own page that a link of theirs belongs to, such as a channel for one of its playlists; None
        when the link belongs to no creator VODLoft knows on the Site."""
        return None

    def creator_of(self, url: str) -> str | None:
        """The creator a collection of the link belongs to, which may take a lookup."""
        return self.creator_root(url)

    def complete_collection(self, details: CollectionDetails, url: str) -> CollectionDetails:
        """The collection of the link as yt-dlp describes it, with what yt-dlp leaves out or names its own way filled
        in, such as an artist account's name and picture."""
        return details

    def list_type(self, info: dict, url: str) -> str | None:
        """Which of the Site's types of list the link is, as yt-dlp describes it, for a Site whose lists come in
        several types that their links don't tell apart."""
        return None

    def is_creator_page(self, url: str) -> bool:
        """Whether the link stands for all of a creator's uploads, so that a collection of it can make the creator's
        lists its seasons."""
        return False

    def is_list(self, url: str) -> bool:
        """Whether the link is one of the Site's lists, rather than a creator's page or one of its feeds. A Site that
        tells its lists apart itself says so in its implementation; on every other Site, a link with a playlist in
        its path, such as ``/playlist/123`` or ``/video-playlists/123``, is taken for one."""
        return any(_PLAYLIST_PART.search(part) for part in urlsplit(url).path.split("/"))

    def creator_details(self, ref: str, plan: PlanTracker) -> CreatorDetails:
        """The creator, looked up by steps the implementation adds to ``plan`` and runs."""
        raise runner.YtDlpError(f"VODLoft can't add creators from {self.site.name}")

    def creator_identity(self, ref: str, plan: PlanTracker) -> CreatorDetails:
        """Who the creator is, for a collection that joins them; a Site that opens each of a creator's lists to list
        them skips that here."""
        return self.creator_details(ref, plan)

    def season_lists(self, url: str) -> list[SectionRef]:
        """The creator's lists that can be the seasons of a collection of theirs, newest first."""
        raise runner.YtDlpError(f"{self.site.name} has no lists VODLoft can make seasons of")

    @property
    def feed_types(self) -> tuple[YtdlpFeedSectionType, ...]:
        return tuple(type_ for type_ in self.site.section_types if isinstance(type_, YtdlpFeedSectionType))

    def read_feeds(self, root: str, pool: Executor, plan: PlanTracker) -> dict[str, Future]:
        """Starts looking up each of the Site's feeds on the creator's page, all at once, each a step of ``plan``. A
        feed besides the main one that is not there, such as a creator without Shorts, is skipped."""
        plan.add(*(
            StageSpec(id=f"feed_{type_.key}", code="read_feed", label=f"Reading the {type_.names.plural}")
            for type_ in self.feed_types
        ))
        return {
            type_.key: plan.follow(
                f"feed_{type_.key}", pool.submit(self.read, f"{root}/{type_.path}"),
                failed="failed" if type_.role is SectionRole.MAIN else "skipped",
            )
            for type_ in self.feed_types
        }

    def feed_sections(self, root: str, listings: Mapping[str, Future]) -> list[SectionRef]:
        """The creator's feeds, from ``read_feeds``: each one the creator has. A feed besides the main one, such as
        Shorts, only counts when it lists something."""
        sections = []
        for type_ in self.feed_types:
            try:
                listing = listings[type_.key].result()
            except runner.YtDlpError as exc:
                # A creator without Shorts or livestreams has no such page.
                logger.debug("%s has no %s: %s", root, type_.path, exc)
                continue
            if listing.get("entries") or type_.role is SectionRole.MAIN:
                sections.append(SectionRef(ref=type_.path, url=f"{root}/{type_.path}", type=type_))
        return sections

    # Collections

    def listing_urls(self, url: str, feeds: frozenset[str] | None = None) -> list[str]:
        """The pages that list a collection's videos; for a creator's page, the page of each of its feeds, or of only
        the feeds whose refs are ``feeds``."""
        return [url]

    def all_music(self, url: str, newest_albums: int | None = None) -> list[dict] | None:
        """yt-dlp's flat entries of everything on an artist's page of all their music, which no single listing has;
        None for any other link, which ``listing_urls`` lists."""
        return None

    def music_reason(self, url: str, details: CollectionDetails) -> str | None:
        """Why a collection of the link is likely music, or None."""
        return f"It is on {self.site.name}, a site for music" if self.site.audio_only else None

    # Where the Site has a quicker way than yt-dlp, such as its own API or feed. Each answers None for yt-dlp's way.

    def list_episodes(
        self, url: str, known: frozenset[str], feeds: frozenset[str] | None,
        listed: Callable[[int, int | None], None] | None,
        looking_up: Callable[[int, int], None] | None = None,
    ) -> Iterator[VideoDetails] | None:
        """The collection's videos not in ``known``. ``looking_up`` hears how many of the new videos are looked up."""
        return None

    def latest_items(self, url: str, feeds: frozenset[str] | None) -> list[ItemRef] | None:
        """The collection's newest videos, by their links alone."""
        return None

    def newest_episodes(self, url: str) -> list[VideoDetails] | None:
        """The collection's newest videos, with what a listing says of them."""
        return None

    def item_details(self, items: Sequence[ItemRef]) -> dict[str, VideoDetails | None] | None:
        """Each of the videos, or None for one that could not be looked up."""
        return None

    def refresh_items(self, url: str, items: Sequence[ItemRef]) -> ItemRefresh | None:
        """What the collection's videos are like now."""
        return None

    def refresh_metadata(self, items: Sequence[ItemRef]) -> ItemRefresh | None:
        """What the videos are like now, each looked up."""
        return None

    # Downloads, where the Site gives a video's stream itself. Each answers None for yt-dlp's way.

    def playback(self, url: str, use_cookies: bool = True) -> Playback | None:
        """What a download of the video downloads, such as the stream the Site's own player is given."""
        return None

    def formats(self, url: str) -> VideoFormats | None:
        """What the video can be downloaded as."""
        return None

    def upgrade_offer(self, url: str) -> UpgradeOffer | None:
        """What the video is offered as now, for the upgrade check."""
        return None

    # The account the Site's cookies file signs in, where the Site tells what it gives

    def has_access(self, key: str) -> bool | None:
        """Whether VODLoft can download what needs one of the Site's own accesses; None when only a download can tell."""
        return None

    @property
    def download_streams(self) -> int | None:
        """How many downloads from the Site may run at once, when its account limits that."""
        return None

    def sign_in_problems(self) -> list[SourceProblem]:
        """What is wrong with the sign-in on the Site, such as a cookies file that no longer signs in."""
        return []

    def cookies_status(self) -> CookiesStatus | None:
        """What the Site's cookies file signs in as, where the Site can tell."""
        return None

    def cookies_changed(self) -> None:
        """The Site's cookies file was replaced or removed."""

    # Streams, on a Site whose contract ``streams``: picked from yt-dlp's full lookup of the video

    def stream_of(self, info: dict, *, audio: bool) -> MediaStream | None:
        """The one file a feed plays, as sound alone or as video with sound."""
        return None

    def tracks_of(self, info: dict) -> MediaTracks | None:
        """The video at each of the Site's ``stream_video_heights``, and the sound apart, for a feed to play as HLS."""
        return None

    def live_of(self, info: dict) -> LiveStream | None:
        """The HLS playlists of a video while it is live."""
        return None

    # The API key of a Site whose contract ``takes_api_key``

    def quick_check_minutes(self, collections: Sequence[QuickCheckCollection]) -> int | None:
        """How often the Site's collections among these can get a quick check, at most; None when as often as yt-dlp
        allows."""
        return None

    def api_problems(self) -> list[SourceProblem]:
        return []

    def api_status(self, collections: Sequence[QuickCheckCollection]) -> ApiStatus:
        raise ApiKeyRejected(f"VODLoft takes no API key for {self.site.name}")

    def save_api_key(self, key: str) -> None:
        raise ApiKeyRejected(f"VODLoft takes no API key for {self.site.name}")

    def test_api_key(self) -> None:
        raise ApiKeyRejected(f"VODLoft takes no API key for {self.site.name}")

    def remove_api_key(self) -> None:
        raise ApiKeyRejected(f"VODLoft takes no API key for {self.site.name}")

    def section(self, ref: str, url: str, key: str, **values) -> SectionRef:
        """A section of the Site's type ``key``."""
        return SectionRef(ref=ref, url=url, type=self.site.section_type(key), **values)

