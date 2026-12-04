"""Fill in Home's Needs attention.

Home now shows only attention states. Downloads that failed before stay on Home as open states, without a message about
each, and the collections that need the user get their full texts from the collection health check.

Revision ID: d5c37c24b233
Revises: 5d0c8e3a7f21
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from sqlalchemy import select

from backend.db.core import get_session, run_write_transaction
from backend.db.models import AttentionState
from backend.services.attention_checks import failed_downloads
from backend.services.collection_health import check_collection_health

revision = "d5c37c24b233"
down_revision = "5d0c8e3a7f21"
title = "Fill in Needs attention"


def _collection_ids() -> list[int]:
    session = get_session()
    try:
        return sorted(set(session.scalars(select(AttentionState.collection_id).where(
            AttentionState.kind.in_(("moves_waiting", "new_lists_found")), AttentionState.resolved_at.is_(None),
        ))))
    finally:
        session.rollback()
        session.close()


async def migrate(context) -> None:
    ids = _collection_ids()
    total = len(ids) + 1
    context.update_progress(0, total, title)
    now = datetime.now(timezone.utc)
    await asyncio.to_thread(
        run_write_transaction, lambda w: failed_downloads(w, now, look_back=None, tell=False),
    )
    context.update_progress(1, total, title)
    for done, collection_id in enumerate(ids, start=2):
        context.raise_if_canceled()
        await asyncio.to_thread(check_collection_health, collection_id, tell=False)
        context.update_progress(done, total, title)
