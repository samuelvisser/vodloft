"""Tell a video that left its collection apart from one its Site no longer has.

Revision ID: f84458809710
Revises: 4515d3acf58f
Create Date: 2026-12-18

A downloaded video that left its collection on its own, such as a second copy of a video or one the creator took out
of a playlist, was marked removed from its Site, which still has it. It gets a flag of its own. The episodes marked so
far that are one of these move to it: those the collection had from a playlist, and those whose video has another
episode in the collection that is not marked. A video that really is gone is marked again by the next refresh.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "f84458809710"
down_revision = "4515d3acf58f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media_items_episode", sa.Column(
        "left_collection", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment=(
            "Left the collection on its own, such as a second copy of a video or one a playlist no longer lists; "
            "downloaded files are kept until the Home page's question is answered"
        ),
    ))
    bind = op.get_bind()
    left = [row[0] for row in bind.execute(sa.text("""
        SELECT e.id FROM media_items_episode e JOIN media_items m ON m.id = e.id
        WHERE m.removed_from_source = :yes AND (
            e.from_link_season = :yes
            OR EXISTS (
                SELECT 1 FROM media_items_episode o JOIN media_items om ON om.id = o.id
                WHERE o.collection_id = e.collection_id AND o.source_slug = e.source_slug AND o.id <> e.id
                AND om.removed_from_source = :no
            )
        )
    """), {"yes": True, "no": False})]
    for start in range(0, len(left), 500):
        ids = left[start:start + 500]
        bind.execute(
            sa.text("UPDATE media_items_episode SET left_collection = :yes WHERE id IN :ids")
            .bindparams(sa.bindparam("ids", expanding=True)),
            {"yes": True, "ids": ids},
        )
        bind.execute(
            sa.text("UPDATE media_items SET removed_from_source = :no, retention_due_at = NULL WHERE id IN :ids")
            .bindparams(sa.bindparam("ids", expanding=True)),
            {"no": False, "ids": ids},
        )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("""
        UPDATE media_items SET removed_from_source = :yes
        WHERE id IN (SELECT id FROM media_items_episode WHERE left_collection = :yes)
    """), {"yes": True})
    with op.batch_alter_table("media_items_episode") as batch:
        batch.drop_column("left_collection")
