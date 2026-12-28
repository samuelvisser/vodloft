"""How yt-dlp reaches Reddit."""
from __future__ import annotations

from .other_sites import OtherSitesImplementation


class RedditImplementation(OtherSitesImplementation):
    key = "reddit"
    # Reddit answers a request that does not look like a browser's with a page about blocked access instead of the
    # post, signed in or not: yt-dlp then says the IP address can't reach Reddit's API, or that Reddit needs an
    # account. Its requests pass as Chrome's, which the curl_cffi VODLoft installs with yt-dlp makes.
    reach_options = ("--impersonate", "chrome")
