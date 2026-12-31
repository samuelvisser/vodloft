from fastapi import APIRouter

from .service import *
from ...models.season import *
from backend.app import db_session
from backend.security.access import Area, Level
from backend.security.deps import requires

router = APIRouter(prefix="/collections/{collection_slug}/seasons", tags=["Seasons"])

@router.get("", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=list[SeasonAPIRead])
def season_list(collection_slug: str):
    """
    List all seasons for a specific collection.

    Returns a collection of all seasons associated with the specified collection slug.
    """
    with db_session() as s:
        return get_seasons_list(s, collection_slug)


@router.get("/{season_slug}", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=SeasonAPIRead)
def season_detail(collection_slug: str, season_slug: str):
    """
    Retrieve detailed information for a specific season.

    Returns complete season metadata including title, number, and associated episodes.
    """
    with db_session() as s:
        return get_season(s, collection_slug, season_slug)


