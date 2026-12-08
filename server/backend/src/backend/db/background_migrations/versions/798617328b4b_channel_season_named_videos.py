"""Call the channel season Videos when it no longer holds the whole channel.

A channel collection's channel season could also hold the videos that have a season of their own, and was then named
after the Site's channel collections, such as Channel. It now holds only what is in none of them, which VODLoft calls
Videos, but a season keeps its name until it is renamed. Each channel season still named that way, in a collection
whose lists are seasons, takes the name it gets today. A name the user gave it stays. Files keep their names until the
user renames the collection's files, as with any other season name.

Revision ID: 798617328b4b
Revises: afa7547028ce
"""

from __future__ import annotations

from sqlalchemy import select

from backend.db.core import run_write_transaction
from backend.db.models import Collection
from backend.services.link_seasons import channel_season_offered, holds_whole_channel, loose_season_name
from backend.services.sites import collection_site
from backend.types.link_season_types import CollectionKind


revision = "798617328b4b"
down_revision = "afa7547028ce"
title = "Call the channel season Videos when it no longer holds the whole channel"

_TITLE = "Renaming channel seasons"


def _rename(session) -> None:
    for collection in session.scalars(select(Collection).where(Collection.kind == CollectionKind.CHANNEL.value)):
        if not channel_season_offered(collection) or holds_whole_channel(collection):
            continue
        whole = collection_site(collection).channel_collection_names.singular.capitalize()
        named = loose_season_name(collection)
        for season in collection.seasons:
            if season.loose and season.name == whole and named != whole:
                season.name = named


async def migrate(context) -> None:
    context.update_progress(0, 1, _TITLE)
    run_write_transaction(_rename)
    context.update_progress(1, 1, _TITLE)
