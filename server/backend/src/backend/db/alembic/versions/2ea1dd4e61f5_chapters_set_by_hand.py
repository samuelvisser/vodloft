"""Chapters set by hand

Revision ID: 2ea1dd4e61f5
Revises: 63c37d1837f0
Create Date: 2026-12-27

A video can get chapters set by hand in VODLoft, which it has instead of its Site's (``media_items.custom_chapters``).
A download remembered the Site's chapters its media was written with; it now remembers the video's chapters, its
Site's or the ones set by hand, so its column is renamed from ``site_chapters`` to ``video_chapters``. Until now
those were always the Site's, so every stored value stays as it is.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "2ea1dd4e61f5"
down_revision = "63c37d1837f0"
branch_labels = None
depends_on = None

_OLD_COMMENT = "The chapters the video had at its Site when the media's chapters were written; None when unknown"
_NEW_COMMENT = (
    "The chapters the video had in VODLoft, its Site's or the ones set by hand, when the media's chapters were "
    "written; None when unknown"
)


def upgrade() -> None:
    op.add_column("media_items", sa.Column(
        "custom_chapters", sa.JSON(), nullable=True,
        comment="The chapters set by hand in VODLoft, which the video has instead of its Site's; None follows the Site",
    ))
    _rename("site_chapters", "video_chapters", _NEW_COMMENT, _OLD_COMMENT)


def downgrade() -> None:
    _rename("video_chapters", "site_chapters", _OLD_COMMENT, _NEW_COMMENT)
    if op.get_bind().dialect.name == "sqlite":
        # A table rebuild would drop media_items' AUTOINCREMENT, so SQLite drops the column itself.
        op.execute(sa.text("ALTER TABLE media_items DROP COLUMN custom_chapters"))
    else:
        op.drop_column("media_items", "custom_chapters")


def _rename(old: str, new: str, comment: str, existing_comment: str) -> None:
    if op.get_bind().dialect.name == "sqlite":
        # SQLite keeps no comments; renaming in place keeps the table's AUTOINCREMENT, which a rebuild would drop.
        op.execute(sa.text(f"ALTER TABLE media_downloads RENAME COLUMN {old} TO {new}"))
    else:
        op.alter_column(
            "media_downloads", old, new_column_name=new, existing_type=sa.JSON(), existing_nullable=True,
            comment=comment, existing_comment=existing_comment,
        )
