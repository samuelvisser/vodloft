"""Call the season of what is in none of a channel's lists after what it is, such as Not in playlist.

A channel collection whose lists are seasons keeps what is in none of them in one season, which VODLoft called Videos
(or, before that, after the Site's channel collections, such as Channel). It is now named after what it is, from the
Site's names for its lists, such as Not in playlist on YouTube, or Videos while lists that are part of the collection
add their videos to it. Each such season that still has a name VODLoft gave it takes the one it has now. A name the user gave it stays, and so does Singles on a Site with sound only or in a Music
collection. Files keep their names until the user renames the collection's files, as with any other season name.

Revision ID: 301332a4f474
Revises: 798617328b4b
"""

from __future__ import annotations

from sqlalchemy import select

from backend.db.core import run_write_transaction
from backend.db.models import Collection
from backend.services.link_seasons import (
    channel_season_offered, holds_whole_channel, loose_season_name, loose_season_names,
)
from backend.types.link_season_types import CollectionKind


revision = "301332a4f474"
down_revision = "798617328b4b"
title = "Call the season of what is in no playlist Not in playlist"

_TITLE = "Renaming seasons of videos in no playlist"


def _rename(session) -> None:
    for collection in session.scalars(select(Collection).where(Collection.kind == CollectionKind.CHANNEL.value)):
        if not channel_season_offered(collection) or holds_whole_channel(collection):
            continue
        named = loose_season_name(collection)
        old = (loose_season_names(collection) | {"Videos"}) - {named}
        for season in collection.seasons:
            if season.loose and season.name in old:
                season.name = named


async def migrate(context) -> None:
    context.update_progress(0, 1, _TITLE)
    run_write_transaction(_rename)
    context.update_progress(1, 1, _TITLE)
