"""Lookups kept a while by link, shared by whoever asks for them while they run."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from typing import Generic, TypeVar

_CACHE_SECONDS = 300

T = TypeVar("T")


class SharedLookups(Generic[T]):
    """Lookups kept a while by link. Asking for one again reuses it, and asking for one that is still running waits
    for it instead of asking the Site again, such as Add collection asking for a link Add media is still looking up.
    A failed lookup is not kept: whoever waited for it gets its error, and the next ask tries again."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kept: dict[str, tuple[float, T]] = {}
        self._running: dict[str, Future[T]] = {}

    def kept(self, key: str) -> T | None:
        """The answer kept for the key, without asking for it."""
        with self._lock:
            found = self._kept.get(key)
        return found[1] if found is not None and time.monotonic() - found[0] < _CACHE_SECONDS else None

    def get(self, key: str, look_up: Callable[[], T], *, also_by: Callable[[T], str | None] = lambda _: None) -> T:
        """The answer for the key: kept, from the lookup running for it, or from ``look_up``, which then keeps it by
        ``also_by`` of the answer too, such as the link the Site answered at."""
        now = time.monotonic()
        with self._lock:
            self._kept = {kept: value for kept, value in self._kept.items() if now - value[0] < _CACHE_SECONDS}
            if key in self._kept:
                return self._kept[key][1]
            running = self._running.get(key)
            ours = None if running is not None else self._running.setdefault(key, Future())
        if ours is None:
            return running.result()
        try:
            value = look_up()
        except BaseException as exc:
            with self._lock:
                del self._running[key]
            ours.set_exception(exc)
            raise
        with self._lock:
            self._kept[key] = (now, value)
            if (other := also_by(value)) is not None:
                self._kept.setdefault(other, (now, value))
            del self._running[key]
        ours.set_result(value)
        return value
