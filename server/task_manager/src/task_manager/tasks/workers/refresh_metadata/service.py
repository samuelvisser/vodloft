"""The metadata refresh sweep, which follows every published item while its metadata settles.

A creator can change a video's title, description or thumbnail after publishing
it. While an episode or single video's metadata is not final, the sweep looks it
up again each time one of its Site's intervals passes, counted from publication.
After the last interval it is final.

Every item remembers when it was last looked up (``metadata_refreshed_at``), by
the sweep, Refresh now or any other check, and it is due when one of its intervals
passed since then. A restart therefore changes nothing. A lookup that fails is
tried again a couple of times within the sweep, and otherwise waits for the item's
next interval; after a restart it is tried once more.

Items of a Source with ``Feature.METADATA_REFRESH`` are looked up per Source in
one go, so the yt-dlp Source can ask the YouTube API for 50 videos at a time. An
episode its Source says is upcoming or live again goes back to the pending checks,
and on a Site with episode numbers of its own an episode takes the number the Site
gives it now.

An episode the Source no longer has is marked removed from it when it has files,
and deleted when it has none.

Refresh now, for one episode or a whole collection, looks an episode up the same
way right away.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from backend.db.datetime_types import utc_datetime
from backend.db.core import run_write_transaction
from backend.db.models import Collection, Episode, Site, Video
from backend.services.creator_tiers import keep_tiers, unknown_tiers
from backend.services.media_access import lock_refused
from backend.services.metadata_rewrite import MetadataRewriteCounts
from backend.services.removed_downloads import back_at_source, left_source
from backend.services.sites import episode_site_key
from backend.services.metadata_refresh import (
    refresh_watch_expired,
    site_refresh_offsets,
    sweeps_metadata,
)
from backend.types.episode_types import PENDING_EPISODE_PUBLISH_STATUSES, EpisodePublishStatus
from backend.utils.episode_publication_timing import best_effort_published_date
from backend.services.source_options import ytdlp_call_options
from sources import Feature, ItemRef, VideoDetails, all_sources, get_source
from task_manager.tasks.media_download_operations import dispatch_queued_media_download_operations
from ...helpers.locked_media import open_up
from ...helpers.metadata_files import write_media_files
from ...helpers.episodes.events import queue_episode_status_events
from ...helpers.refreshed_metadata import (
    RefreshedChange,
    apply_refreshed_details,
    check_upgrades_after_refresh,
    take_site_number,
)

logger = logging.getLogger(__name__)

_ATTEMPTS = 3
# When each item's lookup last failed, so it waits for its next interval instead of being tried every sweep.
_failed: dict[tuple[type, int], datetime] = {}
# The startup sweep can still run when the first scheduled one starts. Both would
# look every unfinished item up after a restart, so the later one skips instead.
_sweeping = threading.Lock()


@dataclass
class SiteCounts:
    checked: int = 0
    updated: int = 0
    removed: int = 0
    failed: int = 0
    finished: int = 0


@dataclass(frozen=True)
class SweepResult:
    sites: dict[str, SiteCounts] = field(default_factory=dict)

    skipped: bool = False
    files: Optional[MetadataRewriteCounts] = None
    """What Refresh info wrote into the files, when it was asked to."""
    changes: Optional[tuple[RefreshedChange, ...]] = None
    """What Refresh info changed about its episode, so its outcome can say so."""

    def summary(self) -> str:
        if self.skipped:
            return "Skipped: another metadata refresh was still running"
        checked = {name: counts for name, counts in self.sites.items() if counts.checked}
        files = f"; {self.files.summary('files')}" if self.files is not None else ""
        if not checked:
            return ("No metadata refresh is due" + files) if self.files is None else self.files.summary("Files")
        parts = []
        for name, counts in sorted(checked.items()):
            text = f"{name}: looked up {counts.checked}, {counts.updated} changed"
            if counts.removed:
                text += f", {counts.removed} no longer at the Source"
            if counts.failed:
                text += f", {counts.failed} could not be looked up"
            parts.append(text)
        return "; ".join(parts) + files

    def as_data(self) -> dict:
        sites = list(self.sites.values())
        return {
            # Across every Site, so a task log can tell a sweep that changed something from one that did not.
            "checked": sum(counts.checked for counts in sites),
            "updated": sum(counts.updated for counts in sites),
            "removed": sum(counts.removed for counts in sites),
            "failed": sum(counts.failed for counts in sites),
            "sites": {name: vars(counts) for name, counts in self.sites.items()},
            # Flat, so the counts of a collection's Refresh info add up over its episodes.
            **(self.files.as_data() if self.files is not None else {}),
            **(self._changes_data() if self.changes is not None else {}),
        }

    def _changes_data(self) -> dict:
        changes = self.changes or ()
        return {
            "changes": [change.as_data() for change in changes],
            # Apart from "failed", which a collection's Refresh info adds to the count of its episodes' failed tasks.
            "not_looked_up": sum(counts.failed for counts in self.sites.values()),
            # One per kind of change, which add up to how many episodes of a collection each kind changed.
            **{f"changed_{what}": 1 for what in dict.fromkeys(change.what for change in changes)},
        }


@dataclass(frozen=True)
class _Watched:
    model: type[Episode] | type[Video]
    id: int
    source_key: str
    site_name: str
    ref: ItemRef
    published: Optional[datetime]
    offsets: tuple[int, ...]
    looked_up: Optional[datetime]

    @property
    def key(self) -> tuple[type, int]:
        return self.model, self.id

    def due(self, now: datetime) -> bool:
        """Whether one of the item's intervals passed since it was last looked up, or its lookup last failed."""
        published = utc_datetime(self.published)
        passed = [published + timedelta(seconds=offset) for offset in self.offsets]
        passed = [point for point in passed if point <= now]
        if not passed:
            return False
        tried = [utc_datetime(at) for at in (self.looked_up, _failed.get(self.key)) if at is not None]
        return not tried or max(tried) < max(passed)


def _site_name(site: Optional[Site]) -> str:
    return site.name if site is not None else "Other sites"


def _watched_episode(episode: Episode) -> _Watched:
    # Each episode follows its own Site, which in a collection of links from several Sites is not the collection's.
    site_key = episode_site_key(episode)
    site = episode.site if site_key == episode.site_key else object_session(episode).get(Site, site_key)
    collection = episode.collection
    live = get_source(episode.source_key).has(Feature.LIVE_EPISODES)
    ref = ItemRef(
        episode.video_slug, episode.sharing_url, membership=collection.membership_level,
        live_ended_at=episode.safe_live_ended if live else None,
        season_name=episode.season.name if episode.season is not None else None,
        locked=_locked(episode),
    )
    return _Watched(
        Episode, episode.id, episode.source_key, _site_name(site), ref, best_effort_published_date(episode),
        site_refresh_offsets(site_key), episode.metadata_refreshed_at,
    )


def _watched(s: Session, source_keys: list[str]) -> Iterator[_Watched]:
    episodes = s.scalars(
        select(Episode).join(Collection, Collection.id == Episode.collection_id).where(
            Episode.metadata_is_final.is_(False),
            Episode.publish_status == EpisodePublishStatus.PUBLISHED_FINAL.value,
            Episode.source_key.in_(source_keys),
        ).order_by(Episode.id)
    )
    for episode in episodes:
        yield _watched_episode(episode)
    videos = s.scalars(
        select(Video).where(Video.metadata_is_final.is_(False), Video.source_key.in_(source_keys)).order_by(Video.id)
    )
    for video in videos:
        yield _Watched(
            Video, video.id, video.source_key, _site_name(video.site),
            ItemRef(video.slug, video.sharing_url, locked=_locked(video)),
            video.published_at, site_refresh_offsets(video.site_key), video.metadata_refreshed_at,
        )


def _locked(media) -> bool:
    return media.access is not None or media.access_refused_at is not None


@dataclass
class _Answers:
    details: dict[str, VideoDetails] = field(default_factory=dict)
    removed: set[str] = field(default_factory=set)
    refused: dict[str, str] = field(default_factory=dict)
    open: set[str] = field(default_factory=set)


def _look_up(source_key: str, refs: list[ItemRef]) -> _Answers:
    """What the Source says about these items, asking again a couple of times for the ones it could not answer."""
    source = get_source(source_key)
    # The items of several collections are asked about together, so only the Source's own options apply.
    with ytdlp_call_options(source):
        return _ask(source, refs)


def _ask(source, refs: list[ItemRef]) -> _Answers:
    answers = _Answers()
    pending = list({ref.slug: ref for ref in refs}.values())
    for attempt in range(_ATTEMPTS):
        try:
            refresh = source.refresh_metadata(pending)
        except Exception:
            logger.warning("%s could not refresh %d items (attempt %d)", source.name, len(pending), attempt + 1, exc_info=True)
        else:
            answers.details.update(refresh.details)
            answers.removed.update(refresh.removed)
            answers.refused.update(refresh.refused)
            answers.open.update(refresh.open)
        pending = [
            ref for ref in pending
            if ref.slug not in answers.details and ref.slug not in answers.removed and ref.slug not in answers.refused
        ]
        if not pending:
            break
    return answers


def _refresh(
        s: Session, due: list[_Watched], now: datetime, *, update_files: bool = True,
) -> tuple[dict[str, SiteCounts], list[RefreshedChange]]:
    """Look the items up and store what their Sources say. Returns the counts per Site, and what changed."""
    # No transaction stays open while the Sources look items up.
    s.rollback()
    answers: dict[str, _Answers] = {}
    for source_key in dict.fromkeys(item.source_key for item in due):
        answers[source_key] = _look_up(source_key, [item.ref for item in due if item.source_key == source_key])
    # What the creators call the tiers the items need, for tiers VODLoft does not know the names of yet.
    tiers = [
        learned for source_key, answer in answers.items()
        for learned in unknown_tiers(s, get_source(source_key), [
            (item.ref.url, _told_access(answer, item.ref.slug)) for item in due if item.source_key == source_key
        ])
    ]
    if tiers:
        run_write_transaction(lambda w: [keep_tiers(w, site_key, site_tiers) for site_key, site_tiers in tiers])

    sites: dict[str, SiteCounts] = {}
    changes: list[RefreshedChange] = []
    for item in due:
        counts = sites.setdefault(item.site_name, SiteCounts())
        counts.checked += 1
        failed = counts.failed
        stored, changed = run_write_transaction(
            lambda w, item=item: _store(w, item, answers[item.source_key], now, update_files=update_files),
        )
        changes += changed
        for name in ("updated", "removed", "failed", "finished"):
            setattr(counts, name, getattr(counts, name) + getattr(stored, name))
        if counts.failed > failed:
            _failed[item.key] = now
        else:
            _failed.pop(item.key, None)
    return sites, changes


def _told_access(answer: _Answers, slug: str) -> str | None:
    """The access the Source said an item needs."""
    details = answer.details.get(slug)
    return details.access if details is not None else answer.refused.get(slug)


def _store(
        w: Session, item: _Watched, answer: _Answers, now: datetime, *, update_files: bool,
) -> tuple[SiteCounts, list[RefreshedChange]]:
    """Store what the Source said about one item. Returns the counts to add to its Site's, and what changed. With
    ``update_files``, what changed goes into the item's downloaded files too."""
    counts = SiteCounts()
    changes: list[RefreshedChange] = []
    row = w.get(item.model, item.id)
    if row is None or row.metadata_is_final:
        return counts, changes
    if item.ref.slug in answer.removed:
        row.metadata_refreshed_at = now
        if not row.removed_from_source:
            counts.removed += 1
            changes.append(RefreshedChange("removed"))
        if isinstance(row, Episode):
            if left_source(w, row, now=now):
                return counts, [RefreshedChange("deleted")]
        else:
            row.removed_from_source = True
    elif (details := answer.details.get(item.ref.slug)) is not None or item.ref.slug in answer.refused:
        if isinstance(row, Episode):
            returned = back_at_source(row)
        else:
            returned, row.removed_from_source = row.removed_from_source, False
        if returned:
            changes.append(RefreshedChange("returned"))
        row.metadata_refreshed_at = now
        # A part of a split video keeps its chapter's title and length.
        if details is not None and not (isinstance(row, Episode) and row.part_of is not None):
            changed = apply_refreshed_details(row, details, now=now, update_files=update_files)
            counts.updated += bool(changed)
            changes += changed
            if isinstance(row, Episode):
                if details.publish_status in PENDING_EPISODE_PUBLISH_STATUSES:
                    _pending_again(w, row, details)
                    changes.append(RefreshedChange("publish_status", after=details.publish_status.value))
                    return counts, changes
                number = row.site_number
                take_site_number(w, row, details)
                if row.site_number != number:
                    changes.append(RefreshedChange("site_number", number, row.site_number))
                check_upgrades_after_refresh(w, row)
        if (access := answer.refused.get(item.ref.slug)) is not None and row.access_refused_at is None:
            lock_refused(row, access, now=now)
            changes.append(RefreshedChange("locked"))
        if item.ref.slug in answer.open and open_up(w, row):
            dispatch_queued_media_download_operations(w)
    else:
        counts.failed += 1
    if refresh_watch_expired(item.published, item.offsets, now=now):
        row.metadata_is_final = True
        counts.finished += 1
    return counts, changes


def _pending_again(w: Session, episode: Episode, details: VideoDetails) -> None:
    """The Source says the published episode is upcoming or live again: the pending checks follow it from here."""
    old_status = episode.publish_status
    episode.publish_status = details.publish_status.value
    episode.metadata_is_final = False
    queue_episode_status_events(
        w, episode=episode, collection=episode.collection, old_status=old_status, new_status=details.publish_status,
        was_created=False,
    )


def run_metadata_refresh(s: Session, *, now: Optional[datetime] = None) -> SweepResult:
    if not _sweeping.acquire(blocking=False):
        return SweepResult(skipped=True)
    try:
        return _sweep(s, now)
    finally:
        _sweeping.release()


def _sweep(s: Session, now: Optional[datetime]) -> SweepResult:
    now = utc_datetime(now or datetime.now(timezone.utc))
    source_keys = [source.id for source in all_sources() if sweeps_metadata(source.id)]
    due: list[_Watched] = []
    finished: list[_Watched] = []
    for item in _watched(s, source_keys):
        if not item.offsets or item.published is None:
            # The Site's refresh is off, or there is no publication to count from.
            finished.append(item)
        elif item.due(now):
            due.append(item)
        elif refresh_watch_expired(item.published, item.offsets, now=now):
            finished.append(item)

    sites, _ = _refresh(s, due, now)

    def finish(w: Session) -> list[str]:
        """The Site of each item whose watch ended."""
        names = []
        for item in finished:
            row = w.get(item.model, item.id)
            if row is not None:
                row.metadata_is_final = True
                names.append(item.site_name)
        return names

    if finished:
        for name in run_write_transaction(finish):
            sites.setdefault(name, SiteCounts()).finished += 1
    return SweepResult(sites)


def refresh_episode_now(
        s: Session, episode_id: int, *, write_files: bool = False, local_media_profile_id: Optional[int] = None,
        now: Optional[datetime] = None,
) -> SweepResult:
    """Look one published episode up again right away, as Refresh info asks.

    Its metadata is no longer final, so the sweep follows it again for as long as
    its Site's schedule says. An episode its daily catalogue refresh keeps up to date is not looked up. With
    ``write_files``, its downloaded files of every Local Media Profile, or only of
    ``local_media_profile_id``, then get what VODLoft knows now, and lose what their profile no longer asks for, also
    when the Source could not be asked. Without, its files stay as they are.
    """
    now = utc_datetime(now or datetime.now(timezone.utc))

    def follow_again(w: Session) -> _Watched | None:
        episode = w.get(Episode, episode_id)
        if episode is None or episode.publish_status != EpisodePublishStatus.PUBLISHED_FINAL.value:
            return None
        if not sweeps_metadata(episode.source_key):
            # Its daily catalogue refresh keeps it up to date: only its files are.
            return None
        episode.metadata_is_final = False
        return _watched_episode(episode)

    item = run_write_transaction(follow_again)
    sites, changes = _refresh(s, [item], now, update_files=False) if item is not None else ({}, [])
    files = write_media_files([episode_id], local_media_profile_id=local_media_profile_id) if write_files else None
    return SweepResult(sites, files=files, changes=tuple(changes))
