"""Keep the chapters each video has at its Site.

Revision ID: 5cbc956a5e2c
Revises: 4515d3acf58f
Create Date: 2026-12-18

A Site can give a video chapters, or change them, after VODLoft downloaded it. Each video keeps the chapters its Site
has, and each download the ones its media was written with, so a refresh can tell which files need new chapters.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "5cbc956a5e2c"
down_revision = "4515d3acf58f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("media_items", sa.Column(
        "site_chapters", sa.JSON(), nullable=True,
        comment="The video's chapters at its Site, as VODLoft last looked it up; None when it does not know them",
    ))
    op.add_column("media_downloads", sa.Column(
        "site_chapters", sa.JSON(), nullable=True,
        comment="The chapters the video had at its Site when the media's chapters were written; None when unknown",
    ))


def downgrade() -> None:
    with op.batch_alter_table("media_downloads") as batch:
        batch.drop_column("site_chapters")
    with op.batch_alter_table("media_items") as batch:
        batch.drop_column("site_chapters")
