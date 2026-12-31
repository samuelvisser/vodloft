"""The Site of a link, from the yt-dlp extractor that would handle it.

yt-dlp has no Site of its own, but it keeps the extractors of one site together
in one module: ``youtube`` holds the extractors of videos, channels and
playlists, and their link patterns already cover every domain of the site. That
module's name is the Site's key. A page only the generic extractor handles is a
Site of its own per domain.

Telling the extractor needs no network request, only VODLoft's own copy of yt-dlp.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import TypeVar
from urllib.parse import urlsplit

from ..contract import GENERIC_PREFIX, DownloadOptions, Site, domain_site, link_host, on_domain
from ..cookies import site_cookies
from ..registry import named_site_for
from .. import ytdlp_runner as runner
from . import accounts, impersonation
from .site_contracts import CONTRACTS, MEMBERS_KEY, PREMIUM_KEY, OtherSites
from .site_contracts.other_sites import SITE_FIELDS
from .site_contracts.soundcloud import ALBUM_LIST, PLAYLIST_LIST

__all__ = [
    "ALBUM_LIST", "MEMBERS_KEY", "PLAYLIST_LIST", "PREMIUM_KEY", "api_key_sites", "cookies_for", "reach", "reached", "run_json", "download_options", "extractor_for", "no_page_of_its_site", "search_sites", "share_link_site", "site_for", "site_of",
]

_T = TypeVar("_T")
_PREFIX = "yt_dlp.extractor."
_extractors: list | None = None
_lock = threading.Lock()


def _extractor_classes() -> list:
    """yt-dlp's extractors in the order it tries them, the generic one last. Loading them takes a second or two, once."""
    global _extractors
    with _lock:
        if _extractors is None:
            from yt_dlp.extractor import gen_extractor_classes

            _extractors = list(gen_extractor_classes())
        return _extractors


def _family(extractor) -> str:
    """The extractor's module, without the module's own parts: ``yt_dlp.extractor.youtube._tab`` is ``youtube``."""
    module = str(getattr(extractor, "_module", "") or extractor.__module__)
    if module.startswith(_PREFIX) and module != f"{_PREFIX}lazy_extractors":
        return module.removeprefix(_PREFIX).split(".")[0].lower()
    return str(extractor.IE_NAME).split(":")[0].lower()


def extractor_for(url: str):
    """The yt-dlp extractor of the link's page, or None for a page only the generic extractor would read."""
    extractor = next((candidate for candidate in _extractor_classes() if candidate.suitable(url)), None)
    return None if extractor is None or extractor.ie_key() == "Generic" else extractor


def share_link_site(url: str) -> str | None:
    """The key of the Site whose share link the link is, such as SoundCloud's on.soundcloud.com or Facebook's
    facebook.com/share/; None for any other link."""
    host, path = link_host(url), urlsplit(url).path
    return next((
        key for key, contract in CONTRACTS.items()
        if host in getattr(contract, "share_hosts", ())
        or (path.startswith(getattr(contract, "share_paths", ())) and any(on_domain(host, own) for own in contract.domains))
    ), None)


def site_for(url: str) -> Site:
    host = link_host(url)
    if shared := share_link_site(url):
        # yt-dlp has no extractor of share links; they are their Site's all the same.
        return site_of(shared, domain_site(url).name)
    extractor = extractor_for(url)
    domain = domain_site(url)
    if extractor is None:
        # A page only the generic extractor handles, such as a site's home page, is on the site whose domain it is,
        # or else a Site of its own per domain, with what OtherSites offers.
        contract = next((
            contract for contract in CONTRACTS.values() if any(on_domain(host, own) for own in contract.domains)
        ), None)
        return site_of(contract.key if contract else domain.key, domain.name)
    return site_of(_family(extractor), domain.name)


def no_page_of_its_site(url: str) -> bool:
    """Whether the link is on a Site with a contract of its own, such as YouTube, but is none of its pages with media:
    only yt-dlp's generic extractor would read it, such as a video link without its id (``watch?v=``) or the home
    page. Reading it would bring whatever the page leads to, such as YouTube's recommended videos."""
    host = link_host(url)
    if not any(on_domain(host, own) for contract in CONTRACTS.values() for own in contract.domains):
        return False
    if share_link_site(url):
        return False
    return extractor_for(url) is None


def cookies_for(url: str, use: bool = True) -> Path | None:
    """The cookies file of the link's Site, which yt-dlp signs in with there, with the user's account sign-in on the
    Site when there is one; ``use`` False leaves both out.

    A Site some Source is made for, such as NPO Start, has its cookies file whichever Source fetches it,
    and a Site that takes no cookies, such as The Daily Wire, never gets one.
    """
    site = named_site_for(url) or site_for(url)
    if not use or not site.takes_cookies:
        return None
    return accounts.cookies_file(site, site_cookies(site.key))


def reach(url: str) -> tuple[str, ...]:
    """What yt-dlp is told for a run on the link's Site: to pose as a browser where VODLoft learnt it must
    (``impersonation``). A search or a bare id has no Site, and gets nothing."""
    return impersonation.reach(site_for(url).key) if "://" in url else ()


def reached(url: str, run: Callable[[tuple[str, ...]], _T]) -> _T:
    """``run`` for the link, with what yt-dlp is told on its Site, and made again as a browser when the Site turned
    yt-dlp away (``impersonation.reached``)."""
    return impersonation.reached(site_for(url), run) if "://" in url else run(())


def run_json(*args: str, link: str | None = None, **kwargs) -> dict:
    """``runner.run_json`` for a link, the last argument or ``link``, as its Site must be reached (``reached``)."""
    return reached(link or args[-1], lambda options: runner.run_json(*options, *args, **kwargs))


@cache
def site_of(key: str, host: str | None = None) -> Site:
    """The Site with the key, as yt-dlp fetches it: its own contract, and ``OtherSites`` for whatever that leaves out,
    or for a site without a contract. A link's host names a Site without a name of its own. A contract never changes,
    so each Site is built once per key and host. Without a host, the Site has its contract's own domains, so a Site
    first seen through a short link, such as youtu.be, still signs in on youtube.com."""
    contract = CONTRACTS.get(key, OtherSites)
    if host is None and key.startswith(GENERIC_PREFIX):
        # A Site of its own domain (``domain_site``) is named after the domain, such as example.com.
        host = key.removeprefix(GENERIC_PREFIX)
    values ={name: getattr(contract, name) for name in SITE_FIELDS if hasattr(contract, name)}
    values["accesses"] = _accesses(contract)
    if values.get("audio_only"):
        # On a site with sound only, what yt-dlp offers every site is for sound, unless its contract says otherwise.
        for name in ("downloads", "upgrade_checks"):
            if values[name] is getattr(OtherSites, name):
                values[name] = values[name].for_audio_only()
    return Site(key, contract.name or host or key, (host,) if host else contract.domains, **values)


def api_key_sites() -> tuple[Site, ...]:
    """The Sites yt-dlp's API key is for, such as YouTube for the YouTube Data API key."""
    return tuple(site_of(key) for key, contract in sorted(CONTRACTS.items()) if getattr(contract, "takes_api_key", False))


def search_sites() -> tuple[Site, ...]:
    """The Sites VODLoft can search through yt-dlp, such as YouTube and SoundCloud, in the order of their contracts."""
    return tuple(site_of(key) for key, contract in CONTRACTS.items() if getattr(contract, "searchable", False))


def _accesses(contract: type[OtherSites]):
    """The site's own names for the accesses yt-dlp tells, and the general ones for those it has none for."""
    own = contract.accesses
    return own + tuple(access for access in OtherSites.accesses if access.key not in {mine.key for mine in own})


def download_options() -> DownloadOptions:
    """What any Site yt-dlp downloads from offers: the quality choices and subtitles, and an HLS bundle from some."""
    return DownloadOptions.combined((OtherSites.downloads, *(contract.downloads for contract in CONTRACTS.values())))
