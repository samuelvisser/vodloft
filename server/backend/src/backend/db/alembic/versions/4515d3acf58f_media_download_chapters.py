"""Keep the chapters each download holds.

Revision ID: 4515d3acf58f
Revises: 53ccf2a15914
Create Date: 2026-12-17

Feeds hand the chapters to podcast apps without reading every file. A background migration fills them in for the
files VODLoft already downloaded.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "4515d3acf58f"
down_revision = "53ccf2a15914"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media_downloads", sa.Column(
        "chapters", sa.JSON(), nullable=True,
        comment="The chapters the downloaded media holds; None when that is not known yet",
    ))


def downgrade() -> None:
    with op.batch_alter_table("media_downloads") as batch:
        batch.drop_column("chapters")
