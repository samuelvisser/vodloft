"""What the public demo refuses.

The demo fails closed: a request that changes something is refused unless it is on the list of what a visitor may
try (``_ALLOWED``), so a new part of the API stays shut in the demo until it is added there. Reading is allowed, but
for what tells a visitor about the server rather than about VODLoft, such as its log. Some refusals say why
(``_REFUSED``): anything that would let one visitor reach beyond the demo, keep someone's sign-in or lock the others
out. Whatever a visitor changes starts over at the next reset.
"""
from __future__ import annotations

import re

_SETTINGS = "Settings can't be changed in the VODLoft demo."
_ACCOUNTS = "Accounts and passwords can't be changed in the VODLoft demo."
_SIGN_INS = "The VODLoft demo keeps no sign-ins, cookies or API keys: it downloads nothing from a Site."
_NOTIFICATIONS = "The VODLoft demo sends no notifications."
_YTDLP = "The VODLoft demo keeps the yt-dlp it came with, and its own options for it."
_START_OVER = "The VODLoft demo starts over by itself every hour."
_UPLOADS = "Nothing can be uploaded to the VODLoft demo, so importing from another program is off."
_LOGS = "The VODLoft demo's log is kept for its server."
_NOT_IN_DEMO = "This can't be done in the VODLoft demo."

_READS = frozenset(("GET", "HEAD", "OPTIONS"))
_WRITES = "PUT POST PATCH DELETE"

# Refusals that say why: method, path in the API version, reason. Reads are refused only here.
_REFUSED: tuple[tuple[frozenset[str], re.Pattern[str], str], ...] = tuple(
    (frozenset(methods.split()), re.compile(pattern), reason) for methods, pattern, reason in (
        (_WRITES, r"/settings(/(?!cron/[^/]+/run$).*)?", _SETTINGS),
        (_WRITES, r"/auth/password", _ACCOUNTS),
        (_WRITES, r"/users(/.*)?", _ACCOUNTS),
        (_WRITES, r"/sources/authentication(/.*)?", _SIGN_INS),
        (_WRITES, r"/sources/[^/]+/api/key(/.*)?", _SIGN_INS),
        (_WRITES, r"/sources/[^/]+/program/update", _YTDLP),
        (_WRITES, r"/sources/[^/]+/ytdlp-options", _YTDLP),
        (_WRITES, r"/notifications/destinations(/.*)?", _NOTIFICATIONS),
        (_WRITES, r"/push/.*", _NOTIFICATIONS),
        (_WRITES, r"/onboarding/start-fresh", _START_OVER),
        (_WRITES, r"/imports(/.*)?", _UPLOADS),
        ("GET HEAD", r"/logs(/.*)?", _LOGS),
    )
)

# What a visitor may change, by path in the API version, whatever the method.
_ALLOWED = re.compile("|".join((
    r"/auth/(login|logout)",
    r"/onboarding/complete",
    r"/attention/.+",
    r"/pull/toasts/seen",
    r"/operations/[^/]+/(cancel|restart)",
    # Trying the library: adding, changing, downloading and removing media.
    r"/collections(/.*)?",
    r"/creators(/.*)?",
    r"/movies(/.*)?",
    r"/videos(/.*)?",
    r"/episodes/.+",
    r"/media-downloads(/.*)?",
    r"/quick-downloads(/.*)?",
    r"/library/preferences",
    r"/settings/cron/[^/]+/run",
    r"/sources/(api-key-notes|sites(/[^/]+)?|site-choices|resolve|media-links(/check)?|ytdlp-options/check)",
    # Profiles.
    r"/download-profiles(/.*)?",
    r"/local-media-profiles(/.*)?",
    r"/(collection|video)-local-media-profiles(/.*)?",
    r"/(rss|iptv|webdav)-stream-profiles(/.*)?",
    r"/stream-profiles(/.*)?",
    r"/regex/check",
    # Which messages VODLoft would show; it sends none in the demo.
    r"/notifications/rules(/.*)?",
    r"/account/notifications/(rules|devices)(/.*)?",
)))


def demo_refusal(method: str, path: str) -> str | None:
    """Why the demo refuses this request to its API, by its path within the API version; None when it does not."""
    for methods, pattern, reason in _REFUSED:
        if method in methods and pattern.fullmatch(path):
            return reason
    if method in _READS or _ALLOWED.fullmatch(path):
        return None
    return _NOT_IN_DEMO
