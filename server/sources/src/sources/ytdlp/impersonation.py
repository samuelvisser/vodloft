"""The Sites that turn yt-dlp away unless it reaches them as a browser does, and as which browser, as VODLoft learns
them.

More and more sites refuse a request that does not look like a browser's, by how it is made rather than what it says,
and yt-dlp can make its requests the way a browser makes them (``--impersonate``). Doing that everywhere would change
how VODLoft reaches sites that work as they are, and can break some (Vimeo's players did). And when yt-dlp learns to
get past a site's block itself, a fixed setting of VODLoft's would linger and may get in the way.

So a run is first made as yt-dlp makes it. Only a run a Site refused as blocked is made again, as Chrome and then as
Firefox (some sites, such as Rumble, let one through and not the other), and the way that worked is how the Site is
reached from then on. A Site that later blocks that way too, as Rumble does on some days, is tried the other ways
again, yt-dlp's own first, and keeps whichever works then. What was learnt is kept for the yt-dlp program it was
learnt with: another yt-dlp, such as an update, tries every Site its own way again.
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

BROWSERS = {"chrome": "Chrome", "firefox": "Firefox"}
"""The browsers yt-dlp may pose as, in the order they are tried, by yt-dlp's name for them; the curl_cffi VODLoft
installs with yt-dlp makes their requests."""
_IMPERSONATE = "--impersonate"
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


def _learnt() -> dict[str, str]:
    """The browser each Site was learnt to need with the yt-dlp that runs now, by Site key."""
    try:
        kept = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(kept, dict) or kept.get("program") != _program() or not isinstance(kept.get("sites"), dict):
        return {}
    return {key: browser for key, browser in kept["sites"].items() if browser in BROWSERS}


def _learn(site_key: str, browser: str | None) -> None:
    """Keep the browser the Site lets yt-dlp through as, or with None, that it lets yt-dlp through as it is."""
    with _lock:
        learnt = _learnt()
        if learnt.get(site_key) == browser:
            return
        if browser is None:
            learnt.pop(site_key, None)
        else:
            learnt[site_key] = browser
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"program": _program(), "sites": learnt}))
        os.replace(temporary, path)


def _own_choice() -> bool:
    """Whether the user's own options already say how yt-dlp impersonates: theirs win, and VODLoft learns nothing."""
    return _IMPERSONATE in current_call_options()


def _options(browser: str | None) -> tuple[str, ...]:
    return (_IMPERSONATE, browser) if browser else ()


def reach(site_key: str) -> tuple[str, ...]:
    """What yt-dlp is told for a run on the Site: to pose as the browser that was learnt for it, else nothing."""
    return () if _own_choice() else _options(_learnt().get(site_key))


def blocked(message: str) -> bool:
    """Whether yt-dlp's error says the site turned it away rather than refused the video."""
    text = message.lower()
    return any(sign in text for sign in _BLOCKED)


def reached(site: Site, run: Callable[[tuple[str, ...]], _T]) -> _T:
    """``run`` as the Site was learnt to need (``reach``). While the Site refuses a run as blocked, it is made again
    the other ways (yt-dlp's own, as Chrome, as Firefox), each a step of its own in the plan the run is shown in
    (``runs_shown_in``), so the wait has its reason. The way that works is how the Site is reached from now on; when
    none does, the first run's error stands and what was learnt stays."""
    if _own_choice():
        return run(())
    learnt = _learnt().get(site.key)
    ways = [learnt, *(way for way in (None, *BROWSERS) if way != learnt)]
    error: runner.YtDlpError | None = None
    refused: str | None = None
    for way in ways:
        try:
            with _shown(site, way, refused) if error is not None else contextlib.nullcontext():
                result = run(_options(way))
        except runner.YtDlpError as exc:
            if error is None:
                error = exc
            if not blocked(str(exc)):
                break
            refused = way
            continue
        _learn(site.key, way)
        return result
    assert error is not None
    raise error


def _shown(site: Site, way: str | None, refused: str | None):
    """The plan step of a run made again ``way`` after the Site turned away the one made ``refused``."""
    plan = current_run_plan()
    if plan is None:
        return contextlib.nullcontext()
    turned = f"{site.name} turned yt-dlp away" + (f" as {BROWSERS[refused]}" if refused else "")
    how = f"as {BROWSERS[way]}" if way else "as yt-dlp itself"
    return plan.step(f"ytdlp_as_browser_{next(_retries)}", f"{turned}: trying again {how}", code="ytdlp_as_browser")
