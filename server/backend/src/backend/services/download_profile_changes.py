"""What a change does to what each Download Profile of a collection downloads.

A preview asks each Download Profile's own filters about the collection twice: as it is, and as the change leaves it,
with its episodes in their new seasons or with their new numbers, and the new videos that join it. What the filters
want only afterwards is what the profile downloads after saving; downloads they leave out afterwards are no longer
wanted, and those its cleanup then deletes are deleted. A profile that is switched off downloads and deletes nothing,
so it changes nothing either.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import Collection, DownloadProfile
from backend.db.models.media_download import EpisodeMediaDownload
from backend.services.change_preview import DownloadProfileChange
from backend.services.episode_filters import (
    EpisodeSelection, collection_episodes, evaluate, filter_leaving_out, newest_first, retention_downloads,
    retention_removes,
)
from backend.types.download_profile_types import EpIdType, EpisodeFilterField, MediaDownloadArtifactStatus
from sources import VideoDetails

_ON_DISK = (MediaDownloadArtifactStatus.AVAILABLE.value, MediaDownloadArtifactStatus.CORRUPTED.value)


class AsPlanned:
    """An episode as the change leaves it, such as in another season, for the filters to judge without changing it.
    With another ``id``, it is a second episode of the same video, such as its copy in another season."""

    def __init__(self, episode, **changed: Any):
        self._episode = episode
        self.__dict__.update(changed)

    def __getattr__(self, name):
        return getattr(self._episode, name)


@dataclass
class NewVideo:
    """A video that joins the collection, as the episode it becomes: what the filters read of an episode, from what its
    Source says about it. Its id is the planner's, below zero, as it has none yet."""

    id: int
    collection: Collection
    season: Any
    source_key: str
    title: str
    description: Optional[str]
    duration: float
    published_date: Optional[datetime]
    publish_status: str
    episode_identifier: str
    drm_protected: bool
    access: Optional[str]
    access_refused_at: Optional[datetime]
    went_live_date: Optional[datetime] = None
    unplayable_formats: bool = False
    removed_from_source: bool = False
    left_collection: bool = False
    removed_by_retention: bool = False

    @classmethod
    def of(cls, episode_id: int, collection: Collection, season, source_key: str, title: str, details: VideoDetails):
        """The video as the episode the collection's next look at its lists makes of it, in ``season``."""
        # Only the type of its identifier matters to the filters; its number is the one it gets when it is saved.
        tag = EpIdType.EP_EXTRA.value if details.extra_number is not None else details.tag
        return cls(
            id=episode_id, collection=collection, season=season, source_key=source_key, title=title,
            description=details.description, duration=details.duration or 0.0, published_date=details.published_at,
            publish_status=details.publish_status.value, episode_identifier=f"{tag}.new",
            drm_protected=details.drm_protected, access=details.access,
            access_refused_at=datetime.now(timezone.utc) if details.access_refused and details.access else None,
        )


class _WithUpcoming:
    """A filter as it reads once the change made new seasons: a seasons filter that includes upcoming seasons takes
    them, as it does when they are saved."""

    def __init__(self, item, slugs: Sequence[str]):
        self._item = item
        self.season_slugs = [*(item.season_slugs or []), *(slug for slug in slugs if slug not in (item.season_slugs or []))]

    def __getattr__(self, name):
        return getattr(self._item, name)


def _filters(profile: DownloadProfile, new_seasons: Sequence[str]) -> list:
    return [
        _WithUpcoming(item, new_seasons) if item.field == EpisodeFilterField.SEASONS and item.include_upcoming and new_seasons
        else item
        for item in profile.filters
    ]


def download_profile_changes(
        s: Session, collection: Collection, after: Iterable, *, new_seasons: Sequence[str] = (),
) -> list[DownloadProfileChange]:
    """What each Download Profile of the collection that is switched on does differently once the collection holds
    ``after``: its episodes as the change leaves them, and the new videos that join it. ``new_seasons`` are the slugs
    of the seasons the change makes. Reading only."""
    profiles = list(s.scalars(select(DownloadProfile).where(
        DownloadProfile.collection_id == collection.id, DownloadProfile.enable_profile.is_(True),
    )))
    if not profiles:
        return []
    before = collection_episodes(s, collection.id)
    after = newest_first(after)
    changes = []
    for profile in profiles:
        downloads = retention_downloads(s, profile)
        selection = EpisodeSelection.of_profile(profile)
        wanted_before, out_before, removed_before = _judge(s, profile, selection, before, downloads)
        wanted_after, out_after, removed_after = _judge(
            s, profile, EpisodeSelection(selection.collection, selection.download_with_countdown, _filters(profile, new_seasons)),
            after, downloads,
        )
        removed = removed_after - removed_before
        change = DownloadProfileChange(
            name=profile.local_media_profile.name,
            removed=len(removed),
            removed_titles=_titles([download for download in downloads if download.id in removed]),
            no_longer_wanted=len(out_after - out_before - removed),
            newly_wanted=len(wanted_after - wanted_before - {download.media_item_id for download in downloads}),
        )
        if change.removed or change.no_longer_wanted or change.newly_wanted:
            changes.append(change)
    return changes


def _titles(downloads: list[EpisodeMediaDownload]) -> list[str]:
    """The titles of the downloads' episodes, newest first."""
    earliest = datetime.min.replace(tzinfo=timezone.utc)

    def published(download: EpisodeMediaDownload) -> datetime:
        when = download.media.published_date
        if when is None:
            return earliest
        return when if when.tzinfo else when.replace(tzinfo=timezone.utc)

    return [download.media.title for download in sorted(downloads, key=published, reverse=True)]


def _judge(
        s: Session, profile: DownloadProfile, selection: EpisodeSelection, episodes: list,
        downloads: list[EpisodeMediaDownload],
) -> tuple[set[int], set[int], set[int]]:
    """The episodes the profile wants, its downloads on disk that its filters leave out, and the downloads on disk
    that its cleanup deletes, manual ones included when it includes them."""
    evaluation = evaluate(s, selection, episodes=episodes)
    on_disk = [download for download in downloads if download.artifact_status in _ON_DISK]
    out = {
        download.id for download in on_disk
        if download.download_profile_id == profile.id and filter_leaving_out(evaluation, download) is not None
    }
    removed = {
        download.id for download in on_disk
        if retention_removes(evaluation, download, delete_older_episodes=profile.delete_older_episodes)
    }
    return {episode.id for episode in evaluation.wanted}, out, removed
