"""Keep the name the user gives the season of a link they add.

Revision ID: 3d07255fafcc
Revises: 4515d3acf58f
Create Date: 2026-12-18

The Seasons dialog lets the user name the season of a link they add before saving. VODLoft makes that season once it
has looked up the link's videos, which can be after the save.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "3d07255fafcc"
down_revision = "4515d3acf58f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("collection_lists", sa.Column(
        "season_name", sa.String(), nullable=True,
        comment="The name the user gave the list's season before VODLoft made it, such as for a link they added; None names it after the list",
    ))


def downgrade() -> None:
    with op.batch_alter_table("collection_lists") as batch:
        batch.drop_column("season_name")
