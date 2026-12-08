from __future__ import annotations

import re
from typing import Protocol, Sequence, TypeVar

from backend.types.season_types import SeasonType


class SeasonWithNameAndSlug(Protocol):
    name: str
    slug: str


SeasonT = TypeVar("SeasonT", bound=SeasonWithNameAndSlug)

_EXTRAS_NAME_PATTERN = re.compile(r"\bextras?\b", re.IGNORECASE)
_YEAR_SEASON_PATTERNS = (
    re.compile(r"(?:^|-)season-((?:19|20)\d{2})(?:-|$)", re.IGNORECASE),
    re.compile(r"(?:^|-)((?:19|20)\d{2})-season(?:-|$)", re.IGNORECASE),
)
_NUMBERED_SEASON_PATTERN = re.compile(
    r"(?:^|-)season-(\d+)(?:-season)?(?:-|$)",
    re.IGNORECASE,
)


def season_type_from_name(name: str, *, extras_season: bool) -> SeasonType:
    """A season's type from its name, on a Site that keeps extras in a season of their own (``Site.extras_season``)."""
    return (
        SeasonType.EXTRA
        if extras_season and _EXTRAS_NAME_PATTERN.search(name or "")
        else SeasonType.NORMAL
    )


def order_initial_seasons(seasons: Sequence[SeasonT]) -> list[SeasonT]:
    """Return deterministic persistent season order for a newly added collection.

    This deliberately preserves VODLoft's existing internal-index behavior:
    unstructured slugs stay first in The Daily Wire API order, while recognizable
    numbered/year slugs follow in ascending order. Semantic season numbering is
    handled separately by season_type/season_number so an Extras name can override
    a misleading numbered slug without changing the internal index.
    """
    decorated: list[tuple[tuple[int, int, int], SeasonT]] = []
    for api_position, season in enumerate(seasons):
        structured_value = _structured_season_value(season.slug)
        if structured_value is None:
            key = (0, api_position, api_position)
        else:
            key = (1, structured_value, api_position)
        decorated.append((key, season))

    decorated.sort(key=lambda item: item[0])
    return [season for _, season in decorated]


def number_initial_seasons(
    seasons: Sequence[SeasonT], *, extras_season: bool,
) -> list[tuple[SeasonT, int, SeasonType, int]]:
    """Each season of a newly added collection in its persistent order, with its index, type and number.

    Normal seasons are numbered from 1 in that order, and seasons of extras, on a Site that has them, are numbered 0.
    """
    numbered: list[tuple[SeasonT, int, SeasonType, int]] = []
    regular_season_number = 0
    for index, season in enumerate(order_initial_seasons(seasons), start=1):
        season_type = season_type_from_name(season.name, extras_season=extras_season)
        if season_type is SeasonType.NORMAL:
            regular_season_number += 1
        numbered.append((season, index, season_type, regular_season_number if season_type is SeasonType.NORMAL else 0))
    return numbered


def _structured_season_value(slug: str) -> int | None:
    for pattern in _YEAR_SEASON_PATTERNS:
        match = pattern.search(slug)
        if match:
            return int(match.group(1))

    match = _NUMBERED_SEASON_PATTERN.search(slug)
    if match:
        return int(match.group(1))

    return None
