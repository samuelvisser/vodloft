"""Let a stream profile cover several collections, every collection or a whole Site, and filter its episodes.

Revision ID: 5083c7947bba
Revises: 9d3f6b2a71c4
Create Date: 2026-12-27

A stream profile was bound to one collection. Its scope now says which collections it covers: one (``collection``,
which every existing profile keeps), the ones the user chose (``collections``, kept in stream_profile_collections),
every collection (``all``) or every episode of one Site (``site``). A profile that covers more than one collection
has a title of its own, so overwrite_collection_title becomes title. stream_profile_filters holds a profile's
Which episodes lines.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "5083c7947bba"
down_revision = "9d3f6b2a71c4"
branch_labels = None
depends_on = None


def _is_sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def upgrade() -> None:
    columns = [
        sa.Column(
            "scope", sa.String(16), nullable=False, server_default="collection",
            comment="Which collections the profile covers: a StreamProfileScope value",
        ),
        sa.Column(
            "site_key", sa.String(),
            sa.ForeignKey("sites.key", name="fk_stream_profiles_site_key_sites"),
            nullable=True, comment="The Site whose episodes the site scope covers",
        ),
    ]
    if _is_sqlite():
        with op.batch_alter_table("stream_profiles", table_kwargs={"sqlite_autoincrement": True}) as batch:
            for column in columns:
                batch.add_column(column)
            batch.alter_column(
                "collection_id", existing_type=sa.Integer(), nullable=True,
                comment="The one collection of the collection scope",
            )
            batch.alter_column(
                "overwrite_collection_title", new_column_name="title", existing_type=sa.String(),
                existing_nullable=True,
                comment="The profile's name in apps; empty for one collection named after that collection",
            )
    else:
        for column in columns:
            op.add_column("stream_profiles", column)
        op.alter_column(
            "stream_profiles", "collection_id", existing_type=sa.Integer(), nullable=True,
            comment="The one collection of the collection scope",
        )
        op.alter_column(
            "stream_profiles", "overwrite_collection_title", new_column_name="title", existing_type=sa.String(),
            existing_nullable=True,
            comment="The profile's name in apps; empty for one collection named after that collection",
        )

    op.create_table(
        "stream_profile_collections",
        sa.Column(
            "stream_profile_id", sa.Integer(),
            sa.ForeignKey(
                "stream_profiles.id", name="fk_stream_profile_collections_stream_profile_id_stream_profiles",
                ondelete="CASCADE",
            ),
            primary_key=True,
        ),
        sa.Column(
            "collection_id", sa.Integer(),
            sa.ForeignKey(
                "collections.id", name="fk_stream_profile_collections_collection_id_collections", ondelete="CASCADE",
            ),
            primary_key=True,
        ),
        sa.PrimaryKeyConstraint("stream_profile_id", "collection_id", name="pk_stream_profile_collections"),
        comment="The collections a stream profile with the collections scope covers",
    )
    op.create_index(
        "ix_stream_profile_collections_collection_id", "stream_profile_collections", ["collection_id"],
    )

    op.create_table(
        "stream_profile_filters",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "stream_profile_id", sa.Integer(),
            sa.ForeignKey(
                "stream_profiles.id", name="fk_stream_profile_filters_stream_profile_id_stream_profiles",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False, comment="Order of the line within the profile, from 0"),
        sa.Column("action", sa.String(16), nullable=False, comment="skip or only"),
        sa.Column(
            "field", sa.String(16), nullable=False, comment="title, description, duration, seasons or published",
        ),
        sa.Column(
            "pattern", sa.String(), nullable=True,
            comment="The regular expression of a title or description line; a leading (?i) ignores case",
        ),
        sa.Column(
            "duration_operator", sa.String(16), nullable=True, comment="shorter or longer, for a duration line",
        ),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("season_slugs", sa.JSON(), nullable=True, comment="The season slugs of a seasons line"),
        sa.Column(
            "include_upcoming", sa.Boolean(), nullable=False, server_default="0",
            comment="A seasons line adds each new season to its slugs",
        ),
        sa.Column("days", sa.Integer(), nullable=True, comment="A published line: the last N days"),
        sa.Column("count", sa.Integer(), nullable=True, comment="A published line: the latest N episodes"),
        sa.Column("starting_from", sa.Date(), nullable=True, comment="A published line: published since this day"),
        sa.Column("until", sa.Date(), nullable=True, comment="A published line: published on or before this day"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_stream_profile_filters_stream_profile_id", "stream_profile_filters", ["stream_profile_id"])


def downgrade() -> None:
    op.drop_index("ix_stream_profile_filters_stream_profile_id", table_name="stream_profile_filters")
    op.drop_table("stream_profile_filters")
    op.drop_index("ix_stream_profile_collections_collection_id", table_name="stream_profile_collections")
    op.drop_table("stream_profile_collections")
    # A profile that covered more than one collection has no collection to go back to.
    op.execute(sa.text("DELETE FROM stream_profiles WHERE collection_id IS NULL"))
    with op.batch_alter_table("stream_profiles", table_kwargs={"sqlite_autoincrement": True}) as batch:
        batch.alter_column("title", new_column_name="overwrite_collection_title", existing_type=sa.String())
        batch.alter_column("collection_id", existing_type=sa.Integer(), nullable=False)
        batch.drop_column("site_key")
        batch.drop_column("scope")
