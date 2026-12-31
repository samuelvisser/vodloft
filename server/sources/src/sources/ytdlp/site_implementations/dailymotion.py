"""How VODLoft reads Dailymotion: a channel's page as the channel's, a playlist as a list, both named and pictured as
on Dailymotion, and searched through its public API, which needs no key."""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timezone

from yt_dlp.extractor.dailymotion import DailymotionPlaylistIE, DailymotionUserIE

from ...contract import CollectionDetails, LinkKind, ResolvedLink, SearchResults
from ... import ytdlp_runner as runner
from .. import site_search
from ..search_facts import date, facts, length, plural
from .other_sites import OtherSitesImplementation

logger = logging.getLogger(__name__)

_API = "https://api.dailymotion.com"
_CHANNELS = 5
_VIDEOS = 20
_CHANNEL_FIELDS = "id,screenname,username,url,description,avatar_360_url,videos_total,followers_total"
_VIDEO_FIELDS = "id,title,url,description,thumbnail_360_url,duration,created_time,views_total,owner.screenname"
_USER_FIELDS = "screenname,description,avatar_360_url"
_PLAYLIST_FIELDS = "name,description,thumbnail_360_url,owner.screenname"


class DailymotionImplementation(OtherSitesImplementation):
    key = "dailymotion"

    def is_creator_page(self, url: str) -> bool:
        """A channel's page, of all its videos: the collection is the channel's, not a list."""
        return DailymotionUserIE.suitable(url)

    def is_list(self, url: str) -> bool:
        """A playlist, which keeps an order of its own."""
        return DailymotionPlaylistIE.suitable(url)

    def complete_collection(self, details: CollectionDetails, url: str) -> CollectionDetails:
        """yt-dlp names a channel and a playlist by their id alone, without a picture; Dailymotion's public API gives
        their own name, description and picture, and who made the playlist."""
        if self.is_list(url):
            path, fields, name, picture = f"playlist/{DailymotionPlaylistIE._match_id(url)}", _PLAYLIST_FIELDS, "name", "thumbnail_360_url"
        elif self.is_creator_page(url):
            path, fields, name, picture = f"user/{DailymotionUserIE._match_id(url)}", _USER_FIELDS, "screenname", "avatar_360_url"
        else:
            return details
        try:
            found = site_search.ask(self.site.name, f"{_API}/{path}", params={"fields": fields})
        except runner.YtDlpError as exc:
            logger.info("Dailymotion did not describe %s: %s", url, exc)
            return details
        title = found.get(name) or None
        return replace(
            details, title=title or details.title, image_url=details.image_url or found.get(picture) or None,
            description=details.description or site_search.text(found.get("description")),
            author_name=found.get("owner.screenname") or title or details.author_name,
        )

    def search(self, query: str) -> SearchResults:
        """The best matching channels, then videos. No playlists: Dailymotion's API refuses to search them without a
        signed-in user."""
        channels, videos = site_search.at_once(
            lambda: site_search.ask(self.site.name, f"{_API}/users", params={
                "search": query, "sort": "relevance", "limit": _CHANNELS, "fields": _CHANNEL_FIELDS,
            }),
            lambda: site_search.ask(self.site.name, f"{_API}/videos", params={
                "search": query, "sort": "relevance", "limit": _VIDEOS, "fields": _VIDEO_FIELDS,
            }),
        )
        found = [self._channel(item) for item in channels.get("list") or [] if item.get("username") and item.get("videos_total")]
        found += [self._video(item) for item in videos.get("list") or [] if item.get("id")]
        return SearchResults(found)

    def _channel(self, item: dict) -> ResolvedLink:
        username = item["username"]
        return ResolvedLink(
            kind=LinkKind.COLLECTION, slug=username, url=item.get("url") or f"https://www.dailymotion.com/{username}",
            title=item.get("screenname") or username, description=site_search.text(item.get("description")),
            image_url=item.get("avatar_360_url"), site=self.site.name, kind_label="Channel",
            facts=facts(plural(item.get("followers_total"), "follower"), plural(item.get("videos_total"), "video")),
        )

    def _video(self, item: dict) -> ResolvedLink:
        created = item.get("created_time")
        return ResolvedLink(
            kind=LinkKind.VIDEO, slug=f"dailymotion-{item['id']}",
            url=item.get("url") or f"https://www.dailymotion.com/video/{item['id']}", title=item.get("title") or item["id"],
            description=site_search.text(item.get("description")), image_url=item.get("thumbnail_360_url"),
            author_name=item.get("owner.screenname"), site=self.site.name, kind_label="Video",
            facts=facts(
                length(item.get("duration")),
                date(datetime.fromtimestamp(created, timezone.utc) if isinstance(created, (int, float)) else None),
                plural(item.get("views_total"), "view"),
            ),
        )
