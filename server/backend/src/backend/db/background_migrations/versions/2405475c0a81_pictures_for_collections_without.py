"""Give collections that have no picture the one their Site shows now.

A Bandcamp artist's collection took no picture: yt-dlp gives none for an artist's music, and VODLoft now takes the
artist's picture from their page, or else their newest album's cover. A Twitch channel's collection now takes the
channel's picture too. This looks up again each collection with a link of its own and no picture at all, and keeps
the picture its Site gives now. Its name stays as it is, since a new name would move its downloaded files. A
collection that can't be looked up now, or still has no picture, stays as it is.

Revision ID: 2405475c0a81
Revises: 9ab6a0694ba9
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from backend.db.core import get_session, run_write_transaction
from backend.db.models import Collection
from sources import get_source

logger = logging.getLogger(__name__)

revision = "2405475c0a81"
down_revision = "9ab6a0694ba9"
title = "Give collections without a picture the one their Site shows"

_TITLE = "Looking up pictures for collections that have none"


def _collections() -> list[tuple[int, str, str]]:
    """The collections with a link of their own and no picture: their ids, Sources and links."""
    session = get_session()
    try:
        return [tuple(row) for row in session.execute(select(Collection.id, Collection.source_key, Collection.sharing_url).where(
            Collection.sharing_url.is_not(None),
            Collection.thumbnail_landscape_path.is_(None),
            Collection.thumbnail_portrait_path.is_(None),
            Collection.thumbnail_square_path.is_(None),
        ))]
    finally:
        session.rollback()
        session.close()


def _picture(source_key: str, url: str) -> str | None:
    try:
        return get_source(source_key).collection_details(url).image_url
    except Exception as exc:
        logger.info("Could not look up %s for its picture: %s", url, exc)
        return None


def _apply(collection_id: int, picture: str) -> None:
    def work(s) -> None:
        collection = s.get(Collection, collection_id)
        # Left alone when it got a picture meanwhile.
        if collection is not None and not (
            collection.thumbnail_landscape_path or collection.thumbnail_portrait_path or collection.thumbnail_square_path
        ):
            collection.thumbnail_landscape_path = picture

    run_write_transaction(work)


async def migrate(context) -> None:
    collections = _collections()
    if not collections:
        return
    total = len(collections)
    context.update_progress(0, total, _TITLE)
    for done, (collection_id, source_key, url) in enumerate(collections, start=1):
        context.raise_if_canceled()
        picture = await asyncio.to_thread(_picture, source_key, url)
        if picture:
            _apply(collection_id, picture)
        context.update_progress(done, total, _TITLE)
