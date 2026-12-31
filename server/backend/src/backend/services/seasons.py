from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import Season
from backend.services.episode_filters import add_upcoming_season
from backend.services.stream_filters import add_upcoming_stream_season
from backend.types.season_types import SeasonOrigin, SeasonType
from backend.types.collection_contracts import collection_contract
from backend.utils.season_ordering import season_type_from_name
from task_manager.events.transactional import queue_event


def collection_indexed(s: Session, collection_id: int) -> bool:
    """Whether a search for the collection's episodes ever finished, the first index or a later check when that one
    failed. The seasons the first one found are the collection's from the start, and only a season found after it
    is a new one."""
    from backend.db.models import Collection

    return s.scalar(select(Collection.first_indexed_at).where(Collection.id == collection_id)) is not None


def create_season_record(
    s: Session,
    *,
    collection_id: int,
    index: int,
    slug: str,
    name: str,
    origin: SeasonOrigin,
    update_collection_profiles: bool = False,
    season_number: int | None = None,
    season_type: SeasonType | None = None,
) -> Season:
    """Create one persistent season without depending on an API request model.

    Without ``season_type`` its name decides whether it is specials (``season_type_from_name``). Without
    ``season_number`` a normal season is numbered after the collection's last one; specials are numbered 0.
    """
    from backend.db.models import Collection
    from backend.services.sites import collection_specials_names

    collection = s.get(Collection, collection_id)
    if season_type is None:
        season_type = season_type_from_name(
            name, specials_names=collection_specials_names(collection) if collection is not None else None,
        )
    if season_type is SeasonType.EXTRA:
        season_number = 0
    elif season_number is None:
        season_number = max(
            (
                existing.season_number
                for existing in s.query(Season).filter(Season.collection_id == collection_id)
                if existing.season_type == SeasonType.NORMAL.value
            ),
            default=0,
        ) + 1

    season = Season(
        collection_id=collection_id,
        index=index,
        slug=slug,
        name=name,
        season_type=season_type.value,
        season_number=season_number,
        origin=origin.value,
    )
    s.add(season)
    s.flush()

    # A season the first index finds is there from the start, so a profile's upcoming seasons don't take it: a Download
    # Profile set up as the collection was added downloads what its preview said it would.
    if (
        update_collection_profiles and collection_contract(season.collection.type).downloads_by_season
        and collection_indexed(s, collection_id)
    ):
        for profile in season.collection.download_profiles:
            add_upcoming_season(profile, season.slug)
        # Only a stream profile of this one collection filters by its seasons.
        for stream_profile in season.collection.stream_profiles:
            add_upcoming_stream_season(stream_profile, season.slug)
        s.flush()

    queue_event(
        s,
        "season.added",
        {
            "resource_id": season.id,
            "id": season.id,
            "slug": season.slug,
            "collection_id": season.collection_id,
        },
    )
    return season
