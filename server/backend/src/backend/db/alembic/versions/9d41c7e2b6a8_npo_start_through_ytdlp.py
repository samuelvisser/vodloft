"""NPO Start is fetched by the yt-dlp Source.

Revision ID: 9d41c7e2b6a8
Revises: 38825ebb4254
Create Date: 2026-12-27

NPO Start was a Source of its own. It is now a Site of the yt-dlp Source, whose NPO Start implementation still reads
npo.nl's own API, so its series, seasons and programmes keep the same slugs, links and Site. Everything the NPO
Start Source had moves to the yt-dlp Source as it is: collections, their lists, creators, media items (with their
downloads, which belong to them) and the quick download history. A Site no longer has two Sources to choose from, so
its preferred Source is forgotten.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "9d41c7e2b6a8"
down_revision = "38825ebb4254"
branch_labels = None
depends_on = None

_OLD = "npo"
_NEW = "ytdlp"
_TABLES = ("collections", "collection_lists", "creator_accounts", "media_items", "quick_download_history")


def upgrade() -> None:
    bind = op.get_bind()
    for table in _TABLES:
        bind.execute(sa.text(f"UPDATE {table} SET source_key = :new WHERE source_key = :old"), {"new": _NEW, "old": _OLD})
    bind.execute(sa.text("UPDATE sites SET preferred_source_key = NULL WHERE preferred_source_key = :old"), {"old": _OLD})


def downgrade() -> None:
    # Only NPO Start's own Site was fetched by the NPO Start Source.
    bind = op.get_bind()
    values = {"new": _NEW, "old": _OLD}
    for table in ("collections", "collection_lists", "creator_accounts"):
        bind.execute(sa.text(f"UPDATE {table} SET source_key = :old WHERE source_key = :new AND site_key = :old"), values)
    bind.execute(sa.text(
        "UPDATE media_items SET source_key = :old WHERE source_key = :new AND id IN "
        "(SELECT id FROM media_items_episode WHERE site_key = :old UNION SELECT id FROM media_items_video WHERE site_key = :old)"
    ), values)
