"""The Sites that turn yt-dlp away unless it reaches them as a browser does, as VODLoft learns them.

More and more sites refuse a request that does not look like a browser's, by how it is made rather than what it says,
and yt-dlp can make its requests the way Chrome makes them (``--impersonate``). Doing that everywhere would change how
VODLoft reaches sites that work as they are, and can break some (Vimeo's players did). And when yt-dlp learns to get
past a site's block itself, a fixed setting of VODLoft's would linger and may get in the way.

So a run is first made as yt-dlp makes it. Only a run a Site refused as blocked is made once more as Chrome, and when
that one works, the Site is reached as Chrome from then on. That is kept for the yt-dlp program it was learnt with:
another yt-dlp, such as an update, tries the Site its own way again.
"""
from __future__ import annotations

import contextlib
import itertools
import json
import os
import threading
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, version as package_version
from typing import TypeVar

from .. import ytdlp_runner as runner
from ..contract import Site
from ..ytdlp_options import current_call_options, current_run_plan

IMPERSONATE = ("--impersonate", "chrome")
"""How yt-dlp reaches a Site as a browser: as Chrome, which the curl_cffi VODLoft installs with yt-dlp makes."""
# What yt-dlp says when a site refused it as a bot rather than for the video itself, in lower case. Reddit says its
# API can't be reached (signed in) or asks for an account (not signed in); other sites answer 403 or Cloudflare's page.
_BLOCKED = (
    "403", "forbidden", "cloudflare", "anti-bot", "unable to access", "blocked", "account authentication is required",
)
_lock = threading.Lock()
_retries = itertools.count(1)
_T = TypeVar("_T")


def _path():
    return runner.ytdlp_directory() / "impersonated.json"


def _program() -> str:
    """Which yt-dlp runs now: the updated release by its file, else the version of the package VODLoft ships."""
    updated = runner.updated_program_path()
    try:
        found = updated.stat()
    except OSError:
        try:
            return package_version("yt-dlp")
        except PackageNotFoundError:
            return "unknown"
    return f"release:{found.st_size}:{found.st_mtime_ns}"


def _learnt() -> frozenset[str]:
    """The Sites learnt to need a browser's requests with the yt-dlp that runs now."""
    try:
        kept = json.loads(_path().read_text())
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(kept, dict) or kept.get("program") != _program():
        return frozenset()
    return frozenset(key for key in kept.get("sites") or () if isinstance(key, str))


def _learn(site_key: str) -> None:
    with _lock:
        learnt = _learnt()
        if site_key in learnt:
            return
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"program": _program(), "sites": sorted(learnt | {site_key})}))
        os.replace(temporary, path)


def _own_choice() -> bool:
    """Whether the user's own options already say how yt-dlp impersonates: theirs win, and VODLoft learns nothing."""
    return IMPERSONATE[0] in current_call_options()


def reach(site_key: str) -> tuple[str, ...]:
    """What yt-dlp is told for a run on the Site: to reach it as Chrome where that was learnt, else nothing."""
    return IMPERSONATE if not _own_choice() and site_key in _learnt() else ()


def blocked(message: str) -> bool:
    """Whether yt-dlp's error says the site turned it away rather than refused the video."""
    text = message.lower()
    return any(sign in text for sign in _BLOCKED)


def reached(site: Site, run: Callable[[tuple[str, ...]], _T]) -> _T:
    """``run`` with what yt-dlp is told for the Site (``reach``). A run the Site refused as blocked is made once more
    as Chrome, as a step of its own in the plan the run is shown in (``runs_shown_in``), so the wait has its reason.
    When that works, the Site is reached that way from now on; when it does not, the first run's error stands."""
    options = reach(site.key)
    try:
        return run(options)
    except runner.YtDlpError as exc:
        if options or _own_choice() or not blocked(str(exc)):
            raise
        error = exc
    try:
        with _shown(site):
            result = run(IMPERSONATE)
    except runner.YtDlpError:
        raise error from None
    _learn(site.key)
    return result


def _shown(site: Site):
    plan = current_run_plan()
    if plan is None:
        return contextlib.nullcontext()
    return plan.step(
        f"ytdlp_as_browser_{next(_retries)}", f"{site.name} turned yt-dlp away: trying again as a browser",
        code="ytdlp_as_browser",
    )
