from __future__ import annotations

import errno
import socket
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Any


NO_INTERNET_CONNECTION_MESSAGE = "No internet connection"


class NoInternetConnectionError(ConnectionError):
    """Raised when the host clearly has no usable route/DNS path to the internet."""

    def __init__(self) -> None:
        super().__init__(NO_INTERNET_CONNECTION_MESSAGE)


_NETWORK_ERRNOS = {
    value
    for value in (
        getattr(errno, "ENETDOWN", None),
        getattr(errno, "ENETUNREACH", None),
        getattr(errno, "EHOSTDOWN", None),
        getattr(errno, "EHOSTUNREACH", None),
    )
    if value is not None
}

_GAI_ERRNOS = {
    value
    for value in (
        getattr(socket, "EAI_AGAIN", None),
        getattr(socket, "EAI_FAIL", None),
    )
    if value is not None
}

# What the host says when it has no route out at all.
_NETWORK_TEXT_MARKERS = (
    "network is unreachable",
    "network unreachable",
    "no route to host",
)
# What a name lookup that failed says. One unknown or expired domain says the same, so these only mean an outage when
# well-known names cannot be looked up either.
_RESOLVE_TEXT_MARKERS = (
    "temporary failure in name resolution",
    "nodename nor servname provided, or not known",
    "getaddrinfo failed",
    "could not resolve host",
    "failed to resolve host",
    "failed to resolve hostname",
)
# Names that always resolve while the host can look names up, and how long the answer is kept.
_WELL_KNOWN_HOSTS = ("www.google.com", "cloudflare.com", "www.microsoft.com")
_RESOLVE_CHECK_SECONDS = 3
_RESOLVE_KEPT_SECONDS = 30
_resolve_lock = threading.Lock()
_resolve_checked: tuple[float, bool] | None = None


def _resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def _names_resolve() -> bool:
    """Whether the host can look up well-known names now, kept a little while: a failed lookup of one domain is then
    that domain's problem, not an outage. A lookup that hangs counts as failed."""
    global _resolve_checked
    with _resolve_lock:
        if _resolve_checked is not None and time.monotonic() - _resolve_checked[0] < _RESOLVE_KEPT_SECONDS:
            return _resolve_checked[1]
        pool = ThreadPoolExecutor(max_workers=len(_WELL_KNOWN_HOSTS), thread_name_prefix="resolve-check")
        try:
            futures = [pool.submit(_resolves, host) for host in _WELL_KNOWN_HOSTS]
            deadline = time.monotonic() + _RESOLVE_CHECK_SECONDS
            answer = False
            for future in futures:
                try:
                    if future.result(timeout=max(deadline - time.monotonic(), 0)):
                        answer = True
                        break
                except FutureTimeout:
                    break
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        _resolve_checked = (time.monotonic(), answer)
        return answer


def _exception_chain(error: BaseException) -> Iterator[BaseException]:
    """Yield nested transport exceptions without relying on one HTTP library."""
    pending: list[BaseException] = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        identity = id(current)
        if identity in seen:
            continue
        seen.add(identity)
        yield current

        for nested in (
            current.__cause__,
            current.__context__,
            getattr(current, "reason", None),
        ):
            if isinstance(nested, BaseException):
                pending.append(nested)
        for nested in getattr(current, "exceptions", ()):
            if isinstance(nested, BaseException):
                pending.append(nested)
        for arg in current.args:
            if isinstance(arg, BaseException):
                pending.append(arg)


def message_indicates_no_internet(value: Any) -> bool:
    """Recognize transport messages that specifically indicate local connectivity loss: no route out, or a name that
    could not be looked up while well-known names cannot be either."""
    text = str(value or "").casefold()
    if any(marker in text for marker in _NETWORK_TEXT_MARKERS):
        return True
    return any(marker in text for marker in _RESOLVE_TEXT_MARKERS) and not _names_resolve()


def is_no_internet_error(error: BaseException | None) -> bool:
    """Return True only for strong evidence that the local internet path is unavailable.

    Generic timeouts, TLS failures, connection refusals and HTTP errors are deliberately
    excluded because they can mean that only the remote service is unhealthy.
    """
    if error is None:
        return False

    for current in _exception_chain(error):
        if isinstance(current, NoInternetConnectionError):
            return True
        if isinstance(current, socket.gaierror) and current.errno in _GAI_ERRNOS:
            # One domain whose name servers fail says the same.
            if not _names_resolve():
                return True
            continue
        if isinstance(current, OSError) and current.errno in _NETWORK_ERRNOS:
            return True
        if message_indicates_no_internet(current):
            return True
    return False


def normalize_no_internet_error(error: BaseException) -> BaseException:
    """Replace a library-specific outage exception with VODLoft's stable error."""
    if isinstance(error, NoInternetConnectionError):
        return error
    if is_no_internet_error(error):
        normalized = NoInternetConnectionError()
        normalized.__cause__ = error
        return normalized
    return error
