"""Quick checks for new videos, for collections whose Source has ``Feature.QUICK_CHECK``.

A quick check asks the Source for the collection's newest items and looks up only the
ones VODLoft does not have yet, which is much cheaper than listing the whole
collection. The Source says how often each collection can be checked; the daily full
re-scan catches anything a quick check misses.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.services import check_frequency
from backend.db.core import run_write_transaction
from backend.services.check_frequency import joins_regular_checks
from backend.db.models import Episode, Collection
from config.network import is_no_internet_error
from sources import Feature, Source, get_source
from backend.services.collection_health import note_new_lists
from backend.services.link_seasons import (
    list_lists, lists_own_link, own_feeds, place_in_link_seasons, link_seasons_on, save_lists,
)
from ...helpers.listed_collections import (
    add_listed_episodes, index_listed_collection, known_episode_slugs, splits_chapters, with_chapters,
)
from backend.services.source_options import ytdlp_call_options
from backend.services.replaced_work import LISTING
from backend.services.thumbnails import newest_media_item_id
from task_manager.scheduler.db import TaskOperation
from task_manager.scheduler.types import OperationStatus
from .service import finish_index

logger = logging.getLogger(__name__)

_ACTIVE = (OperationStatus.QUEUED.value, OperationStatus.RUNNING.value, OperationStatus.WAITING.value)
# The cron that wakes the quick check does not fire to the second.
_SLACK = timedelta(minutes=1)
_last_checked: dict[int, datetime] = {}


@dataclass(frozen=True)
class QuickCheckedCollection:
    collection_id: int
    episodes_found: int | None
    """None when the check failed."""

    def as_dict(self) -> dict[str, int | bool | None]:
        return {
            "collection_id": self.collection_id,
            "episodes_found": self.episodes_found,
            **({"failed": True} if self.episodes_found is None else {}),
        }


@dataclass(frozen=True)
class QuickCheckResult:
    checked: int
    found: int
    failed: tuple[str, ...]
    collections: tuple[QuickCheckedCollection, ...]

    def summary(self) -> str:
        if not self.checked:
            return "No collection is due for a quick check"
        collections = "collection" if self.checked == 1 else "collections"
        videos = "video" if self.found == 1 else "videos"
        text = f"Checked {self.checked} {collections}: {self.found} new {videos}"
        return f"{text}; could not check {', '.join(self.failed)}" if self.failed else text


def _listed_now(s: Session) -> set[int]:
    """The collections an index or Sync now is listing, or is about to: a quick check would only list them twice."""
    return set(s.scalars(select(TaskOperation.resource_id).where(
        TaskOperation.resource_type == "collection",
        TaskOperation.kind.in_(LISTING),
        TaskOperation.status.in_(_ACTIVE),
    )))


def _due_collections(s: Session, now: datetime) -> list[tuple[Collection, Source, int]]:
    """The collections whose quick check is due, with their Source and episode count."""
    counts = dict(s.execute(select(Episode.collection_id, func.count()).group_by(Episode.collection_id)).all())
    listed = _listed_now(s)
    by_source: dict[str, list[Collection]] = {}
    for collection in s.scalars(select(Collection).order_by(Collection.id)).all():
        if collection.id in listed:
            continue
        if get_source(collection.source_key).has(Feature.QUICK_CHECK) and joins_regular_checks(collection):
            by_source.setdefault(collection.source_key, []).append(collection)
    due = []
    for source_key, collections in by_source.items():
        source = get_source(source_key)
        plans = [check_frequency.quick_check_plan(collection, counts.get(collection.id, 0)) for collection in collections]
        minutes = source.quick_check_minutes(plans)
        for collection, plan in zip(collections, plans):
            last = _last_checked.get(collection.id)
            wait = timedelta(minutes=max(minutes, plan.least_minutes))
            if last is None or now - last >= wait - _SLACK:
                due.append((collection, source, counts.get(collection.id, 0)))
    return due


def _check_collection(s: Session, *, collection: Collection, source: Source) -> int:
    """Look at the collection's newest videos, and add the ones it does not have yet. When it found some and the
    collection's playlists are seasons, it looks at the playlists too, so a new video goes to its playlist's season
    before it is downloaded."""
    with ytdlp_call_options(source, *collection.ytdlp_option_texts, session=s):
        return _check_collection_now(s, collection=collection, source=source)


def _check_collection_now(s: Session, *, collection: Collection, source: Source) -> int:
    collection_id, url, feeds = collection.id, collection.sharing_url, own_feeds(collection)
    known = known_episode_slugs(s, collection)
    split = splits_chapters(collection)
    playlists = link_seasons_on(collection)
    # No transaction stays open while the Source looks videos up.
    s.rollback()
    newest = newest_media_item_id(s)
    s.rollback()
    new = [item for item in source.latest_items(url, feeds=feeds) if item.slug not in known]
    if not new:
        return 0
    found = [details for details in source.item_details(new).values() if details is not None]
    if split:
        found = [with_chapters(source, details) for details in found]
    if not found:
        return 0
    listing = None
    collection = s.get(Collection, collection_id)
    if playlists and collection is not None:
        listing = list_lists(s, collection, source)
    s.rollback()

    def save(w: Session) -> int:
        collection = w.get(Collection, collection_id)
        if collection is not None and listing is not None:
            save_lists(w, collection, listing)
            note_new_lists(w, collection)
        added = add_listed_episodes(w, collection_id=collection_id, found=found)
        if collection is not None and listing is not None:
            place_in_link_seasons(w, collection)
        return added

    added = run_write_transaction(save)
    if added:
        finish_index(collection_id=collection_id, found=added, newest=newest)
    return added


def run_quick_check(s: Session, *, now: datetime | None = None, progress=None) -> QuickCheckResult:
    """Check the collections that are due. ``progress`` follows the first index of a collection that never had one,
    which lists the whole collection and can take long."""
    now = now or datetime.now(timezone.utc)
    due = _due_collections(s, now)
    found, failed, checked = 0, [], []
    for collection, source, count in due:
        _last_checked[collection.id] = now
        collection_id, title = collection.id, collection.title
        try:
            if count == 0 or not lists_own_link(collection):
                # A collection that was never indexed gets its full first index, so its numbering follows upload order.
                # One that only holds its link seasons has no newest videos of its own: its lists are read again.
                newest = newest_media_item_id(s)
                added = index_listed_collection(s, collection_id=collection_id, source=source, progress=progress)
                finish_index(collection_id=collection_id, found=added, newest=newest)
            else:
                added = _check_collection(s, collection=collection, source=source)
        except Exception as exc:
            s.rollback()
            if is_no_internet_error(exc):
                raise
            logger.warning("Could not check %s for new videos: %s", title, exc)
            failed.append(title)
            checked.append(QuickCheckedCollection(collection_id=collection_id, episodes_found=None))
            continue
        found += added
        checked.append(QuickCheckedCollection(collection_id=collection_id, episodes_found=added))
    return QuickCheckResult(checked=len(due), found=found, failed=tuple(failed), collections=tuple(checked))
