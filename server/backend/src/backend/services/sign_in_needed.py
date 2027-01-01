"""A link a Site only shows to someone signed in, told apart from other failures so the UI can say so plainly and link
to where the user signs in on that Site.

Which errors mean that is the Source's to tell (``Source.needs_cookies``): yt-dlp, for one, adds the same hint about
cookies to every sign-in refusal of every site it supports.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from backend.db.core import get_session, run_write_transaction
from backend.db.models import Site as SiteRecord
from backend.services.sites import add_site
from backend.services.source_requests import SourceRequestError
from sources import Site, Source, UnknownSourceError, get_source, site_accounts, site_for, site_of
from sources.cookies import site_cookies

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SignInNeeded:
    """The Site to sign in on, and what to tell the user about it. The UI adds where to sign in, or whom to ask."""

    site_key: str
    site_name: str
    message: str


class SignInNeededError(SourceRequestError):
    """A Site would only answer someone signed in. The API reports it as a bad gateway, with the Site to sign in on."""

    def __init__(self, needed: SignInNeeded):
        super().__init__(needed.message)
        self.needed = needed


def sign_in_data(needed: SignInNeeded | None) -> dict:
    """What a message about a failure adds beside its words, such as an API answer, a toast or a state on Home: the
    Site to sign in on, when signing in is what the failure needs (``{"signIn": {"siteKey", "siteName"}}``)."""
    if needed is None:
        return {}
    return {"signIn": {"siteKey": needed.site_key, "siteName": needed.site_name}}


def sign_in_fields(exc: BaseException) -> dict:
    """What an API answer about a failure adds beside its message, as ``sign_in_data`` says."""
    return sign_in_data(exc.needed if isinstance(exc, SignInNeededError) else None)


def result_sign_in(result: object) -> SignInNeeded | None:
    """The Site to sign in on that a failed download left in its task's result, or None."""
    data = result.get("data") if isinstance(result, dict) else None
    needed = data.get("sign_in") if isinstance(data, dict) else None
    return SignInNeeded(**needed) if isinstance(needed, dict) else None


def signed_in_at(site_key: str | None) -> bool:
    """The Site has a cookies file or an account sign-in that VODLoft can use there."""
    return site_cookies(site_key) is not None or (bool(site_key) and site_accounts.load(site_key) is not None)


def _needed(site_key: str, site_name: str, what: str) -> SignInNeeded:
    if signed_in_at(site_key):
        message = f"{site_name} did not accept VODLoft's sign-in for {what}. The sign-in may have run out."
    else:
        message = f"{site_name} only shows {what} to someone who is signed in, and VODLoft is not signed in on {site_name}."
    return SignInNeeded(site_key, site_name, message)


def sign_in_needed(source: Source, url: str, error: BaseException) -> SignInNeededError | None:
    """What to tell the user when looking up ``url`` failed because its Site wants someone signed in, or None when the
    failure was about something else.

    A Site VODLoft does not know yet is added, so its sign-in shows under Settings › Sites, where the error links to.
    """
    if not source.needs_cookies(str(error)):
        return None
    site = site_for(url, source.id)
    s = get_session()
    try:
        known = s.get(SiteRecord, site.key) is not None
    finally:
        s.rollback()
        s.close()
    if not known:
        run_write_transaction(lambda s: add_site(s, site), concurrent=True)
        logger.info("Added %s so the user can sign in there", site.name)
    return SignInNeededError(_needed(site.key, site.name, "this link"))


def download_sign_in(source_key: str, site_key: Optional[str], error: Optional[str]) -> SignInNeeded | None:
    """The Site to sign in on when a download failed with ``error`` because its Site wants someone signed in, or
    None. The media's Site is in VODLoft already, so its sign-in shows under Settings › Sites."""
    if not error or not site_key:
        return None
    try:
        source = get_source(source_key)
    except UnknownSourceError:
        return None
    if not source.needs_cookies(error):
        return None
    site: Site = site_of(site_key)
    return _needed(site_key, site.name, "this video")
