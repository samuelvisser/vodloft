"""Call the episode number its Site writes site_number in the database too.

Revision ID: 7efb4511f16a
Revises: 7ede3eb9f624
Create Date: 2026-12-19

Output templates already call it site_number; the column, its model and the API still said source_number.
"""
from __future__ import annotations

from alembic import op


revision = "7efb4511f16a"
down_revision = "7ede3eb9f624"
branch_labels = None
depends_on = None


def _rename(old: str, new: str) -> None:
    if op.get_bind().dialect.name == "sqlite":
        # SQLite renames a column in place, without rebuilding the table.
        op.execute(f"ALTER TABLE media_items_episode RENAME COLUMN {old} TO {new}")
    else:
        op.alter_column("media_items_episode", old, new_column_name=new)


def upgrade() -> None:
    _rename("source_number", "site_number")


def downgrade() -> None:
    _rename("site_number", "source_number")
