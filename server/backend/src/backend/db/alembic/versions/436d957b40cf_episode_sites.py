"""Keep the Site of each episode, which is not always its collection's.

Revision ID: 436d957b40cf
Revises: 5cbc956a5e2c
Create Date: 2026-12-22

A custom collection holds the videos of links on several Sites, and a list of a collection can come through another
Source. Each episode now keeps the Site its video is on. An episode on its collection's Site gets it here; the
background migration finds the Site of the others from their links, which takes yt-dlp's extractors.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "436d957b40cf"
down_revision = "5cbc956a5e2c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("media_items_episode") as batch:
        batch.add_column(sa.Column(
            "site_key", sa.String(), nullable=True,
            comment="The Site the episode's video is on, which is not always the collection's: a custom collection "
                    "holds links of several Sites. Filled in the background for older episodes",
        ))
        batch.create_index("ix_media_items_episode_site_key", ["site_key"])
        batch.create_foreign_key("fk_media_items_episode_site_key_sites", "sites", ["site_key"], ["key"])
    # An episode the collection's own Source found in a collection with a link of its own is on the collection's Site.
    op.get_bind().execute(sa.text(
        "UPDATE media_items_episode SET site_key = ("
        " SELECT collections.site_key FROM collections WHERE collections.id = media_items_episode.collection_id"
        ") WHERE EXISTS ("
        " SELECT 1 FROM collections JOIN media_items ON media_items.id = media_items_episode.id"
        " WHERE collections.id = media_items_episode.collection_id AND collections.site_key IS NOT NULL"
        " AND collections.outside_videos != 'only' AND media_items.source_key = collections.source_key"
        ")"
    ))


def downgrade() -> None:
    with op.batch_alter_table("media_items_episode") as batch:
        batch.drop_constraint("fk_media_items_episode_site_key_sites", type_="foreignkey")
        batch.drop_index("ix_media_items_episode_site_key")
        batch.drop_column("site_key")
