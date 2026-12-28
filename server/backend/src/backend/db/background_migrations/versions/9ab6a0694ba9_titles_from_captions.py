"""Name the single videos and Facebook videos VODLoft already has from their caption.

On a Site whose videos have no title of their own, such as Instagram, TikTok and X, only a collection's episodes
used to be named from their description; a single video kept the Site's stand-in, such as "Video by <account>".
Facebook's stand-ins, such as "Facebook" or "Facebook Live" for a reel or a past live video, were kept everywhere.
Each such video now gets the title its stored description gives it, by the same rules as a new one, and its
downloaded files are updated as after a metadata refresh.

Revision ID: 9ab6a0694ba9
Revises: fae52d0e0c2d
"""

from __future__ import annotations

import logging

from sqlalchemy import select

from backend.db.core import run_write_transaction
from backend.db.models import Episode, Video
from sources import registry

revision = "9ab6a0694ba9"
down_revision = "fae52d0e0c2d"
title = "Name videos without a title of their own from their caption"

logger = logging.getLogger(__name__)
_TITLE = "Naming videos without a title of their own from their caption"


def _rename(session) -> None:
    from task_manager.scheduler.transactional import queue_task_after_commit

    renamed = files = 0
    # The Sites that name some of their videos from their description, by the key each video stores.
    keys = [site.key for site in registry.contract_sites() if site.titles_from_description or site.stand_in_titles]
    for model in (Video, Episode):
        query = select(model).where(model.site_key.in_(keys), model.description.is_not(None))
        if model is Episode:
            query = query.where(Episode.part_of.is_(None))
        for item in session.scalars(query):
            site = registry.site_of(item.site_key)
            # A collection's episodes on a Site without titles were already named from their description.
            if model is Episode and not (site.stand_in_titles and site.names_from_description(item.title)):
                continue
            title = site.media_title(item.title, item.description)
            if title != item.title:
                item.title = title
                renamed += 1
                if item.downloads:
                    item.files_outdated = True
                    files += 1
    if files:
        queue_task_after_commit(session, def_key="update_outdated_files", resource_type="system", resource_id=0)
    if renamed:
        logger.info("Named %d video(s) from their caption, %d with downloaded files", renamed, files)


async def migrate(context) -> None:
    context.update_progress(0, 1, _TITLE)
    run_write_transaction(_rename)
    context.update_progress(1, 1, _TITLE)
