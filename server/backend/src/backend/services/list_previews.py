"""Lists the Seasons dialog lists ahead of its review, so it can say exactly what saving moves without saving anything.

When the user switches on a list VODLoft has not listed yet, or adds a link, the dialog asks for it to be listed right
away, in the background, while the user goes on with the dialog. The review waits for a listing that is still running
instead of starting it again, and a list switched off again keeps its listing: what was listed stays known until the
dialog closes, so trying settings out lists nothing twice. Saving takes the listed videos along.

The listings of one open dialog are kept by the token the dialog makes when it opens, and forgotten when it closes or
after an hour without being asked for."""
from __future__ import annotations

import contextvars
from functools import partial
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from enum import Enum

from progress_plan import PlanSnapshot, PlanTracker, StageSpec

from backend.services.source_options import ytdlp_call_options
from sources import ItemRef, VideoDetails, get_source

logger = logging.getLogger(__name__)

# Listings kept for a dialog that stops asking, such as a closed browser tab.
_KEPT_FOR = 3600
# Lists looked up at once: each is one slow lookup at its Site.
_AT_ONCE = 4


class ListingState(str, Enum):
    LISTING = "listing"
    LISTED = "listed"
    FAILED = "failed"


@dataclass(frozen=True)
class ListToList:
    """A list the dialog wants listed: one of the collection's, by ``list_id``, or a link the user adds, by the
    ``link`` the user gave."""

    source_key: str
    url: str
    ytdlp_options: tuple[str, ...] = ()
    list_id: int | None = None
    link: str | None = None

    @property
    def key(self) -> tuple[int | None, str | None]:
        return self.list_id, self.link


@dataclass(frozen=True)
class Listing:
    """How far the listing of one list is."""

    list_id: int | None
    link: str | None
    state: ListingState
    items: tuple[ItemRef, ...] = ()
    """The videos it lists, in its order, once listed."""
    source_key: str | None = None
    ytdlp_options: tuple[str, ...] = ()
    """How it was listed, which is how its videos are looked up."""

    @property
    def slugs(self) -> tuple[str, ...]:
        return tuple(item.slug for item in self.items)

    @property
    def count(self) -> int:
        return len(self.items)


@dataclass(frozen=True)
class VideoToLookUp:
    """A listed video that is new to the collection, to look up at its Source the way it was listed."""

    item: ItemRef
    source_key: str
    ytdlp_options: tuple[str, ...] = ()


@dataclass(frozen=True)
class LookedUp:
    """What the dialog's lookups found so far: each video's details by its slug, None for one its Source does not give,
    such as a private video; and how many are still being looked up. A video whose lookup failed is in neither."""

    details: dict[str, VideoDetails | None]
    running: int = 0


@dataclass
class _Dialog:
    jobs: dict[tuple[int | None, str | None], Future]
    asked: float
    listed_by: dict[tuple[int | None, str | None], ListToList] = field(default_factory=dict)
    """How each list was listed."""
    reviews: int = 0
    """How many reviews the dialog asked for: only the latest is still wanted."""
    kept: dict = field(default_factory=dict)
    """What the dialog's previews and reviews read of the collection, kept for the next one."""
    saving: dict | None = None
    """The plan of the save the dialog runs now, or ran last, as ``{"main_activity", "stages"}``."""
    looked_up: dict[str, Future] = field(default_factory=dict)
    """The lookup of each video the dialog looked up, by its slug: one lookup holds a few videos."""


_lock = threading.Lock()
_dialogs: dict[tuple[str, str], _Dialog] = {}
_pool: ThreadPoolExecutor | None = None


def _executor() -> ThreadPoolExecutor:
    global _pool
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=_AT_ONCE, thread_name_prefix="list-preview")
    return _pool


def _list(wanted: ListToList) -> tuple[ItemRef, ...]:
    with ytdlp_call_options(wanted.source_key, *wanted.ytdlp_options):
        return tuple(get_source(wanted.source_key).list_items(wanted.url))


def _look_up(source_key: str, ytdlp_options: tuple[str, ...], items: list[ItemRef]) -> dict[str, VideoDetails | None]:
    with ytdlp_call_options(source_key, *ytdlp_options):
        return get_source(source_key).item_details(items)


def _forget_old(now: float) -> None:
    for key in [key for key, dialog in _dialogs.items() if now - dialog.asked > _KEPT_FOR]:
        _dialogs.pop(key)


def start_listings(collection_slug: str, token: str, wanted: list[ListToList]) -> None:
    """List each of ``wanted`` in the background, unless this dialog listed it already or is listing it now."""
    now = time.monotonic()
    with _lock:
        _forget_old(now)
        dialog = _dialogs.setdefault((collection_slug, token), _Dialog({}, now))
        dialog.asked = now
        for one in wanted:
            if one.key in dialog.jobs:
                continue
            # It runs in a copy of this context, which tells the Source's pacing whose requests they are.
            job = _executor().submit(contextvars.copy_context().run, _list, one)
            # Logged once, when it ends: the dialog asks how the listings are every few seconds.
            list_id, link = one.key
            job.add_done_callback(partial(_log_failure, link or f"list {list_id}"))
            dialog.jobs[one.key] = job
            dialog.listed_by[one.key] = one


def _log_failure(listed: str, job) -> None:
    if not job.cancelled() and (error := job.exception()) is not None:
        logger.info("Could not list %s for the Seasons dialog: %s", listed, error)


def listings(collection_slug: str, token: str | None) -> list[Listing]:
    """How far each listing of this dialog is."""
    if token is None:
        return []
    with _lock:
        dialog = _dialogs.get((collection_slug, token))
        if dialog is None:
            return []
        dialog.asked = time.monotonic()
        jobs = dict(dialog.jobs)
        listed_by = dict(dialog.listed_by)
    found: list[Listing] = []
    for (list_id, link), job in jobs.items():
        if not job.done():
            found.append(Listing(list_id, link, ListingState.LISTING))
        elif job.exception() is not None:
            found.append(Listing(list_id, link, ListingState.FAILED))
        else:
            how = listed_by[(list_id, link)]
            found.append(Listing(
                list_id, link, ListingState.LISTED, items=job.result(), source_key=how.source_key,
                ytdlp_options=how.ytdlp_options,
            ))
    return found


def look_up_videos(collection_slug: str, token: str | None, wanted: list[VideoToLookUp]) -> LookedUp:
    """Look each of ``wanted`` up in the background, unless this dialog looked it up already or is looking it up now,
    and say what the dialog's lookups of them found so far. Without a dialog, nothing is looked up."""
    if token is None:
        return LookedUp({})
    now = time.monotonic()
    with _lock:
        _forget_old(now)
        dialog = _dialogs.setdefault((collection_slug, token), _Dialog({}, now))
        dialog.asked = now
        new: dict[tuple[str, tuple[str, ...]], list[ItemRef]] = {}
        for one in wanted:
            if one.item.slug not in dialog.looked_up:
                new.setdefault((one.source_key, one.ytdlp_options), []).append(one.item)
        for (source_key, options), items in new.items():
            # One lookup per Source: a Source looks many videos up at once where its Site allows it.
            job = _executor().submit(contextvars.copy_context().run, _look_up, source_key, options, items)
            for item in items:
                dialog.looked_up.setdefault(item.slug, job)
        jobs = {one.item.slug: dialog.looked_up[one.item.slug] for one in wanted}
    details: dict[str, VideoDetails | None] = {}
    running = 0
    for slug, job in jobs.items():
        if not job.done():
            running += 1
        elif (error := job.exception()) is not None:
            logger.info("Could not look up %s for the Seasons dialog: %s", slug, error)
        elif slug in job.result():
            details[slug] = job.result()[slug]
    return LookedUp(details, running)


def newest_review(collection_slug: str, token: str | None) -> Callable[[], bool]:
    """Start a review for this dialog, which replaces the review it asked for before. Returns whether this review is
    still the dialog's newest, so a review the user's next change replaced can stop early instead of running on."""
    if token is None:
        return lambda: True
    with _lock:
        now = time.monotonic()
        _forget_old(now)
        dialog = _dialogs.setdefault((collection_slug, token), _Dialog({}, now))
        dialog.asked = now
        dialog.reviews += 1
        this = dialog.reviews

    def wanted() -> bool:
        with _lock:
            dialog = _dialogs.get((collection_slug, token))
            return dialog is not None and dialog.reviews == this

    return wanted


def kept_for_dialog(collection_slug: str, token: str | None) -> dict | None:
    """Where the dialog's previews and reviews keep what they read of the collection while it is open, so the next one
    need not read it again. None without a dialog to keep it for."""
    if token is None:
        return None
    with _lock:
        now = time.monotonic()
        _forget_old(now)
        dialog = _dialogs.setdefault((collection_slug, token), _Dialog({}, now))
        dialog.asked = now
        return dialog.kept


def saving_plan(collection_slug: str, token: str | None, steps: list[StageSpec]) -> PlanTracker | None:
    """Follow the dialog's save by a plan of ``steps``, which the dialog asks for while it waits (``saving``). None
    without a dialog to show it to."""
    if token is None:
        return None
    with _lock:
        now = time.monotonic()
        _forget_old(now)
        dialog = _dialogs.setdefault((collection_slug, token), _Dialog({}, now))
        dialog.asked = now
        # A save before this one, such as one that was refused, is over.
        dialog.saving = None

    def keep(snapshot: PlanSnapshot) -> None:
        with _lock:
            dialog.saving = {"main_activity": snapshot.main_activity, "stages": [asdict(stage) for stage in snapshot.stages]}

    return PlanTracker(steps, keep)


def saving(collection_slug: str, token: str) -> dict | None:
    """How far the dialog's save is, by its plan; None before it started one."""
    with _lock:
        dialog = _dialogs.get((collection_slug, token))
        return None if dialog is None else dialog.saving


def forget_listings(collection_slug: str, token: str) -> None:
    """The dialog closed: what it listed is not needed any more. A listing still running finishes unseen."""
    with _lock:
        _dialogs.pop((collection_slug, token), None)


__all__ = [
    "Listing", "ListingState", "ListToList", "forget_listings", "kept_for_dialog", "listings", "newest_review", "saving",
    "saving_plan", "start_listings", "look_up_videos", "VideoToLookUp", "LookedUp",
]
