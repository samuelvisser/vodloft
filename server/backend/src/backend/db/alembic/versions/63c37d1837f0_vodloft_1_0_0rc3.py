"""Upgrade the VODLoft 1.0.0rc2 schema to 1.0.0rc3.

Revision ID: 63c37d1837f0
Revises: 5cbc956a5e2c
Create Date: 2026-12-22

The single migration for 1.0.0rc3. It takes a 1.0.0rc2 database straight to 1.0.0rc3; each step's comment says what
it does. It keeps the revision of the last migration it replaces, so a test database that ran those is already
current. The steps run in the order those migrations did.
"""
from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op


revision = "63c37d1837f0"
down_revision = "5cbc956a5e2c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    _upgrade_collection_first_indexed_at()
    _upgrade_episode_site_number()
    _upgrade_forget_debug_tasks()
    _upgrade_initial_seed_marker()
    _upgrade_schedules_without_time_zone()
    _upgrade_episode_sites()
    _upgrade_stream_profile_sites()


def downgrade() -> None:
    _downgrade_stream_profile_sites()
    _downgrade_episode_sites()
    _downgrade_schedules_without_time_zone()
    _downgrade_initial_seed_marker()
    _downgrade_forget_debug_tasks()
    _downgrade_episode_site_number()
    _downgrade_collection_first_indexed_at()


# --- collection_first_indexed_at (was 7ede3eb9f624) ---
# Remember when a collection's first search for its episodes finished
#
# A collection counted as indexed only while the operation of its first index was kept and had succeeded, so one whose
# first index failed or was cancelled never counted, also after a later check listed it. A collection now keeps the
# moment its first search finished, whichever search that was.
#
# An existing collection has been indexed when that operation succeeded, or when it has episodes: a later check listed
# them.

def _upgrade_collection_first_indexed_at() -> None:
    op.add_column("collections", sa.Column(
        "first_indexed_at", sa.DateTime(timezone=True), nullable=True,
        comment="When the first search for the Collection's episodes finished; empty until then",
    ))
    op.execute(sa.text("""
        UPDATE collections SET first_indexed_at = created_at
        WHERE EXISTS (SELECT 1 FROM media_items_episode WHERE media_items_episode.collection_id = collections.id)
           OR EXISTS (
               SELECT 1 FROM task_operations
               WHERE task_operations.kind = 'collection.index' AND task_operations.resource_type = 'collection'
                 AND task_operations.resource_id = collections.id
                 AND task_operations.status IN ('SUCCEEDED', 'PARTIAL')
           )
    """))


def _downgrade_collection_first_indexed_at() -> None:
    with op.batch_alter_table("collections") as batch:
        batch.drop_column("first_indexed_at")


# --- episode_site_number (was 7efb4511f16a) ---
# Call the episode number its Site writes site_number in the database too.
#
#
# Output templates already call it site_number; the column, its model and the API still said source_number.

def _rename(old: str, new: str) -> None:
    if op.get_bind().dialect.name == "sqlite":
        # SQLite renames a column in place, without rebuilding the table.
        op.execute(f"ALTER TABLE media_items_episode RENAME COLUMN {old} TO {new}")
    else:
        op.alter_column("media_items_episode", old, new_column_name=new)


def _upgrade_episode_site_number() -> None:
    _rename("source_number", "site_number")


def _downgrade_episode_site_number() -> None:
    _rename("site_number", "source_number")


# --- forget_debug_tasks (was c304d5b54c31) ---
# Forget the two debug tasks VODLoft no longer has.
#
#
# debug_ep_details printed The Daily Wire's raw episode details, and trigger_task_worker started a scan of collection 2;
# both came from WireLoft and are gone. Their task definitions, runs and schedules go with them. Foreign keys are off
# while SQLite migrates, so each table is cleared in turn.

_KEYS = "('debug_ep_details', 'trigger_task_worker')"
_DEFINITIONS = f"SELECT id FROM task_definitions WHERE key IN {_KEYS}"
_RUNS = f"SELECT id FROM task_runs WHERE definition_id IN ({_DEFINITIONS})"


def _upgrade_forget_debug_tasks() -> None:
    op.execute(f"DELETE FROM task_operation_runs WHERE task_run_id IN ({_RUNS})")
    op.execute(f"DELETE FROM task_runs WHERE definition_id IN ({_DEFINITIONS})")
    op.execute(f"DELETE FROM task_schedules WHERE definition_id IN ({_DEFINITIONS})")
    op.execute(f"DELETE FROM task_definitions WHERE key IN {_KEYS}")


def _downgrade_forget_debug_tasks() -> None:
    # The tasks are gone from the code, so there is nothing to put back.
    pass


# --- initial_seed_marker (was ad6c8a25effc) ---
# Remember that a database got VODLoft's initial seed
#
#
# A new database was seeded once its schema was there, but nothing remembered that it was: a first start that stopped
# between the migrations and the seed looked like an existing database on the next start and was never seeded. The
# settings now say whether the seed ran.
#
# A database was seeded when it ran its background migrations (the seed marks them done), has collections, or finished
# onboarding. One that did none of these is new: the next start seeds it.

def _upgrade_initial_seed_marker() -> None:
    op.add_column("settings", sa.Column(
        "initial_seed_done", sa.Boolean(), server_default=sa.false(), nullable=False,
        comment="Whether this database got the data every new VODLoft starts with",
    ))
    settings = sa.table(
        "settings",
        sa.column("initial_seed_done", sa.Boolean()),
        sa.column("background_migration_version", sa.String()),
        sa.column("onboarding_completed", sa.Boolean()),
    )
    collections = sa.table("collections", sa.column("id", sa.Integer()))
    op.execute(settings.update().values(initial_seed_done=True).where(sa.or_(
        settings.c.background_migration_version.is_not(None),
        settings.c.onboarding_completed.is_(True),
        sa.exists(sa.select(collections.c.id)),
    )))


def _downgrade_initial_seed_marker() -> None:
    with op.batch_alter_table("settings") as batch:
        batch.drop_column("initial_seed_done")


# --- schedules_without_time_zone (was 4bfcea42a91c) ---
# Schedules no longer keep a time zone of their own
#
#
# A stored schedule could name its own time zone in its trigger's arguments, which VODLoft has ignored for a long
# time: every schedule runs in VODLoft's own time zone. The key is removed from the stored arguments, so the scheduler
# no longer has to leave it out.

def _upgrade_schedules_without_time_zone() -> None:
    schedules = sa.table("task_schedules", sa.column("id", sa.Integer()), sa.column("trigger_args", sa.JSON()))
    connection = op.get_bind()
    for schedule_id, trigger_args in connection.execute(sa.select(schedules.c.id, schedules.c.trigger_args)).all():
        if isinstance(trigger_args, dict) and "timezone" in trigger_args:
            kept = {key: value for key, value in trigger_args.items() if key != "timezone"}
            connection.execute(schedules.update().where(schedules.c.id == schedule_id).values(trigger_args=kept))


def _downgrade_schedules_without_time_zone() -> None:
    # A schedule without a time zone of its own already ran in VODLoft's.
    pass


# --- episode_sites (was 436d957b40cf) ---
# Keep the Site of each episode, which is not always its collection's.
#
#
# A custom collection holds the videos of links on several Sites, and a list of a collection can come through another
# Source. Each episode now keeps the Site its video is on. An episode on its collection's Site gets it here; the
# background migration finds the Site of the others from their links, which takes yt-dlp's extractors.

def _upgrade_episode_sites() -> None:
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


def _downgrade_episode_sites() -> None:
    with op.batch_alter_table("media_items_episode") as batch:
        batch.drop_constraint("fk_media_items_episode_site_key_sites", type_="foreignkey")
        batch.drop_index("ix_media_items_episode_site_key")
        batch.drop_column("site_key")


# --- stream_profile_sites (was 63c37d1837f0) ---
# Keep a stream profile's Site-dependent settings per Site.
#
#
# A collection that holds links of several Sites, such as a YouTube playlist and a Vimeo showcase, can stream one
# Site's episodes and serve the other's from their downloads, each with what its own Site offers. Every setting whose
# choices come from a Site moves from the stream profile to a row per Site in stream_profile_sites: where media comes
# from, live episodes, passing the stream through VODLoft, exact match, preferred format, an RSS feed's video output and
# the episode types.
#
# Each profile's values move to the Site they were checked against: its collection's Site, or for a collection without
# a link of its own the Site of its first link. Its other Sites get no row; they take their defaults until the profile
# is saved again.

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


def _upgrade_stream_profile_sites() -> None:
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


def _downgrade_stream_profile_sites() -> None:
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
