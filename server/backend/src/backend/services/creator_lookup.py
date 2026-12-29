"""Looking up the creator behind a collection's link, or one of a creator's accounts, at its Site: slow, so done
outside write transactions, shared between lookups of the same creator, and reported by plan steps."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass

from progress_plan import PlanSnapshot, PlanTracker, StageSpec
from sources import CreatorDetails, Feature, Site, get_source

from backend.services.errors import ServiceError
from backend.services.source_options import ytdlp_call_options
from backend.services.source_requests import asking_source
from backend.utils.helpers import name_in_text


class LookupPlan:
    """The plan a creator lookup reports while it runs: the Site's own steps of looking the creator up, between the
    steps taken around them, such as finding the creator behind a collection's link before and checking the library
    after."""

    def __init__(self, sink: Callable[[PlanSnapshot], None] | None = None) -> None:
        self._sink = sink
        self._lock = threading.RLock()
        self._site = PlanSnapshot(())
        # How many of the steps around the Site's go before them, once the Site's lookup has begun.
        self._before: int | None = None
        self._own = PlanTracker(sink=lambda _snapshot: self._emit())

    def step(self, id: str, label: str):
        """Runs a step of the lookup's own for as long as the block does."""
        self._own.add(StageSpec(id=id, code=id, label=label))
        return self._own.running(id)

    def site(self, snapshot: PlanSnapshot) -> None:
        """The Site's plan of looking the creator up, as it is now."""
        with self._lock:
            if self._before is None:
                self._before = len(self._own.snapshot().stages)
            self._site = snapshot
            self._emit()

    def _emit(self) -> None:
        if self._sink is None:
            return
        with self._lock:
            own, site = self._own.snapshot(), self._site
            at = len(own.stages) if self._before is None else self._before
            own_running = own.main is not None and own.main.state in ("running", "waiting")
            main = own.main_activity if own_running or not site.stages else site.main_activity
            self._sink(PlanSnapshot(own.stages[:at] + site.stages + own.stages[at:], main))


# A creator's lookup takes seconds. Looking a creator up takes what a lookup of the same creator started in the last
# minute found, such as the one behind a collection's link and the creator's page offerings, or waits for it while it
# runs and follows its plan from where it is. Joining the creator uses its lookup's id instead, see ``lookups``.
_FRESH_SECONDS = 60


class _SiteLookup:
    """One lookup of a creator at its Site, by the Site's plan, which every lookup of the same creator while it is
    fresh follows."""

    def __init__(self) -> None:
        self.started = time.monotonic()
        self.future: Future[CreatorDetails] = Future()
        self._lock = threading.Lock()
        self._followers: list[Callable[[PlanSnapshot], None]] = []
        self.plan = PlanTracker(sink=lambda _snapshot: self._tell())

    def _tell(self) -> None:
        with self._lock:
            snapshot = self.plan.snapshot()
            for follower in self._followers:
                follower(snapshot)

    def follow(self, follower: Callable[[PlanSnapshot], None]) -> None:
        """Tells ``follower`` the plan as it is now, and each time it changes."""
        with self._lock:
            follower(self.plan.snapshot())
            self._followers.append(follower)


_lookups: dict[tuple[str, str, str], _SiteLookup] = {}
_lookups_lock = threading.Lock()


def shared_lookup(key: tuple[str, str, str], work: Callable[[PlanTracker], CreatorDetails], plan: LookupPlan | None) -> CreatorDetails:
    """What ``work`` finds by its plan, or what a lookup of the same creator started in the last minute found or will
    find, with ``plan`` following the plan of whichever lookup it is."""
    now = time.monotonic()
    with _lookups_lock:
        for old in [old for old, lookup in _lookups.items() if now - lookup.started >= _FRESH_SECONDS and lookup.future.done()]:
            del _lookups[old]
        lookup = _lookups.get(key)
        mine = lookup is None or now - lookup.started >= _FRESH_SECONDS
        if mine:
            lookup = _lookups[key] = _SiteLookup()
    if not mine and lookup.future.done():
        # Found already: there is nothing left to follow, so the lookup shows no steps.
        return lookup.future.result()
    if plan is not None:
        lookup.follow(plan.site)
    if not mine:
        return lookup.future.result()
    try:
        details = work(lookup.plan)
    except BaseException as exc:
        with _lookups_lock:
            if _lookups.get(key) is lookup:
                # A lookup that failed is tried again by the next one.
                del _lookups[key]
        lookup.future.set_exception(exc)
        raise
    lookup.future.set_result(details)
    return details


@dataclass(frozen=True)
class CollectionLink:
    source_key: str
    title: str
    url: str


def look_up_collection_creator(link: CollectionLink, plan: LookupPlan | None = None) -> CreatorDetails:
    """The creator behind the collection's link, asked of its Source the way the Add creator page asks it, reporting by
    ``plan``. Slow: call it outside a transaction."""
    plan = plan or LookupPlan()
    source = get_source(link.source_key)
    if not source.has(Feature.CREATORS):
        raise ServiceError(f"{source.name} has no creators")
    site = source.site_for(link.url)
    label = (site.creator_names if site is not None else Site.creator_names).singular
    with ytdlp_call_options(link.source_key):
        with asking_source(f"Could not look up the {label}"), plan.step("find_creator", f"Finding the {label} behind the link"):
            ref = source.creator_of(link.url)
        if ref is None:
            raise ServiceError(f"VODLoft found no {label} behind the link of {name_in_text(link.title)}")
        with asking_source(f"Could not look up the {label}"):
            return shared_lookup(("identity", link.source_key, ref), lambda tracker: source.creator_identity(ref, tracker), plan)
