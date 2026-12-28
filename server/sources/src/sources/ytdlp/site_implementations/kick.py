"""How VODLoft reads Kick: a channel as the list of its past streams, named and pictured as on Kick, and searched
through the search of Kick's own website, which finds channels."""
from __future__ import annotations

import logging
from dataclasses import replace

from yt_dlp.extractor.kick import KickIE, KickVideosIE
from yt_dlp.utils import unsmuggle_url

from ...contract import CollectionDetails, LinkKind, ResolvedLink, SearchResults
from ... import ytdlp_runner as runner
from .. import site_search, sites
from ..search_facts import facts, plural
from .other_sites import OtherSitesImplementation

logger = logging.getLogger(__name__)

_SEARCH = "https://kick.com/api/search"
_CHANNEL = "https://kick.com/api/v2/channels/{slug}"
_CHANNELS = 20


class KickImplementation(OtherSitesImplementation):
    key = "kick"

    def collection_link(self, url: str) -> str:
        """A channel's own page is only its live stream, which can't be downloaded while it runs and is nothing
        while the channel is offline; the collection of the channel lists its past streams."""
        if KickIE.suitable(url):
            return f"https://kick.com/{KickIE._match_id(url).lower()}/videos"
        return url

    def is_creator_page(self, url: str) -> bool:
        """A channel's Videos page, of all its past streams, which a collection of the channel lists. Kick has no
        playlists, so it is the channel's collection rather than a list."""
        return KickVideosIE.suitable(url)

    def listing(self, url: str, limit: int | None = None) -> dict | None:
        """A channel's videos as yt-dlp lists them, each by its own link. yt-dlp hides in each link whether the video
        is for subscribers only, and a video looked up by such a link has no title, date or picture, which yt-dlp
        only adds to a video it finds in the listing itself."""
        if not KickVideosIE.suitable(url):
            return None
        listing = runner.run_json("--flat-playlist", url, cookies=sites.cookies_for(url))
        entries = [
            {**entry, "url": unsmuggle_url(entry["url"])[0]}
            for entry in listing.get("entries") or [] if isinstance(entry, dict) and isinstance(entry.get("url"), str)
        ]
        return {**listing, "entries": entries if limit is None else entries[:limit]}

    def complete_collection(self, details: CollectionDetails, url: str) -> CollectionDetails:
        """yt-dlp names a channel's videos "xQc - Videos sorted by Date", without a picture; the collection is the
        channel's, so it takes the channel's own name, picture and bio from Kick."""
        if not KickVideosIE.suitable(url):
            return details
        try:
            channel = site_search.ask(self.site.name, _CHANNEL.format(slug=KickVideosIE._match_id(url).lower()))
        except runner.YtDlpError as exc:
            logger.info("Kick did not describe the channel of %s: %s", url, exc)
            return details
        user = channel.get("user") or {}
        name = user.get("username") or None
        return replace(
            details, title=name or details.title, author_name=name or details.author_name,
            image_url=details.image_url or user.get("profile_pic") or None,
            description=details.description or site_search.text(user.get("bio")),
        )

    def search(self, query: str) -> SearchResults:
        """The channels whose name matches, as Kick orders them."""
        found = site_search.ask(self.site.name, _SEARCH, params={"searched_word": query})
        channels = [channel for channel in found.get("channels") or [] if channel.get("slug") and not channel.get("is_banned")]
        return SearchResults([self._channel(channel) for channel in channels[:_CHANNELS]])

    def _channel(self, channel: dict) -> ResolvedLink:
        slug, user = channel["slug"], channel.get("user") or {}
        # A channel's own page is its live stream, which yt-dlp only reads while it is live; its videos are a list.
        return ResolvedLink(
            kind=LinkKind.COLLECTION, slug=slug, url=f"https://kick.com/{slug}/videos", title=user.get("username") or slug,
            description=site_search.text(user.get("bio")), image_url=user.get("profilePic") or None,
            site=self.site.name, kind_label="Channel",
            facts=facts("Live now" if channel.get("isLive") else None, plural(channel.get("followers_count"), "follower")),
        )
