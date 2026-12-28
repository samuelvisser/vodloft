"""Keep a copy of the pictures of Sites whose links don't work in VODLoft.

Some Sites' picture links don't work on other sites, or not for long: Instagram and Facebook only let their own
pages show them, TikTok's expire, and Firefox blocks X's as a tracker's. VODLoft now keeps a copy of a new video's
picture on those Sites (``Site.copy_pictures``); this gives the episodes and videos VODLoft already has on them the
same, or a frame of the video where the link stopped working.

Revision ID: b826553105af
Revises: fae52d0e0c2d
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from backend.db.core import get_session
from backend.db.models import Episode, Video
from backend.services.thumbnails import keep_own_pictures
from sources import contract_sites


revision = "b826553105af"
down_revision = "fae52d0e0c2d"
title = "Keep a copy of the pictures of Sites whose links don't work in VODLoft"

_BATCH = 25
_MESSAGE = "Keeping copies of thumbnails"


def _item_ids() -> list[int]:
    copied = [site.key for site in contract_sites() if site.copy_pictures]
    session = get_session()
    try:
        ids = [
            item_id
            for model in (Episode, Video)
            for item_id in session.scalars(select(model.id).where(
                model.site_key.in_(copied), model.thumbnail_landscape_path.startswith("http"),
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
