"""Index a collection's episodes by their video, so a list of every season shows each video once quickly.

Revision ID: 854df5b25b04
Revises: 237a0da45b59
Create Date: 2026-12-06
"""
from __future__ import annotations

from alembic import op

revision = "854df5b25b04"
down_revision = "237a0da45b59"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_media_items_episode_collection_source_slug", "media_items_episode", ["collection_id", "source_slug"],
    )


def downgrade() -> None:
    op.drop_index("ix_media_items_episode_collection_source_slug", table_name="media_items_episode")
