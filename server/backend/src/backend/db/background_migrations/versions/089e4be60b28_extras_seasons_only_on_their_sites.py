"""Make the Extras seasons of Sites without one normal seasons again.

A season became an Extras season, numbered 0 with its episodes as specials, whenever its name had the word Extra or
Extras in it, on every Site: a YouTube playlist called "Extra History" turned into specials. Only a Site whose
contract says it has an Extras season, such as The Daily Wire, makes one now. Each Extras season of another Site
becomes a normal season with the next free number, keeping its name and place. Its collection then numbers its
episodes again and renames their files and rewrites their metadata, as after episodes moved within it, so the files
leave the specials too.

Revision ID: 089e4be60b28
Revises: 301332a4f474
"""

from __future__ import annotations

import logging

from sqlalchemy import select

from backend.db.core import run_write_transaction
from backend.db.models import Collection, Season
from backend.services.episode_identification import queue_renumber
from backend.services.sites import collection_site
from backend.types.season_types import SeasonType

revision = "089e4be60b28"
down_revision = "301332a4f474"
title = "Make the Extras seasons of Sites without one normal seasons"

logger = logging.getLogger(__name__)
_TITLE = "Making Extras seasons normal seasons on Sites without them"


def _fix(session) -> list[int]:
    """Make each such season a normal one and queue numbering its collection again. Returns the collections' ids."""
    collection_ids = session.scalars(
        select(Season.collection_id).where(Season.season_type == SeasonType.EXTRA.value).distinct()
    ).all()
    fixed = []
    for collection in session.scalars(select(Collection).where(Collection.id.in_(collection_ids)).order_by(Collection.id)):
        if collection_site(collection).extras_season:
            continue
        number = max(
            (season.season_number for season in collection.seasons if season.season_type != SeasonType.EXTRA.value),
            default=0,
        )
        for season in sorted(collection.seasons, key=lambda season: season.index):
            if season.season_type == SeasonType.EXTRA.value:
                number += 1
                season.season_type = SeasonType.NORMAL.value
                season.season_number = number
        session.flush()
        queue_renumber(session, collection, renumber=True)
        fixed.append(collection.id)
    if fixed:
        logger.info("Made the Extras seasons of %d collection(s) normal seasons: %s", len(fixed), fixed)
    return fixed


async def migrate(context) -> None:
    context.update_progress(0, 1, _TITLE)
    run_write_transaction(_fix)
    context.update_progress(1, 1, _TITLE)
