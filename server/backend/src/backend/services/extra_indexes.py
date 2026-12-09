"""The extra index: VODLoft's own number for every extra of a collection.

An extra is an episode of a Specials season, or an episode of a type other than ep, such as an auxiliary
episode, a trailer, an episode extra or a YouTube Short. The collection's extras share one count, in the
order of their episode index, so Media Servers can list them all as specials without two sharing a number.
An extra keeps its number, so its files keep their names: a new extra takes the next number, and an
episode that stops being an extra gives its number up.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Iterable, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.db.models import Season
from backend.db.models.media_item import Episode
from backend.types.season_types import SeasonType
from sources import MAIN_TAG

if TYPE_CHECKING:
    from backend.services.season_state import SeasonsState


def is_extra(season_type: Optional[str], episode_identifier: Optional[str]) -> bool:
    """Whether an episode is an extra, as the Media Server output templates tell."""
    return season_type == SeasonType.EXTRA.value or (episode_identifier or "").partition(".")[0] != MAIN_TAG


def extra_numbers(rows: Iterable[tuple[int, Optional[int], bool]]) -> dict[int, Optional[int]]:
    """The extra indexes that change, by episode id, for episodes given as (id, extra index, whether it is an extra)
    in the order of their episode index: a new extra takes the next number, and an episode that stopped being an extra
    gives its number up."""
    rows = list(rows)
    highest = max((extra_index or 0 for _id, extra_index, _extra in rows), default=0)
    changes: dict[int, Optional[int]] = {}
    for episode_id, extra_index, extra in rows:
        if extra and extra_index is None:
            highest += 1
            changes[episode_id] = highest
        elif not extra and extra_index is not None:
            changes[episode_id] = None
    return changes


def number_extras(session: Session, collection_id: int) -> None:
    """Give the collection's new extras their numbers, in the caller's write transaction."""
    rows = session.execute(
        select(Episode.id, Episode.extra_index, Episode.episode_identifier, Season.season_type)
        .join(Season, Season.id == Episode.season_id)
        .where(Episode.collection_id == collection_id)
        .order_by(Episode.index.asc(), Episode.id.asc())
    ).all()
    changes = extra_numbers((row.id, row.extra_index, is_extra(row.season_type, row.episode_identifier)) for row in rows)
    for episode_id, number in changes.items():
        session.execute(update(Episode).where(Episode.id == episode_id).values(extra_index=number))


def plan_extras(state: "SeasonsState") -> None:
    """Number the extras of the planner's copy of a collection as ``number_extras`` numbers them once it is saved, such
    as after a season became specials."""
    episodes = sorted(state.episodes.values(), key=lambda episode: (episode.index, episode.id))
    changes = extra_numbers(
        (episode.id, episode.extra_index, is_extra(state.seasons[episode.season_id].season_type, episode.episode_identifier))
        for episode in episodes if episode.season_id in state.seasons
    )
    for episode in episodes:
        if episode.id in changes:
            episode.extra_index = changes[episode.id]
