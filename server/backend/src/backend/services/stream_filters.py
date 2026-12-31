"""Which episodes a stream profile offers by its filters: the lines of a Download Profile's Which episodes that fit
streaming (``STREAM_FILTER_FIELDS``), read the same way from top to bottom.

A profile reads its episodes newest first, so each line can judge an episode as it comes: Skip and Only leave out what
they match or don't, a published line in days or between dates leaves out what is outside them, and "the latest 25"
lets through the first 25 that reach it. Only episodes a profile has media for reach the lines, so "the latest 25" are
the 25 newest it can offer.

An app may ask for an episode it once saw in a feed. That is judged by every line but "the latest …", which only means
something for the whole list.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional, Sequence

from backend.db.models import Episode
from backend.db.models.stream_profile import StreamProfileBase, StreamProfileFilter
from backend.services.episode_filters import EpisodeFilter, date_line_admits, filter_matches
from backend.types.download_profile_types import EpisodeFilterAction, EpisodeFilterField


def _leaves_out(item: EpisodeFilter, episode: Episode, now: datetime) -> bool:
    """Whether a line other than "the latest …" leaves the episode out."""
    if item.field == EpisodeFilterField.PUBLISHED:
        return not date_line_admits(item, episode, now)
    matched = filter_matches(item, episode)
    if matched is None:
        # An episode a line cannot judge, such as one whose length is not known yet, is not left out by it.
        return False
    return matched if item.action == EpisodeFilterAction.SKIP else not matched


class StreamFilterWalk:
    """The filters of one profile, judging its episodes newest first, each once."""

    def __init__(self, filters: Sequence[EpisodeFilter], *, now: Optional[datetime] = None):
        self.filters = list(filters)
        self.now = now or datetime.now(timezone.utc)
        self._passed = [0] * len(self.filters)

    def offers(self, episode: Episode) -> bool:
        """Whether the profile offers the episode, the next oldest of those it has media for."""
        for index, item in enumerate(self.filters):
            if item.field == EpisodeFilterField.PUBLISHED and item.count:
                if self._passed[index] >= item.count:
                    return False
                self._passed[index] += 1
            elif _leaves_out(item, episode, self.now):
                return False
        return True


def filters_offer_episode(filters: Iterable[EpisodeFilter], episode: Episode, *, now: Optional[datetime] = None) -> bool:
    """Whether the filters let one episode through, by every line but "the latest …"."""
    now = now or datetime.now(timezone.utc)
    return not any(
        not (item.field == EpisodeFilterField.PUBLISHED and item.count) and _leaves_out(item, episode, now)
        for item in filters
    )


def set_stream_filters(profile: StreamProfileBase, filters: Sequence[EpisodeFilter]) -> None:
    """Replace a profile's Which episodes with these filters, in this order, each with only what its kind uses."""
    pattern = (EpisodeFilterField.TITLE, EpisodeFilterField.DESCRIPTION)
    published = EpisodeFilterField.PUBLISHED
    profile.filters = [
        StreamProfileFilter(
            position=position,
            action=str(item.action),
            field=str(item.field),
            pattern=item.pattern if item.field in pattern else None,
            duration_operator=(
                str(item.duration_operator) if item.field == EpisodeFilterField.DURATION and item.duration_operator
                else None
            ),
            duration_seconds=item.duration_seconds if item.field == EpisodeFilterField.DURATION else None,
            season_slugs=list(item.season_slugs or []) if item.field == EpisodeFilterField.SEASONS else None,
            include_upcoming=bool(item.include_upcoming) if item.field == EpisodeFilterField.SEASONS else False,
            days=(item.days or None) if item.field == published else None,
            count=(item.count or None) if item.field == published else None,
            starting_from=item.starting_from if item.field == published else None,
            until=item.until if item.field == published else None,
        )
        for position, item in enumerate(filters)
    ]


def add_upcoming_stream_season(profile: StreamProfileBase, slug: str) -> None:
    """A new season of its collection joins every seasons line of the profile that includes upcoming seasons."""
    for item in profile.filters:
        if item.field == EpisodeFilterField.SEASONS and item.include_upcoming and slug not in (item.season_slugs or []):
            item.season_slugs = [*(item.season_slugs or []), slug]
