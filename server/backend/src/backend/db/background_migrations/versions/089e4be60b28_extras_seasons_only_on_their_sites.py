"""Make the seasons that only became specials for a word in their name normal seasons again.

A season became specials, numbered 0 with its episodes as specials, whenever its name had the word Extra or Extras in
it, on every Site: a YouTube playlist called "Extra History" turned into specials. Now a season starts as specials only
when it is named exactly Extra, Extras, Special or Specials, or its name matches its Site's own ``specials_names``, such as The Daily
Wire's, and never in a collection whose type has no specials, such as Music. Each other specials season becomes a
normal season with the next free number, keeping its name and place. Its collection then numbers its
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
from backend.services.sites import collection_specials_names
from backend.types.season_types import SeasonType
from backend.utils.season_ordering import season_type_from_name

revision = "089e4be60b28"
down_revision = "301332a4f474"
title = "Make seasons that are no specials by their name normal seasons"

logger = logging.getLogger(__name__)
_TITLE = "Making seasons that are no specials by their name normal seasons"


def _fix(session) -> list[int]:
    """Make each such season a normal one and queue numbering its collection again. Returns the collections' ids."""
    collection_ids = session.scalars(
        select(Season.collection_id).where(Season.season_type == SeasonType.EXTRA.value).distinct()
    ).all()
    fixed = []
    for collection in session.scalars(select(Collection).where(Collection.id.in_(collection_ids)).order_by(Collection.id)):
        names = collection_specials_names(collection)
        wrong = [
            season for season in collection.seasons if season.season_type == SeasonType.EXTRA.value
            and season_type_from_name(season.name, specials_names=names) is not SeasonType.EXTRA
        ]
        if not wrong:
            continue
        number = max(
            (season.season_number for season in collection.seasons if season.season_type != SeasonType.EXTRA.value),
            default=0,
        )
        for season in sorted(wrong, key=lambda season: season.index):
            number += 1
            season.season_type = SeasonType.NORMAL.value
            season.season_number = number
        session.flush()
        queue_renumber(session, collection, renumber=True)
        fixed.append(collection.id)
    if fixed:
        logger.info("Made specials seasons of %d collection(s) normal seasons: %s", len(fixed), fixed)
    return fixed


async def migrate(context) -> None:
    context.update_progress(0, 1, _TITLE)
    run_write_transaction(_fix)
    context.update_progress(1, 1, _TITLE)
