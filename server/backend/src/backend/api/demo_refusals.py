"""What the public demo refuses.

The demo fails closed: a request that changes something is refused unless it is on the list of what a visitor may
try (``_ALLOWED``), so a new part of the API stays shut in the demo until it is added there. Reading is allowed, but
for what tells a visitor about the server rather than about VODLoft, such as its log. Some refusals say why
(``_REFUSED``): anything that would let one visitor reach beyond the demo, keep someone's sign-in or lock the others
out. Whatever a visitor changes starts over at the next reset.
"""
from __future__ import annotations

import re

from backend.types.demo_locks import DEMO_LOCKS

_NOT_IN_DEMO = "This can't be done in the VODLoft demo."

_READS = frozenset(("GET", "HEAD", "OPTIONS"))
_WRITES = "PUT POST PATCH DELETE"

# Refusals that say why: method, path in the API version, reason. Reads are refused only here.
_REFUSED: tuple[tuple[frozenset[str], re.Pattern[str], str], ...] = tuple(
    (frozenset(methods.split()), re.compile(pattern), reason) for methods, pattern, reason in (
        (_WRITES, r"/settings(/(?!cron/[^/]+/run$).*)?", DEMO_LOCKS.settings),
        (_WRITES, r"/auth/(password|oidc/link)", DEMO_LOCKS.accounts),
        (_WRITES, r"/users(/.*)?", DEMO_LOCKS.accounts),
        (_WRITES, r"/sources/authentication(/.*)?", DEMO_LOCKS.sign_ins),
        (_WRITES, r"/sources/[^/]+/api/key(/.*)?", DEMO_LOCKS.sign_ins),
        (_WRITES, r"/sources/[^/]+/program/update", DEMO_LOCKS.ytdlp),
        (_WRITES, r"/sources/[^/]+/ytdlp-options", DEMO_LOCKS.ytdlp),
        (_WRITES, r"/notifications/destinations(/.*)?", DEMO_LOCKS.notifications),
        (_WRITES, r"/push/.*", DEMO_LOCKS.notifications),
        (_WRITES, r"/onboarding/start-fresh", DEMO_LOCKS.start_over),
        (_WRITES, r"/imports(/.*)?", DEMO_LOCKS.uploads),
        ("GET HEAD", r"/logs(/.*)?", DEMO_LOCKS.logs),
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
