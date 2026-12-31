"""The one video a page plays from another site, for a page yt-dlp finds no video on itself.

yt-dlp's generic extractor finds the players a page embeds the usual way, such as a Vimeo or YouTube ``<iframe>``.
Many pages only start their player when it is clicked, from a link kept in a script or a data attribute, such as a
film site that opens a Vimeo player in a lightbox. Such a page is the video's own page all the same: its one player
link is the video to add.
"""
from __future__ import annotations

import html
import logging
import re
from urllib.parse import urlsplit, urlunsplit

import requests

from config.demo import demo_mode
from ..contract import link_host
from . import sites

__all__ = ["embedded_link"]

logger = logging.getLogger(__name__)

_BROWSER = "Mozilla/5.0"
_PAGE_TIMEOUT_SECONDS = 10
_MAX_PAGE_BYTES = 5 * 1024 * 1024
"""How much of a page is read: a page's player link is in its HTML, never in megabytes of it."""

_LINKS_TO_ELSEWHERE = re.compile(r"<(?:a|link)\b[^>]*>", re.IGNORECASE)
"""Links and ``<link>`` tags lead to other pages, such as the site's channel on YouTube; they are not its player."""
_STRUCTURED_DATA = re.compile(r"<script\b[^>]*application/ld\+json[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL)
"""A page's structured data names the site's profiles elsewhere (``sameAs``); yt-dlp reads its videos itself."""
_URL = re.compile(r"https?://[^\s\"'<>\\]+")
_NOT_PLAYERS = re.compile(r"\.(?:css|js|mjs|json|png|jpe?g|gif|svg|webp|avif|ico|woff2?|ttf|otf)$", re.IGNORECASE)


def embedded_link(url: str) -> str | None:
    """The link of the one video, or other page with media, that the page at ``url`` plays from another site; None
    when it plays none, or more than one, so VODLoft never picks one of several for the user.

    The public demo reads no page of a site it does not know, just as it leaves yt-dlp's generic extractor out."""
    if demo_mode():
        return None
    page = _page(url)
    if page is None:
        return None
    found: dict[tuple[str, str], str] = {}
    for candidate in _candidates(page, link_host(url)):
        extractor = sites.extractor_for(candidate)
        if extractor is None:
            continue
        key = (extractor.ie_key(), str(extractor.get_temp_id(candidate)))
        found.setdefault(key, candidate)
    if len(found) != 1:
        if found:
            logger.info("%s plays more than one video: %s", url, ", ".join(found.values()))
        return None
    (extractor_key, video_id), link = next(iter(found.items()))
    return _plain(link, extractor_key, video_id)


def _page(url: str) -> str | None:
    try:
        with requests.get(url, headers={"User-Agent": _BROWSER}, timeout=_PAGE_TIMEOUT_SECONDS, stream=True) as response:
            response.raise_for_status()
            if "html" not in response.headers.get("Content-Type", "html"):
                return None
            body = response.raw.read(_MAX_PAGE_BYTES, decode_content=True)
            return body.decode(response.encoding or "utf-8", errors="replace")
    except requests.RequestException as exc:
        logger.info("Could not read %s for a player on it: %s", url, exc)
        return None


def _candidates(page: str, own_host: str) -> list[str]:
    """Every link in the page outside its links to other pages, as a script or attribute would hand it to a player."""
    text = _STRUCTURED_DATA.sub("", _LINKS_TO_ELSEWHERE.sub("", page))
    text = html.unescape(text).replace("\\/", "/")
    links = []
    for link in dict.fromkeys(_URL.findall(text)):
        if link_host(link) == own_host or _NOT_PLAYERS.search(urlsplit(link).path):
            continue
        links.append(link)
    return links


def _plain(link: str, extractor_key: str, video_id: str) -> str:
    """The link without the player's own options, such as ``?autoplay=1``, where it still names the same video."""
    parts = urlsplit(link)
    for shorter in (parts._replace(query="", fragment=""), parts._replace(fragment="")):
        candidate = urlunsplit(shorter)
        extractor = sites.extractor_for(candidate)
        if extractor is not None and extractor.ie_key() == extractor_key and str(extractor.get_temp_id(candidate)) == video_id:
            return candidate
    return link
