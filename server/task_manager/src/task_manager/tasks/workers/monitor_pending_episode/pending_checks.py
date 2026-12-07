"""Following upcoming and live episodes until they are published.

One sweep runs every couple of minutes and looks up the episodes that are due.
Every Source follows the same rhythm, which each Site can change:

- An upcoming episode is looked up every hour, and often from 15 minutes before
  it is due to start until it goes live. One that is more than an hour late is
  back to every hour, because some channels keep a stream waiting for days.
- A live episode, and one the site is still processing, is looked up every few minutes.
- Once it is published it is downloaded like any other episode, and the metadata
  refresh follows it from then on.

Episodes of Sources with ``Feature.PENDING_CHECKS`` are looked up together, per
Source, through ``Source.check_pending``. In a date-based collection a published
one moves to the date it was actually published, and on a Site with episode
numbers of its own it takes the number the Site gave it. One the Source no longer
has, such as a cancelled stream, is marked removed from its Source, like any video
its Source no longer has. Without files it is still looked up for a few hours in
case it comes back, and then deleted. On a Site that gives an episode another slug
once it is out (``Site.renames_pending``), its collection is listed first, which
finds it again under its new slug when it is clearly the same episode. A lookup
that fails for another reason is just tried again later.

Nothing is stored per episode: the sweep remembers when it last looked each one
up, so after a restart every one of them is looked up once.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, replace as dataclass_replace
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.datetime_types import utc_datetime
from backend.db.core import run_write_transaction
from backend.db.models import Collection, Episode
from backend.services.removed_downloads import back_at_source, left_source
from backend.services.sites import collection_site
from backend.services.source_options import ytdlp_call_options
from backend.services.pending_episodes import (
    PendingMinutes, checks_pending, site_follows_pending, site_pending_minutes,
)
from backend.types.episode_types import PENDING_EPISODE_PUBLISH_STATUSES, EpisodePublishStatus
from sources import ItemRef, ItemRefresh, VideoDetails, all_sources, get_source
from ...helpers.episodes.events import queue_episode_status_events
from ...helpers.episodes.trusted_publication_timing import track_monitor_publication_timing
from backend.services.episode_numbering import Numbering
from ...helpers.episodes.identifier_reconciliation import reconcile_episode_identifier
from ...helpers.listed_collections import index_listed_collection
from ...helpers.locked_media import open_up
from ...helpers.refreshed_metadata import apply_refreshed_details, take_site_number

logger = logging.getLogger(__name__)

SOON = timedelta(minutes=15)
LATE = timedelta(hours=1)

_PENDING = [status.value for status in PENDING_EPISODE_PUBLISH_STATUSES]
_WHILE_LIVE = {
    EpisodePublishStatus.LIVE.value,
    EpisodePublishStatus.SOURCE_PROCESSING.value,
    EpisodePublishStatus.PUBLISHED_PRELIMINARY.value,
}
_last_checked: dict[int, datetime] = {}
# The startup check can still run when the first scheduled one starts. Both would
# look every pending episode up after a restart, so the later one skips instead.
_checking = threading.Lock()


@dataclass(frozen=True)
class Rhythm:
    """How often a Site's pending episodes are looked up."""

    upcoming: timedelta
    starting: timedelta
    live: timedelta

    @classmethod
    def of(cls, minutes: PendingMinutes) -> Rhythm:
        return cls(timedelta(minutes=minutes.upcoming), timedelta(minutes=minutes.starting), timedelta(minutes=minutes.live))


def interval(status: str, starts: Optional[datetime], now: datetime, rhythm: Rhythm) -> timedelta:
    """How long an episode waits between lookups."""
    if status in _WHILE_LIVE:
        return rhythm.live
    if status in {EpisodePublishStatus.SCHEDULED.value, EpisodePublishStatus.DELAYED.value}:
        # Without a known start, it may start any moment.
        if starts is None or starts - SOON <= now <= starts + LATE:
            return rhythm.starting
    return rhythm.upcoming


def is_due(
    status: str, starts: Optional[datetime], last: Optional[datetime], now: datetime, rhythm: Rhythm,
) -> bool:
    """Due after its interval, and also right when an upcoming episode is about to start."""
    if last is None:
        return True
    if starts is not None and last < starts - SOON <= now:
        return True
    return now - last >= interval(status, starts, now, rhythm)


@dataclass(frozen=True)
class _Pending:
    id: int
    source_key: str
    collection_id: int
    ref: ItemRef
    renames: bool
    """Its Site gives it another slug once it is out (``Site.renames_pending``)."""


@dataclass
class PendingCheckResult:
    checked: int = 0
    changed: int = 0
    published: int = 0
    gone: int = 0
    recovered: int = 0
    deleted: int = 0
    failed: int = 0
    skipped: bool = False

    def summary(self) -> str:
        if self.skipped:
            return "Skipped: another check of upcoming and live episodes was still running"
        if not self.checked:
            return "No upcoming or live episode is due for a check"
        text = f"Checked {self.checked} upcoming or live episodes: {self.changed} changed status, {self.published} published"
        if self.gone:
            text += f", {self.gone} no longer at the Source"
        if self.recovered:
            text += f", {self.recovered} back"
        if self.deleted:
            text += f", {self.deleted} deleted"
        if self.failed:
            text += f", {self.failed} could not be checked"
        return text

    def as_data(self) -> dict:
        return vars(self)


def _due(s: Session, now: datetime) -> list[_Pending]:
    checked = [source.id for source in all_sources() if checks_pending(source)]
    rows = s.execute(
        select(Episode.id, Episode.publish_status, Episode.scheduled_date, Collection.site_key)
        .join(Collection, Episode.collection_id == Collection.id)
        .where(Episode.source_key.in_(checked), Episode.publish_status.in_(_PENDING))
        .order_by(Episode.id)
    ).all()
    # A Site with upcoming and live videos off is not followed.
    rows = [row for row in rows if site_follows_pending(row[-1])]
    followed = {row[0] for row in rows}
    # A published or deleted episode is no longer followed.
    for episode_id in set(_last_checked) - followed:
        del _last_checked[episode_id]
    due = []
    for episode_id, status, scheduled, site_key in rows:
        starts = utc_datetime(scheduled) if scheduled is not None else None
        if is_due(status, starts, _last_checked.get(episode_id), now, Rhythm.of(site_pending_minutes(site_key))):
            due.append(_pending(s.get(Episode, episode_id)))
    return due


def _pending(episode: Episode) -> _Pending:
    collection = episode.collection
    ref = ItemRef(
        episode.source_slug, episode.sharing_url, membership=collection.membership_level,
        live_ended_at=episode.safe_live_ended, season_name=episode.season.name if episode.season else None,
    )
    return _Pending(episode.id, episode.source_key, collection.id, ref, collection_site(collection).renames_pending)


def _check(source_key: str, refs: list[ItemRef]) -> ItemRefresh | None:
    try:
        # The episodes of several collections are checked together, so only the Source's own options apply.
        source = get_source(source_key)
        with ytdlp_call_options(source):
            return source.check_pending(refs)
    except Exception:
        logger.warning("Could not check %d upcoming or live episodes", len(refs), exc_info=True)
        return None


def _move_to_published_date(s: Session, episode: Episode, details: VideoDetails, old_status: str) -> None:
    """An upcoming video often starts later than planned; it keeps the date it was published."""
    if details.published_at is None:
        return
    episode.published_date = details.published_at
    if take_site_number(s, episode, details, previous_publish_status=old_status):
        return
    numbering = Numbering.of_stored(
        get_source(episode.source_key), episode.episode_identifier, episode.source_number, details.published_at,
    )
    reconcile_episode_identifier(s, episode, numbering)


def _apply(s: Session, episode: Episode, details: VideoDetails, result: PendingCheckResult, now: datetime) -> None:
    old_status = episode.publish_status
    new_status = details.publish_status
    apply_refreshed_details(episode, details, now=now)
    if back_at_source(episode):
        result.recovered += 1
    if details.scheduled_at is not None:
        episode.scheduled_date = details.scheduled_at
    if new_status is EpisodePublishStatus.LIVE and episode.went_live_date is None:
        episode.went_live_date = now
    if new_status in PENDING_EPISODE_PUBLISH_STATUSES:
        episode.publish_status = new_status.value
        take_site_number(s, episode, details, previous_publish_status=old_status)
    else:
        _move_to_published_date(s, episode, details, old_status)
        episode.publish_status = new_status.value
        episode.drm_protected = details.drm_protected
        # The metadata refresh follows it from now on.
        episode.metadata_is_final = False
        result.published += 1
    if old_status != new_status.value:
        result.changed += 1
        track_monitor_publication_timing(episode, old_status=old_status, new_status=new_status, observed_at=now)
        queue_episode_status_events(
            s, episode=episode, collection=episode.collection, old_status=old_status, new_status=new_status,
            was_created=False,
        )


def _gone(s: Session, episode: Episode, result: PendingCheckResult, now: datetime) -> None:
    if not episode.removed_from_source:
        result.gone += 1
    if left_source(s, episode, now=now):
        result.deleted += 1


def run_pending_checks(s: Session, *, now: Optional[datetime] = None) -> PendingCheckResult:
    if not _checking.acquire(blocking=False):
        return PendingCheckResult(skipped=True)
    try:
        return _run_checks(s, now)
    finally:
        _checking.release()


def _run_checks(s: Session, now: Optional[datetime]) -> PendingCheckResult:
    now = utc_datetime(now or datetime.now(timezone.utc))
    due = _due(s, now)
    # No transaction stays open while the Sources look episodes up.
    s.rollback()
    answers = {
        source_key: _check(source_key, [item.ref for item in due if item.source_key == source_key])
        for source_key in dict.fromkeys(item.source_key for item in due)
    }
    # By episode, what its Source said and the slug it said it about.
    told = {item.id: (answers[item.source_key], item.ref.slug) for item in due}
    told |= _renamed(s, due, answers)

    result = PendingCheckResult()
    for item in due:
        _last_checked[item.id] = now
        result.checked += 1
        answer, slug = told[item.id]
        stored = run_write_transaction(lambda w, item=item, answer=answer, slug=slug: _store(w, item.id, slug, answer, now))
        for name in ("changed", "published", "gone", "recovered", "deleted", "failed"):
            setattr(result, name, getattr(result, name) + getattr(stored, name))
    return result


def _renamed(
    s: Session, due: list[_Pending], answers: dict[str, ItemRefresh | None],
) -> dict[int, tuple[ItemRefresh | None, str]]:
    """What the Source says about the episodes it no longer has under their slug, on a Site that gives an upcoming
    or live episode another slug once it is out: their collections are listed, which gives such an episode its new
    slug when it is clearly the same episode, and those are looked up again under it."""
    gone = [
        item for item in due
        if item.renames and (answer := answers[item.source_key]) is not None and item.ref.slug in answer.removed
    ]
    for collection_id, source_key in dict.fromkeys((item.collection_id, item.source_key) for item in gone):
        try:
            index_listed_collection(s, collection_id=collection_id, source=get_source(source_key))
        except Exception:
            s.rollback()
            logger.warning("Could not list collection %s for a renamed episode", collection_id, exc_info=True)
    renamed = {}
    for item in gone:
        slug = s.scalar(select(Episode.source_slug).where(Episode.id == item.id))
        if slug is not None and slug != item.ref.slug:
            renamed[item.id] = dataclass_replace(item.ref, slug=slug)
    s.rollback()
    told: dict[int, tuple[ItemRefresh | None, str]] = {}
    for source_key in dict.fromkeys(item.source_key for item in gone if item.id in renamed):
        refs = [renamed[item.id] for item in gone if item.id in renamed and item.source_key == source_key]
        answer = _check(source_key, refs)
        told |= {item.id: (answer, renamed[item.id].slug) for item in gone if item.id in renamed and item.source_key == source_key}
    return told


def _store(s: Session, episode_id: int, slug: str, answer: ItemRefresh | None, now: datetime) -> PendingCheckResult:
    """Store what the Source said about one pending episode. Returns what changed, to add to the sweep's result."""
    result = PendingCheckResult()
    episode = s.get(Episode, episode_id)
    if episode is None:
        return result
    if answer is not None and slug in answer.removed:
        _gone(s, episode, result, now)
    elif answer is not None and (details := answer.details.get(slug)) is not None:
        _apply(s, episode, details, result, now)
        if slug in answer.open:
            # Anyone may watch it now. It has no downloads yet that a lock stopped.
            open_up(s, episode)
    else:
        result.failed += 1
    return result
