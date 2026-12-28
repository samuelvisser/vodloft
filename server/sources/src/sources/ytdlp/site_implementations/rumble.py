"""How VODLoft fetches Rumble: a channel's name, pictures and videos from its own pages, and each video through yt-dlp.

yt-dlp lists a Rumble channel by the video links in its pages' HTML, which Rumble no longer has there: since its
redesign of December 2026, a channel's page gives its videos to its own script as JSON, so yt-dlp finds none. It
never told a channel's name or pictures either. So the implementation reads a channel's pages itself, in the shape
of yt-dlp's flat listings, and yt-dlp looks up each video.

The pages are asked through yt-dlp's own Rumble extractor, with the user's Rumble cookies when there are any.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import urlsplit

from progress_plan import PlanTracker
from yt_dlp.utils import clean_html, extract_attributes, get_element_by_class

from sources.ytdlp_options import keep_call_options

from ... import ytdlp_runner as runner
from ...contract import MAIN_TAG, CreatorDetails
from .. import sites
from .other_sites import OtherSitesImplementation

logger = logging.getLogger(__name__)

_HOME = "https://rumble.com"
_HOSTS = frozenset({"rumble.com", "www.rumble.com"})
# A channel's page: /c/<name> for a channel, /user/<name> for an account, either with one of its tabs.
_CHANNEL = re.compile(r"^/(c|user)/([^/]+)(?:/([^/]+))?/?$")
# The tabs of a channel's page that stand for the channel itself, beside its front page; the feeds are tabs too.
_CHANNEL_TABS = frozenset({"about", "playlists", "exclusive"})
# The JSON a page gives its own grid of videos.
_GRID = re.compile(r'<rum-videos-grid[^>]*>\s*<script type="application/json">(.*?)</script>', re.DOTALL)
_HEADING = re.compile(r"<h1[^>]*>(.*?)</h1>", re.DOTALL)
_OG_TITLE = re.compile(r"""<meta[^>]+property=["']?og:title["']?[^>]+content=(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
# Rumble's Shorts are short videos in portrait.
_SHORT_SECONDS = 180
_LIVE_STATUSES = frozenset({"is_live", "was_live", "is_upcoming", "post_live"})


def _base36(number: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    found = ""
    while True:
        number, digit = divmod(number, 36)
        found = digits[digit] + found
        if not number:
            return found


def _timestamp(value: object) -> float | None:
    try:
        return datetime.fromisoformat(str(value)).timestamp() if value else None
    except ValueError:
        return None


def grid_items(page: str) -> list[dict]:
    """The videos in a page's grid, as Rumble gives them to its own script."""
    found = _GRID.search(page)
    if not found:
        return []
    try:
        items = json.loads(found.group(1)).get("items")
    except (ValueError, AttributeError):
        return []
    return [item for item in items or [] if isinstance(item, dict) and item.get("object_type") == "video"]


def _image(page: str, class_name: str) -> dict[str, str | None]:
    """The attributes of the page's picture of this class."""
    found = re.search(rf"""<img\b[^>]*\bclass=["']?{re.escape(class_name)}["'\s>][^>]*>""", page)
    return extract_attributes(found.group(0)) if found else {}


def channel_facts(page: str) -> tuple[str | None, str | None, str | None]:
    """The channel's name, picture and banner, as the header of any of its pages shows them."""
    picture, banner = _image(page, "channel-header--img"), _image(page, "channel-header--backsplash-img")
    heading = _HEADING.search(get_element_by_class("channel-header--title", page) or "")
    title = picture.get("alt") or (clean_html(heading.group(1)) if heading else None)
    if not title and (found := _OG_TITLE.search(page)):
        title = clean_html(next(value for value in found.groups() if value is not None))
    return title or None, picture.get("src") or None, banner.get("src") or None


class RumbleImplementation(OtherSitesImplementation):
    key = "rumble"

    # Pages

    @contextmanager
    def _pages(self, url: str) -> Iterator[Callable[[str], str | None]]:
        """Something that reads a page of Rumble's, or answers None when Rumble has no such page."""
        from yt_dlp import YoutubeDL

        with runner.signed_in_with(sites.cookies_for(url)) as cookies:
            options = {"quiet": True, "no_warnings": True, **({"cookiefile": str(cookies)} if cookies else {})}
            with YoutubeDL(runner.in_process(options)) as ydl:
                extractor = ydl.get_info_extractor("RumbleChannel")
                extractor.initialize()

                def read(page_url: str) -> str | None:
                    try:
                        page, handle = extractor._download_webpage_handle(
                            page_url, None, note=False, expected_status=404, impersonate=True,
                        )
                    except Exception as exc:
                        raise runner.YtDlpError(f"Rumble did not show {page_url}: {exc}") from exc
                    return None if handle.status == 404 else page

                yield read

    def _channel(self, url: str) -> tuple[str, str | None] | None:
        """The channel's own page a link of its is on, and which of its tabs the link is (None for its front page or
        a tab that stands for the channel); None for a link that is no channel's."""
        if (urlsplit(url).hostname or "").lower() not in _HOSTS:
            return None
        found = _CHANNEL.match(urlsplit(url).path)
        if not found:
            return None
        kind, name, tab = found.groups()
        root = f"{_HOME}/{kind}/{name}"
        if tab is None or tab in _CHANNEL_TABS:
            return root, None
        if tab in {type_.path for type_ in self.feed_types}:
            return root, tab
        return None

    # Listings

    def listing(self, url: str, limit: int | None = None) -> dict | None:
        """A channel's videos, newest first: one tab's, or for its own page those of all its feeds. ``limit`` 0
        reads the channel's name and pictures alone."""
        channel = self._channel(url)
        if channel is None:
            return None
        root, tab = channel
        tabs = [tab] if tab else [type_.path for type_ in self.feed_types]
        with self._pages(url) as read:
            first = read(f"{root}/{tab}" if tab else root)
            if first is None:
                raise runner.YtDlpError(f"Rumble has no channel at {root}")
            name, picture, banner = channel_facts(first)
            fields = {"channel": name, "uploader": name, "channel_url": root, "uploader_url": root, "channel_id": root.rsplit("/", 1)[-1]}
            entries = [] if limit == 0 else [
                entry for each in tabs for entry in self._tab_entries(read, root, each, first if tab else None, limit, fields)
            ]
        if len(tabs) > 1:
            entries.sort(key=lambda entry: entry.get("timestamp") or 0, reverse=True)
        return {
            **fields, "_type": "playlist", "id": fields["channel_id"], "title": name,
            "webpage_url": f"{root}/{tab}" if tab else root, "thumbnail": picture,
            "thumbnails": [{"url": picture, "id": "avatar"}] if picture else [],
            "_banner": banner, "entries": entries[:limit] if limit else entries,
        }

    def _tab_entries(
        self, read: Callable[[str], str | None], root: str, tab: str, first: str | None, limit: int | None, fields: dict,
    ) -> list[dict]:
        """A tab's videos, page by page, until Rumble has no more pages or ``limit`` of them are found. ``first`` is
        the tab's first page when it was read already."""
        entries: list[dict] = []
        number = 1
        while limit is None or len(entries) < limit:
            page = first if number == 1 and first is not None else read(f"{root}/{tab}?page={number}")
            items = grid_items(page) if page is not None else []
            if not items:
                return entries
            entries += [entry for item in items if (entry := self._entry(item, fields))]
            number += 1
        return entries

    @staticmethod
    def _entry(item: dict, fields: dict) -> dict | None:
        """A video of a grid, as yt-dlp lists one. Its id is the one Rumble's player knows it by, which yt-dlp's
        lookup gives it: the item's number in base 36. A Short has no page yt-dlp reads, so it is looked up in the
        player."""
        if not isinstance(item.get("id"), int) or not item.get("url"):
            return None
        player_id = f"v{_base36(item['id'])}"
        url = f"{_HOME}/embed/{player_id}/" if item.get("is_short") else str(item["url"])
        entry = {
            **fields, "_type": "url", "ie_key": "RumbleEmbed", "id": player_id, "url": url, "webpage_url": url,
            "title": item.get("title") or None, "thumbnail": item.get("thumb") or None,
            "duration": item.get("duration") if isinstance(item.get("duration"), (int, float)) else None,
            "timestamp": _timestamp(item.get("upload_date")),
        }
        if item.get("availability") == "premium":
            entry["availability"] = "premium_only"
        return entry

    def read(self, url: str) -> dict:
        """A feed of the channel's, with its newest video, so that a feed the channel has lists something."""
        return self.listing(url, 1) or super().read(url)

    def episode_tag(self, info: dict, url: str) -> str:
        """A livestream, as yt-dlp's lookup says, or a Short: a short video in portrait."""
        if info.get("live_status") in _LIVE_STATUSES:
            return "livestream"
        width, height, duration = info.get("width"), info.get("height"), info.get("duration")
        if isinstance(width, int) and isinstance(height, int) and height > width and isinstance(duration, (int, float)) and duration <= _SHORT_SECONDS:
            return "short"
        return MAIN_TAG

    # Creators

    def creator_root(self, url: str) -> str | None:
        channel = self._channel(url)
        return channel[0] if channel else None

    def is_creator_page(self, url: str) -> bool:
        """The channel's own page, which a collection of the channel lists all the feeds of."""
        channel = self._channel(url)
        return channel is not None and channel[1] is None

    def collection_link(self, url: str) -> str:
        """The channel's page or tab without what Rumble adds to its links to follow them, such as ?e9s=src_v1_sa, so
        that one channel is one collection however its link was copied."""
        channel = self._channel(url)
        if channel is None:
            return url
        root, tab = channel
        return f"{root}/{tab}" if tab else root

    def listing_urls(self, url: str, feeds: frozenset[str] | None = None) -> list[str]:
        """For the channel's own page, the page of each of its feeds, of only ``feeds`` when given."""
        if not self.is_creator_page(url):
            return [self.collection_link(url)]
        root = self.creator_root(url)
        return [f"{root}/{type_.path}" for type_ in self.feed_types if feeds is None or type_.path in feeds]

    def creator_details(self, ref: str, plan: PlanTracker) -> CreatorDetails:
        """A channel: its name and pictures, and the feeds it has, from its pages."""
        root = self.creator_root(ref)
        if root is None:
            raise runner.YtDlpError("This link is not a Rumble channel")
        with ThreadPoolExecutor(max_workers=len(self.feed_types), thread_name_prefix="channel-lookup", **keep_call_options()) as pool:
            listings = self.read_feeds(root, pool, plan)
            sections = self.feed_sections(root, listings)
        main = listings[self.feed_types[0].key].result()
        name = root.rsplit("/", 1)[-1]
        return CreatorDetails(
            ref=name, url=root, title=main.get("title") or name, handle=name, avatar_url=main.get("thumbnail"),
            banner_url=main.get("_banner"), sections=tuple(sections),
        )
