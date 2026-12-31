"""Episode types set by hand

Revision ID: 7c4e1a9b3d20
Revises: b6f2d8a41c93
Create Date: 2026-12-31

An episode's type, such as an episode extra or an auxiliary episode, can be set by hand when its Site got it wrong.
VODLoft keeps that type instead of the Site's (``media_items_episode.chosen_tag``), and remembers the type the Site gave
it (``site_tag``), so choosing that one again follows the Site once more. No episode has a type set by hand yet.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "7c4e1a9b3d20"
down_revision = "b6f2d8a41c93"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media_items_episode", sa.Column(
        "chosen_tag", sa.String(), nullable=True,
        comment="The episode type set by hand, which VODLoft keeps instead of its Site's; None follows the Site",
    ))
    op.add_column("media_items_episode", sa.Column(
        "site_tag", sa.String(), nullable=True,
        comment="The type the episode's Site gave it, while it has one set by hand",
    ))


def downgrade() -> None:
    for column in ("site_tag", "chosen_tag"):
        if op.get_bind().dialect.name == "sqlite":
            # A table rebuild is not needed: SQLite drops a plain column itself.
            op.execute(sa.text(f"ALTER TABLE media_items_episode DROP COLUMN {column}"))
        else:
            op.drop_column("media_items_episode", column)
