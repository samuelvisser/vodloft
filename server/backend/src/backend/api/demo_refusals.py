"""What the public demo refuses: anything that would let one visitor reach beyond the demo, keep someone's sign-in
or lock the others out. Everything else works as it does anywhere, and starts over at the next reset."""
from __future__ import annotations

import re

_SETTINGS = "Settings can't be changed in the VODLoft demo."
_ACCOUNTS = "Accounts and passwords can't be changed in the VODLoft demo."
_SIGN_INS = "The VODLoft demo keeps no sign-ins, cookies or API keys: it downloads nothing from a Site."
_NOTIFICATIONS = "The VODLoft demo sends no notifications."
_YTDLP = "The VODLoft demo keeps the yt-dlp it came with."
_START_OVER = "The VODLoft demo starts over by itself every hour."

# Each refused request: its method, its path in the API version, and why.
_REFUSED: tuple[tuple[frozenset[str], re.Pattern[str], str], ...] = tuple(
    (frozenset(methods.split()), re.compile(pattern), reason) for methods, pattern, reason in (
        ("PUT POST PATCH DELETE", r"/settings", _SETTINGS),
        ("POST", r"/auth/password", _ACCOUNTS),
        ("PUT POST PATCH DELETE", r"/users(/.*)?", _ACCOUNTS),
        ("PUT POST DELETE", r"/sources/authentication/.+", _SIGN_INS),
        ("PUT POST DELETE", r"/sources/[^/]+/api/key(/.*)?", _SIGN_INS),
        ("POST", r"/sources/[^/]+/program/update", _YTDLP),
        ("POST PATCH DELETE", r"/notifications/destinations(/.*)?", _NOTIFICATIONS),
        ("POST", r"/push/(subscribe|test)", _NOTIFICATIONS),
        ("POST DELETE", r"/onboarding/start-fresh", _START_OVER),
    )
)


def demo_refusal(method: str, path: str) -> str | None:
    """Why the demo refuses this request to its API, by its path within the API version; None when it does not."""
    for methods, pattern, reason in _REFUSED:
        if method in methods and pattern.fullmatch(path):
            return reason
    return None
