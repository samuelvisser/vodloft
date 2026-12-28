"""Give videos whose picture link is broken a thumbnail of VODLoft's own.

VODLoft used to check only YouTube's stills for a picture the Site does not serve. It now asks every Site, so a video
on X whose picture X no longer serves gets a frame of its video. It also keeps a copy of the pictures of Instagram,
Facebook and TikTok, whose links don't work in VODLoft for long, or at all, and takes a frame where the link already
stopped working. This gives the episodes and videos VODLoft already has the same. YouTube's stills were checked
before, so they are left alone.

Revision ID: fae52d0e0c2d
Revises: 228d31f75879
"""

from __future__ import annotations

import asyncio

from sqlalchemy import or_, select

from backend.db.core import get_session
from backend.db.models import Episode, Video
from backend.services.thumbnails import keep_own_pictures


revision = "fae52d0e0c2d"
down_revision = "228d31f75879"
title = "Keep thumbnails of videos whose picture link does not work"

_BATCH = 25
_MESSAGE = "Looking for videos whose thumbnail does not work"


def _item_ids() -> list[int]:
    session = get_session()
    try:
        ids = [
            item_id
            for model in (Episode, Video)
            for item_id in session.scalars(select(model.id).where(
                model.thumbnail_landscape_path.startswith("http"),
                ~or_(*(model.thumbnail_landscape_path.contains(still) for still in ("ytimg.com/vi/", "ytimg.com/vi_webp/"))),
            ))
        ]
        return sorted(ids)
    finally:
        session.close()


def _take(item_ids: list[int]) -> None:
    keep_own_pictures(item_ids)


async def migrate(context) -> None:
    item_ids = _item_ids()
    total = len(item_ids)
    if total == 0:
        return
    for start in range(0, total, _BATCH):
        context.raise_if_canceled()
        context.update_progress(start, total, _MESSAGE)
        await asyncio.to_thread(_take, item_ids[start:start + _BATCH])
    context.update_progress(total, total, _MESSAGE)
