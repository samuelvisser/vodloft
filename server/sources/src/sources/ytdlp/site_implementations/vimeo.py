"""How yt-dlp reads Vimeo's videos where VODLoft treats Vimeo its own way: a player that another page plays."""
from __future__ import annotations

from yt_dlp.utils import smuggle_url

from .other_sites import OtherSitesImplementation


class VimeoImplementation(OtherSitesImplementation):
    key = "vimeo"

    def played_on(self, link: str, page: str) -> str:
        """Vimeo can keep a video to the pages that embed it, and then refuses its player to anyone not coming from
        one of them. yt-dlp is told the page the player is on, the way its own extractor hands on a Vimeo player it
        finds in a page. The page stays in the link, so the video's later lookups and downloads come from it too."""
        return smuggle_url(link, {"referer": page})
