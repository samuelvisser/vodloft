"""Keep a stream profile's Site-dependent settings per Site.

Revision ID: 63c37d1837f0
Revises: f84458809710
Create Date: 2026-12-19

A collection that holds links of several Sites, such as a YouTube playlist and a Vimeo showcase, can stream one
Site's episodes and serve the other's from their downloads, each with what its own Site offers. Every setting whose
choices come from a Site moves from the stream profile to a row per Site in stream_profile_sites: where media comes
from, live episodes, passing the stream through VODLoft, exact match, preferred format, an RSS feed's video output and
the episode types.

Each profile's values move to the Site they were checked against: its collection's Site, or for a collection without
a link of its own the Site of its first link. Its other Sites get no row; they take their defaults until the profile
is saved again.
"""
from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op


revision = "63c37d1837f0"
down_revision = "f84458809710"
branch_labels = None
depends_on = None

_MOVED = (
    "use_downloads", "use_source_stream", "stream_live_episodes", "proxy_source_stream", "prefer_exact_match",
    "preferred_format", "ep_id_type_list",
)

_sites = sa.table(
    "stream_profile_sites",
    sa.column("stream_profile_id", sa.Integer()),
    sa.column("site_key", sa.String()),
    sa.column("use_downloads", sa.Boolean()),
    sa.column("use_source_stream", sa.Boolean()),
    sa.column("stream_live_episodes", sa.Boolean()),
    sa.column("proxy_source_stream", sa.Boolean()),
    sa.column("prefer_exact_match", sa.Boolean()),
    sa.column("preferred_format", sa.String()),
    sa.column("video_output_mode", sa.String()),
    sa.column("ep_id_type_list", sa.JSON()),
)


def _is_sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def _drop_columns(table: str, *columns: str, own_id: bool = False) -> None:
    if _is_sqlite():
        # SQLite drops a column by rebuilding the table, which keeps the AUTOINCREMENT of a table with its own id.
        with op.batch_alter_table(table, table_kwargs={"sqlite_autoincrement": own_id}) as batch:
            for column in columns:
                batch.drop_column(column)
    else:
        for column in columns:
            op.drop_column(table, column)


def upgrade() -> None:
    op.create_table(
        "stream_profile_sites",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "stream_profile_id", sa.Integer(),
            sa.ForeignKey("stream_profiles.id", name="fk_stream_profile_sites_stream_profile_id_stream_profiles",
                          ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "site_key", sa.String(), sa.ForeignKey("sites.key", name="fk_stream_profile_sites_site_key_sites"),
            nullable=False, comment="The Site these settings are for",
        ),
        sa.Column("use_downloads", sa.Boolean(), nullable=False, comment="Serve the Site's episodes from their downloads"),
        sa.Column(
            "use_source_stream", sa.Boolean(), nullable=False,
            comment="Stream the Site's episodes straight from it when they are not downloaded; only where the Site streams",
        ),
        sa.Column("stream_live_episodes", sa.Boolean(), nullable=False, comment="Offer the Site's episodes while they are live"),
        sa.Column(
            "proxy_source_stream", sa.Boolean(), nullable=False,
            comment="Pass the Site's stream on through VODLoft instead of sending apps to the Site",
        ),
        sa.Column(
            "prefer_exact_match", sa.Boolean(), nullable=False,
            comment="Stream from the Site when the preferred resolution is not downloaded, even if another one is",
        ),
        sa.Column(
            "preferred_format", sa.String(), nullable=False,
            comment="The format to serve: which download to choose, and whether to stream audio or video from the Site",
        ),
        sa.Column(
            "video_output_mode", sa.String(), nullable=True,
            comment="How an RSS feed serves the Site's video: an RssVideoOutputMode value; empty for audio and other types",
        ),
        sa.Column("ep_id_type_list", sa.JSON(), nullable=False, comment="The episode types of the Site the profile offers"),
        sa.UniqueConstraint("stream_profile_id", "site_key", name="uq_stream_profile_site"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_stream_profile_sites_stream_profile_id", "stream_profile_sites", ["stream_profile_id"])

    bind = op.get_bind()
    # The Site each profile's values were checked against: the collection's own, or its first link's.
    first_link_site = (
        "SELECT l.site_key FROM collection_lists l WHERE l.collection_id = c.id AND l.site_key IS NOT NULL "
        "ORDER BY l.id LIMIT 1"
    )
    rows = bind.execute(sa.text(f"""
        SELECT p.id, COALESCE(c.site_key, ({first_link_site})) AS site_key, r.video_output_mode,
               {", ".join(f"p.{column}" for column in _MOVED)}
        FROM stream_profiles p
        JOIN collections c ON c.id = p.collection_id
        LEFT JOIN stream_profiles_rss r ON r.id = p.id
    """)).mappings().all()
    known_sites = set(bind.execute(sa.text("SELECT key FROM sites")).scalars())
    values = [
        {
            "stream_profile_id": row["id"], "site_key": row["site_key"], "video_output_mode": row["video_output_mode"],
            **{column: row[column] for column in _MOVED},
        }
        for row in rows if row["site_key"] in known_sites
    ]
    for value in values:
        if isinstance(value["ep_id_type_list"], str):
            value["ep_id_type_list"] = json.loads(value["ep_id_type_list"])
    if values:
        op.bulk_insert(_sites, values)

    _drop_columns("stream_profiles_rss", "video_output_mode")
    _drop_columns("stream_profiles", *_MOVED, own_id=True)


def downgrade() -> None:
    with op.batch_alter_table("stream_profiles", table_kwargs={"sqlite_autoincrement": True}) as batch:
        batch.add_column(sa.Column("use_downloads", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("use_source_stream", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("stream_live_episodes", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("proxy_source_stream", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.add_column(sa.Column("prefer_exact_match", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("preferred_format", sa.String(), nullable=False, server_default="format_1080p"))
        batch.add_column(sa.Column("ep_id_type_list", sa.JSON(), nullable=False, server_default='["ep", "aux"]'))
    with op.batch_alter_table("stream_profiles_rss") as batch:
        batch.add_column(sa.Column("video_output_mode", sa.String(), nullable=True))
    # A profile goes back to the settings of its first Site.
    first = "SELECT MIN(s2.id) FROM stream_profile_sites s2 WHERE s2.stream_profile_id = s.stream_profile_id"
    for column in _MOVED:
        op.execute(sa.text(
            f"UPDATE stream_profiles SET {column} = (SELECT s.{column} FROM stream_profile_sites s "
            f"WHERE s.stream_profile_id = stream_profiles.id AND s.id = ({first})) "
            "WHERE id IN (SELECT stream_profile_id FROM stream_profile_sites)"
        ))
    op.execute(sa.text(
        "UPDATE stream_profiles_rss SET video_output_mode = (SELECT s.video_output_mode FROM stream_profile_sites s "
        f"WHERE s.stream_profile_id = stream_profiles_rss.id AND s.id = ({first}))"
    ))
    op.drop_index("ix_stream_profile_sites_stream_profile_id", table_name="stream_profile_sites")
    op.drop_table("stream_profile_sites")
