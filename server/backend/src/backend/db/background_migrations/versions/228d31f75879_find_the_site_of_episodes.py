"""Find the Site of the episodes that are not on their collection's Site.

A custom collection holds the videos of links on several Sites, and a list of a collection can come through another
Source. The database migration gave every other episode its collection's Site. Telling the Site of a yt-dlp link
takes yt-dlp's extractors, which only application code loads. That needs no network request.

Revision ID: 228d31f75879
Revises: abde2846d8b8
"""

from __future__ import annotations

from sqlalchemy import select

from backend.db.core import get_session, run_write_transaction
from backend.db.models import Episode
from backend.services.sites import place_episode


revision = "228d31f75879"
down_revision = "abde2846d8b8"
title = "Find the Site of episodes in custom collections"


def _unplaced() -> list[int]:
    session = get_session()
    try:
        return list(session.scalars(select(Episode.id).where(Episode.site_key.is_(None)).order_by(Episode.id)))
    finally:
        session.close()


def _place(session, episode_id: int) -> None:
    episode = session.scalar(select(Episode).where(Episode.id == episode_id))
    if episode is not None:
        place_episode(session, episode)


async def migrate(context) -> None:
    episodes = _unplaced()
    total = len(episodes)
    # Each one is saved on its own, so VODLoft is never locked out of the database for the whole run, and a run that
    # stops halfway goes on where it was: only what has no Site yet is looked up again.
    for done, episode_id in enumerate(episodes):
        context.update_progress(done, total, "Finding the Site of episodes")
        run_write_transaction(lambda session: _place(session, episode_id))
    context.update_progress(total, total, "Finding the Site of episodes")
