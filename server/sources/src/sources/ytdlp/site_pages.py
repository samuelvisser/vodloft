"""A Site's own page, for what it shares about itself in the standard tags every page has for link previews (Open
Graph), such as an artist's or a channel's name and picture, where yt-dlp gives neither.

Only those tags are read: reading the rest of a site's page is yt-dlp's job, which follows the site's changes.
A Site that turns VODLoft away unless it comes as a browser, as Bandcamp does on some servers, is asked again as one,
the way yt-dlp's runs are (``impersonation``). What a page needs is learnt apart from what yt-dlp needs, as yt-dlp's
own extractor may already pose as a browser where a plain request is turned away.
"""
from __future__ import annotations

import html
import re

import requests
from curl_cffi import requests as browser_requests

from .. import ytdlp_runner as runner
from . import impersonation, sites

_TIMEOUT_SECONDS = 15
_BROWSER = "Mozilla/5.0"
_SHARED = re.compile(r'<meta[^>]+property="og:([a-z_:]+)"[^>]+content="([^"]*)"')
_TITLE = re.compile(r"<title>\s*([^<]*?)\s*</title>", re.I)
# The title of the page a site shows a request it takes for a bot's, which a browser passes by itself.
_CHALLENGE_TITLES = frozenset({"client challenge", "just a moment..."})
# What a page needs is learnt under this name beside each Site's own, which is what yt-dlp needs.
_PAGES = "page"


def fetch(url: str) -> str:
    """The page at the link. Raises ``runner.YtDlpError`` when it can't be had, ``impersonation.SiteBlocked`` when
    the Site turned every way away."""
    return impersonation.reached(sites.site_for(url), lambda options: _get(url, options), learnt_as=_PAGES)


def shared(page: str) -> dict[str, str]:
    """What the page shares for link previews, by name: ``title``, ``image``, ``description`` and so on."""
    found: dict[str, str] = {}
    for name, value in _SHARED.findall(page):
        found.setdefault(name, html.unescape(value).strip())
    return {name: value for name, value in found.items() if value}



def _get(url: str, options: tuple[str, ...]) -> str:
    """The page, asked for as ``options`` tell yt-dlp to (``impersonation``): as it is, or posing as a browser."""
    browser = options[1] if options else None
    try:
        if browser:
            response = browser_requests.get(url, impersonate=browser, timeout=_TIMEOUT_SECONDS)
        else:
            response = requests.get(url, headers={"User-Agent": _BROWSER}, timeout=_TIMEOUT_SECONDS)
    except (requests.RequestException, browser_requests.RequestsError) as exc:
        raise runner.YtDlpError(f"Could not read {url}: {exc}") from None
    if response.status_code >= 400:
        raise runner.YtDlpError(f"HTTP Error {response.status_code} for {url}")
    title = _TITLE.search(response.text)
    if title and title.group(1).lower() in _CHALLENGE_TITLES:
        raise runner.YtDlpError(f"Got a client challenge page for {url}")
    return response.text
