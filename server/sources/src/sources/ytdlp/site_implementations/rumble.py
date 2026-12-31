"""How yt-dlp does on Rumble what Rumble's contract says it has: everything the generic yt-dlp way, with a channel's
link kept without what Rumble adds to it to follow where it was clicked."""
from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from .other_sites import OtherSitesImplementation

_HOSTS = frozenset({"rumble.com", "www.rumble.com"})
# A channel's page: /c/<name> for a channel, /user/<name> for an account, either with one of its tabs.
_CHANNEL = re.compile(r"^/(?:c|user)/[^/]+(?:/[^/]+)?/?$")


class RumbleImplementation(OtherSitesImplementation):
    key = "rumble"

    def collection_link(self, url: str) -> str:
        """A channel's link without its query, such as Rumble's ?e9s=src_v1_sa, so that one channel is one collection
        however its link was copied. yt-dlp lists a channel by its path alone."""
        parts = urlsplit(url)
        if (parts.hostname or "").lower() not in _HOSTS or not _CHANNEL.match(parts.path) or not (parts.query or parts.fragment):
            return url
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
