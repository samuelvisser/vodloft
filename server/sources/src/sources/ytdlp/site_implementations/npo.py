"""How VODLoft fetches NPO Start, the Dutch public broadcasters' catalogue. yt-dlp can't read npo.nl's pages, so
the implementation finds series, seasons and programmes through npo.nl's own API, and asks NPO's player for the stream
of a programme, which yt-dlp then downloads. It signs in with the Site's cookies file only to ask for a stream, so that
NPO Plus programmes play too."""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from progress_plan import PlanTracker

from ...contract import (
    MIN_NEWEST_EPISODES, CollectionDetails, CookiesStatus, ItemRef, ItemRefresh, LinkKind, Playback, PlaybackKind,
    ResolvedLink, SearchResults, SeasonRef, SourceProblem, UpgradeOffer, VideoDetails, VideoFormats,
)
from ... import ytdlp_runner as runner
from .. import npo_account as account
from ..npo_api import ORIGIN, NpoClient, NpoError, NpoNotFoundError
from ..site_contracts.npo import NPO_PLUS
from .other_sites import OtherSitesImplementation

logger = logging.getLogger(__name__)

_SEARCH_LIMIT = 20
_EXPIRY_WARNING = timedelta(days=3)
# What the programmes the implementation lists are known by, as if a yt-dlp extractor had found them: their slugs are
# NPO Start's own (``own_slugs``). yt-dlp's own NPO extractors have other names.
_EXTRACTOR = "NpoStart"


def series_url(slug: str) -> str:
    return f"{ORIGIN}/start/serie/{slug}/afleveringen"


def program_url(slug: str) -> str:
    return f"{ORIGIN}/start/afspelen/{slug}"


def parse_link(url: str) -> tuple[LinkKind, str] | None:
    """What an npo.nl link points to: a series, or a programme to play.

    Series pages are /start/serie/<series>, with /afleveringen and a season
    after it. A programme plays at /start/afspelen/<programme>, or at
    /start/serie/<series>/<season>/<programme>/afspelen.
    """
    parts = [part for part in urlsplit(url).path.split("/") if part]
    if len(parts) < 3 or parts[0] != "start":
        return None
    if parts[1] == "afspelen":
        return LinkKind.VIDEO, parts[2]
    if parts[1] != "serie":
        return None
    if parts[-1] == "afspelen" and len(parts) >= 5:
        return LinkKind.VIDEO, parts[-2]
    return LinkKind.COLLECTION, parts[2]


def _image(item: dict) -> str | None:
    images = [image for image in item.get("images") or [] if isinstance(image, dict) and image.get("url")]
    for image in images:
        if image.get("role") == "default":
            return image["url"]
    return images[0]["url"] if images else None


def _synopsis(item: dict) -> str | None:
    synopsis = item.get("synopsis")
    if isinstance(synopsis, dict):
        synopsis = synopsis.get("long") or synopsis.get("short") or synopsis.get("brief")
    return synopsis.strip() if isinstance(synopsis, str) and synopsis.strip() else None


def _broadcasters(item: dict) -> str | None:
    names = []
    for broadcaster in item.get("broadcasters") or []:
        name = broadcaster.get("name") if isinstance(broadcaster, dict) else broadcaster
        if isinstance(name, str) and name:
            names.append(name)
    return ", ".join(names) or None


def _timestamp(item: dict) -> datetime | None:
    for key in ("firstBroadcastDate", "publishedDateTime"):
        value = item.get(key)
        if isinstance(value, (int, float)) and value > 0:
            return datetime.fromtimestamp(value, tz=timezone.utc)
    return None


def _number(value) -> int | None:
    text = str(value).strip() if value is not None else ""
    return int(text) if text.isdigit() else None


def stream_protected(stream_link: dict) -> bool:
    """NPO serves a clear stream from /package/clear/ and says nothing about DRM.
    A protected one names its DRM and comes from /package/drmcbcs/ or /package/drmcenc/."""
    stream = stream_link.get("stream")
    if not isinstance(stream, dict):
        return False
    url = str(stream.get("streamURL") or "")
    return bool(stream.get("drm")) or "/package/drm" in urlsplit(url).path


def _instant(value) -> float | None:
    """NPO gives availability windows in seconds, and sometimes in milliseconds."""
    if not isinstance(value, (int, float)):
        return None
    return value / 1000 if value > 100_000_000_000 else float(value)


def needs_subscription(program: dict, now: datetime | None = None) -> bool:
    """Whether NPO only gives the programme to NPO Plus subscribers right now.

    Each restriction says for which window the programme is available to whom,
    ``free`` or ``premium``. A programme with a free window open right now is free.
    """
    moment = (now or datetime.now(timezone.utc)).timestamp()
    current = []
    for restriction in program.get("restrictions") or []:
        if not isinstance(restriction, dict):
            continue
        available = restriction.get("available") if isinstance(restriction.get("available"), dict) else {}
        start, end = _instant(available.get("from")), _instant(available.get("till"))
        if (start is None or start <= moment) and (end is None or moment < end):
            current.append(restriction.get("subscriptionType"))
    return "premium" in current and "free" not in current


class NpoImplementation(OtherSitesImplementation):
    key = "npo"
    own_slugs = _EXTRACTOR.lower()

    def __init__(self, site, ytdlp, client: NpoClient | None = None) -> None:
        super().__init__(site, ytdlp)
        self._client = client or NpoClient()
        # What the last quick check found of the newest programmes, with their seasons, for ``item_details``.
        self._latest: dict[str, VideoDetails] = {}

    # The account

    @property
    def _subscribed(self) -> bool:
        status = account.status(self._client)
        return status is not None and status.subscription

    def has_access(self, key: str) -> bool | None:
        return self._subscribed if key == NPO_PLUS.key else None

    @property
    def download_streams(self) -> int | None:
        # NPO Plus plays two streams at once; one is left for watching.
        return 1 if self._subscribed else None

    def sign_in_problems(self) -> list[SourceProblem]:
        status = account.status(self._client)
        if status is None:
            return []
        if not status.signed_in:
            return [SourceProblem(
                "NPO sign-in expired",
                "The NPO cookies file no longer signs in, so programmes that need NPO Plus wait. Sign in on npo.nl "
                "and choose a new cookies file under Settings › Sites › Authentication. Free programmes keep downloading.",
                fix_url=f"{ORIGIN}/start",
            )]
        if not status.subscription:
            return [SourceProblem(
                "No NPO Plus on this NPO account",
                "You are signed in to NPO, but the account has no NPO Plus, so programmes that need it wait. "
                "Free programmes keep downloading.",
                fix_url=f"{ORIGIN}/start",
            )]
        if status.expires_at is not None and status.expires_at - datetime.now(timezone.utc) < _EXPIRY_WARNING:
            return [SourceProblem(
                "NPO sign-in expires soon",
                f"The NPO cookies file stops working on {status.expires_at:%d %B}. Sign in on npo.nl and choose a "
                "new cookies file under Settings › Sites › Authentication.",
                fix_url=f"{ORIGIN}/start",
            )]
        return []

    def cookies_status(self) -> CookiesStatus | None:
        status = account.status(self._client)
        if status is None:
            return None
        if not status.verified:
            return CookiesStatus("Not checked yet", ok=False, detail="npo.nl could not be reached to check the sign-in.")
        if not status.signed_in:
            return CookiesStatus("Signed out", ok=False, detail="This cookies file no longer signs in to NPO.")
        until = f" The sign-in lasts until {status.expires_at:%d %B %Y}." if status.expires_at else ""
        if not status.subscription:
            return CookiesStatus("No NPO Plus", ok=False, detail=f"Signed in, but this NPO account has no NPO Plus.{until}")
        return CookiesStatus("NPO Plus", ok=True, detail=f"Signed in with NPO Plus.{until}")

    def cookies_changed(self) -> None:
        account.forget_status()

    # Programmes

    def _protected(self, program: dict) -> bool | None:
        """Whether the programme is protected by DRM, or None when NPO will not say right now,
        such as for a programme that is not out yet or needs a subscription."""
        if needs_subscription(program) and not self._subscribed:
            # NPO gives no stream to an anonymous player for it, so asking would only fail.
            return None
        product_id = program.get("productId")
        if not product_id or not program.get("slug"):
            return None
        try:
            return stream_protected(self._client.stream_link(product_id, program_url(program["slug"])))
        except NpoError as exc:
            logger.info("NPO Start gave no stream for %s: %s", program.get("slug"), exc)
            return None

    def _video(self, program: dict, *, season: SeasonRef | None = None, drm_protected: bool = False) -> VideoDetails:
        series = program.get("series") if isinstance(program.get("series"), dict) else {}
        duration = program.get("durationInSeconds")
        return VideoDetails(
            slug=program["slug"],
            url=program_url(program["slug"]),
            title=program.get("title") or series.get("title") or program["slug"],
            description=_synopsis(program),
            duration=float(duration) if isinstance(duration, (int, float)) else None,
            image_url=_image(program),
            author_name=series.get("title") or self.site.name,
            author_url=series_url(series["slug"]) if series.get("slug") else None,
            published_at=_timestamp(program),
            drm_protected=drm_protected,
            access=NPO_PLUS.key if needs_subscription(program) else None,
            season=season,
            episode_number=_number(program.get("programKey")),
        )

    def _program(self, url: str) -> dict | None:
        """The programme the link plays, or None for a link that is no programme of NPO Start, such as a live
        channel, which yt-dlp reads."""
        parsed = parse_link(url)
        if parsed is None or parsed[0] is not LinkKind.VIDEO:
            return None
        program = self._client.program_detail(parsed[1])
        if not program.get("slug"):
            raise NpoNotFoundError("NPO Start does not know this programme")
        return program

    def api_video(self, url: str) -> VideoDetails | None:
        if (program := self._program(url)) is None:
            return None
        return self._video(program, drm_protected=bool(self._protected(program)))

    def _program_link(self, program: dict, *, drm_protected: bool = False) -> ResolvedLink:
        video = self._video(program, drm_protected=drm_protected)
        series = program.get("series") if isinstance(program.get("series"), dict) else {}
        in_series = bool(series.get("slug"))
        return ResolvedLink(
            kind=LinkKind.EPISODE if in_series else LinkKind.VIDEO,
            slug=video.slug, url=video.url, title=video.title, description=video.description,
            image_url=video.image_url, author_name=video.author_name,
            collection_slug=series.get("slug") if in_series else None,
            collection_url=series_url(series["slug"]) if in_series else None,
            site=self.site.name, drm_protected=drm_protected, access=video.access,
        )

    def api_link(self, url: str, plan: PlanTracker | None = None) -> ResolvedLink | None:
        parsed = parse_link(url)
        if parsed is None:
            return None
        plan = plan or PlanTracker()
        kind, slug = parsed
        # A series or programme npo.nl does not know is no link of anything yt-dlp could read either: it raises.
        if kind is LinkKind.COLLECTION:
            with plan.step("npo_series", f"Reading the series at {self.site.name}"):
                collection = self._collection(self._series(slug))
            return ResolvedLink(
                kind=LinkKind.COLLECTION, slug=collection.slug, url=collection.url, title=collection.title,
                description=collection.description, image_url=collection.image_url,
                author_name=collection.author_name, site=self.site.name, kind_label=self._series_label,
            )
        with plan.step("npo_program", f"Reading the program at {self.site.name}"):
            program = self._program(url)
        with plan.step("npo_protection", "Checking whether the program is copy protected"):
            protected = bool(self._protected(program))
        return self._program_link(program, drm_protected=protected)

    def search(self, query: str) -> SearchResults:
        query = query.strip()
        if not query:
            return SearchResults([])
        results = [
            ResolvedLink(
                kind=LinkKind.COLLECTION, slug=item["slug"], url=series_url(item["slug"]),
                title=item.get("title") or item["slug"], image_url=_image(item), site=self.site.name,
                kind_label=self._series_label,
            )
            for item in self._client.search(query, "series")[:_SEARCH_LIMIT] if item.get("slug")
        ]
        results += [
            self._program_link(item)
            for item in self._client.search(query, "broadcasts")[:_SEARCH_LIMIT] if item.get("slug")
        ]
        return SearchResults(results)

    def upgrade_offer(self, url: str) -> UpgradeOffer | None:
        if (program := self._program(url)) is None:
            return None
        duration = program.get("durationInSeconds")
        return UpgradeOffer(duration=float(duration) if isinstance(duration, (int, float)) and duration > 0 else None)

    def playback(self, url: str, use_cookies: bool = True) -> Playback | None:
        if (program := self._program(url)) is None:
            return None
        premium = needs_subscription(program)
        if premium and not self._subscribed:
            return Playback(url=program_url(program["slug"]), access=NPO_PLUS.key)
        if not program.get("productId"):
            raise NpoError("NPO Start has no stream for this programme")
        try:
            stream_link = self._client.stream_link(program["productId"], program_url(program["slug"]))
        except NpoError:
            if premium:
                # The sign-in no longer gives this account NPO Plus.
                return Playback(url=program_url(program["slug"]), access=NPO_PLUS.key)
            raise
        stream = stream_link.get("stream") if isinstance(stream_link.get("stream"), dict) else {}
        stream_url = stream.get("streamURL")
        if not isinstance(stream_url, str) or not stream_url.startswith("https://"):
            raise NpoError("NPO Start has no stream for this programme right now")
        if stream_protected(stream_link):
            return Playback(url=stream_url, drm_protected=True)
        # The stream keeps its audio in a rendition of its own, which yt-dlp joins to the video. The
        # stream's link is signed already, so yt-dlp needs no cookies for it.
        return Playback(url=stream_url, kind=PlaybackKind.YTDLP, command=runner.command(warnings=True))

    def formats(self, url: str) -> VideoFormats | None:
        """The versions of the programme's stream, as yt-dlp finds them in it."""
        from ..source import video_formats

        if (playback := self.playback(url)) is None:
            return None
        if playback.kind is not PlaybackKind.YTDLP:
            return VideoFormats()
        return video_formats(runner.run_json("--no-playlist", playback.url))

    # Series

    @property
    def _series_label(self) -> str:
        """What a series is called as a result, such as on Add media: the Site's own word for its collections."""
        return self.site.channel_collection_names.singular.capitalize()

    def _collection(self, series: dict) -> CollectionDetails:
        return CollectionDetails(
            slug=series["slug"],
            url=series_url(series["slug"]),
            title=series.get("title") or series["slug"],
            description=_synopsis(series),
            image_url=_image(series),
            author_name=_broadcasters(series) or self.site.name,
        )

    def _series(self, slug: str) -> dict:
        series = self._client.series_detail(slug)
        if not series.get("slug"):
            raise NpoNotFoundError("NPO Start does not know this series")
        return series

    def _series_of(self, url: str) -> dict | None:
        """The series at the link, or None for a link that is no series of NPO Start, which yt-dlp reads."""
        parsed = parse_link(url)
        if parsed is None or parsed[0] is not LinkKind.COLLECTION:
            return None
        return self._series(parsed[1])

    def api_collection(self, url: str, plan: PlanTracker | None = None) -> CollectionDetails | None:
        parsed = parse_link(url)
        if parsed is None or parsed[0] is not LinkKind.COLLECTION:
            return None
        series = self._series(parsed[1])
        seasons = tuple(ref for _guid, ref in self._seasons(series))
        return replace(self._collection(series), seasons=seasons)

    def _seasons(self, series: dict) -> list[tuple[str, SeasonRef]]:
        """Each season's guid and how VODLoft names it, oldest first."""
        seasons = []
        for position, season in enumerate(self._client.series_seasons(series["slug"], series.get("type")), start=1):
            if not season.get("guid"):
                continue
            seasons.append((season["guid"], SeasonRef(
                slug=season.get("slug") or f"seizoen-{position}",
                number=_number(season.get("seasonKey")) or position,
                title=season.get("label") or None,
            )))
        return seasons

    def _season_drm(self, programs: list[dict]) -> dict[str, bool]:
        """DRM per programme of a season, from as few stream lookups as it takes.

        NPO protects whole seasons, so when the first and last programme agree the
        rest is taken to match. Otherwise each programme is looked up. A clear
        programme that turns out to be protected is marked when it is downloaded.
        """
        if not self._subscribed:
            programs = [program for program in programs if not needs_subscription(program)]
        if not programs:
            return {}
        ends = [programs[0], programs[-1]] if len(programs) > 1 else [programs[0]]
        states = [self._protected(program) for program in ends]
        if all(state is not None for state in states) and len(set(states)) == 1:
            return {program["slug"]: bool(states[0]) for program in programs}
        return {program["slug"]: bool(self._protected(program)) for program in programs}

    def _all_programs(self, series: dict) -> Iterator[tuple[SeasonRef, list[dict]]]:
        """Each season's programmes, oldest season first. A season npo.nl can't list right now is skipped."""
        for guid, ref in self._seasons(series):
            try:
                programs = self._client.programs_by_season(guid)
            except NpoError as exc:
                logger.info("Skipping season %s of %s for now: %s", ref.number, series["slug"], exc)
                continue
            yield ref, [program for program in programs if program.get("slug")]

    def listing(self, url: str, limit: int | None = None) -> dict | None:
        """A series' programmes, season by season, as yt-dlp would list them, such as for a series that is a list of
        a custom collection; None for any other link."""
        parsed = parse_link(url)
        if parsed is None or parsed[0] is not LinkKind.COLLECTION:
            return None
        series = self._series(parsed[1])
        entries = [] if limit == 0 else [
            {"_type": "url", "ie_key": _EXTRACTOR, "id": program["slug"], "url": program_url(program["slug"]),
             "title": program.get("title")}
            for _ref, programs in self._all_programs(series) for program in programs
        ]
        collection = self._collection(series)
        return {
            "_type": "playlist", "id": collection.slug, "title": collection.title, "description": collection.description,
            "webpage_url": collection.url, "uploader": collection.author_name,
            "thumbnails": [{"url": collection.image_url}] if collection.image_url else [],
            "entries": entries[:limit] if limit else entries,
        }

    def list_episodes(
        self, url: str, known: frozenset[str], feeds: frozenset[str] | None,
        listed: Callable[[int, int | None], None] | None,
        looking_up: Callable[[int, int], None] | None = None,
    ) -> Iterator[VideoDetails] | None:
        if (series := self._series_of(url)) is None:
            return None
        return self._new_episodes(series, known)

    def _new_episodes(self, series: dict, known: frozenset[str]) -> Iterator[VideoDetails]:
        for ref, programs in self._all_programs(series):
            new = [program for program in programs if program["slug"] not in known]
            drm = self._season_drm(new)
            for program in new:
                yield self._video(program, season=ref, drm_protected=drm.get(program["slug"], False))

    def newest_episodes(self, url: str) -> list[VideoDetails] | None:
        """The newest season's programmes, which npo.nl lists newest first, and the season before while
        there are fewer than a handful.
        DRM is not looked up for these, so none of them is marked protected."""
        if (series := self._series_of(url)) is None:
            return None
        found: list[VideoDetails] = []
        for guid, ref in reversed(self._seasons(series)):
            if len(found) >= MIN_NEWEST_EPISODES:
                break
            found += [
                self._video(program, season=ref)
                for program in self._client.programs_by_season(guid) if program.get("slug")
            ]
        return found

    def latest_items(self, url: str, feeds: frozenset[str] | None) -> list[ItemRef] | None:
        """The newest programmes, kept with their seasons for ``item_details``, which looks up only their DRM."""
        if (found := self.newest_episodes(url)) is None:
            return None
        self._latest = {video.slug: video for video in found}
        return [ItemRef(video.slug, video.url) for video in found]

    def item_details(self, items: Sequence[ItemRef]) -> dict[str, VideoDetails | None] | None:
        details: dict[str, VideoDetails | None] = {}
        for item in items:
            video = self._latest.get(item.slug)
            try:
                program = self._client.program_detail(item.slug)
            except NpoError as exc:
                logger.info("Skipping %s for now: %s", item.url, exc)
                details[item.slug] = None
                continue
            if not program.get("slug"):
                details[item.slug] = None
                continue
            protected = bool(self._protected(program))
            details[item.slug] = (
                replace(video, drm_protected=protected) if video is not None
                else self._video(program, drm_protected=protected)
            )
        return details

    def refresh_items(self, url: str, items: Sequence[ItemRef]) -> ItemRefresh | None:
        """What the series lists now of the programmes. One it no longer lists is left as it is: npo.nl stops listing
        programmes whose broadcast rights ran out, which may come back."""
        if (series := self._series_of(url)) is None:
            return None
        wanted = {item.slug for item in items}
        details = {
            program["slug"]: self._video(program, season=ref)
            for ref, programs in self._all_programs(series)
            for program in programs if program["slug"] in wanted
        }
        return ItemRefresh(details=details)

    def refresh_metadata(self, items: Sequence[ItemRef]) -> ItemRefresh | None:
        details: dict[str, VideoDetails] = {}
        removed: set[str] = set()
        for item in items:
            try:
                program = self._program(item.url)
            except NpoNotFoundError:
                removed.add(item.slug)
                continue
            except NpoError as exc:
                logger.info("Could not refresh %s: %s", item.url, exc)
                continue
            if program is None:
                return None
            details[item.slug] = self._video(program)
        return ItemRefresh(details=details, removed=frozenset(removed))
