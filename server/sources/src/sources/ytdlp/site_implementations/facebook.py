"""How yt-dlp does on Facebook what Facebook's contract says it has: its videos, reels and posts."""
from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .other_sites import OtherSitesImplementation

_SHARE_PARAMETERS = frozenset({"rdid", "share_url"})
"""What Facebook adds to the page a share link leads to: a new random id each time, and the share link itself."""


class FacebookImplementation(OtherSitesImplementation):
    key = "facebook"

    def shared_page(self, url: str) -> str:
        """Facebook's share links lead to the page with the share's own parameters, which are left out. Others stay,
        such as the video id of a watch/?v= link."""
        parts = urlsplit(url)
        query = [(name, value) for name, value in parse_qsl(parts.query, keep_blank_values=True) if name not in _SHARE_PARAMETERS]
        return urlunsplit(parts._replace(query=urlencode(query), fragment=""))
