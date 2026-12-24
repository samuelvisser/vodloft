"""A limit on how much VODLoft may fetch and write while it runs, such as for its public demo.

Without a limit, nothing is counted. With one, every byte the downloader fetches over HTTP, every picture VODLoft
keeps and every test file it makes counts toward it, and whatever would go beyond it is refused.
"""
from __future__ import annotations

import threading

from .errors import DownloadError


class FetchLimitReached(DownloadError):
    """VODLoft fetched and wrote as much as it may."""


_lock = threading.Lock()
_limit: int | None = None
_message = ""
_spent = 0


def limit_fetched_bytes(limit: int | None, message: str = "") -> None:
    """Allow at most ``limit`` bytes from now on, refused with ``message``; None takes the limit away."""
    global _limit, _message, _spent
    with _lock:
        _limit, _message, _spent = limit, message, 0


def spend(amount: int) -> None:
    """Count ``amount`` bytes, or refuse them when they would go beyond the limit."""
    global _spent
    if _limit is None or amount <= 0:
        return
    with _lock:
        if _limit is None:
            return
        if _spent + amount > _limit:
            raise FetchLimitReached(_message or f"VODLoft may fetch at most {_limit} bytes")
        _spent += amount
