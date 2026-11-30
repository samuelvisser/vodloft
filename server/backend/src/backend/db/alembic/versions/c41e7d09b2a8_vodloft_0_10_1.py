"""Upgrade the VODLoft 0.10.0 schema to 0.10.1.

Revision ID: c41e7d09b2a8
Revises: 4c7e19a2b6d0
Create Date: 2026-11-30

The single release migration for 0.10.1. It takes a 0.10.0 database straight to 0.10.1; each step's docstring says
what it does. It keeps the revision of the last pre-release migration, so a test database that ran those is already
current. A 0.10.0 database never had what the pre-releases added and took away again (how many downloads wait to be
moved, whether a channel's lists are seasons together), and has no changes that wait for the Move action yet, so
this migration does not convert those.
"""
from __future__ import annotations

import json
import re
import shlex

import sqlalchemy as sa
from alembic import op
from yt_dlp.options import create_parser


revision = "c41e7d09b2a8"
down_revision = "4c7e19a2b6d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    _upgrade_unplayable_formats()
    _upgrade_refused_ytdlp_options()
    _upgrade_creator_ytdlp_options()
    _upgrade_collection_health()
    _upgrade_health_checks_and_creator_suggestions()
    _upgrade_move_causes()
    _upgrade_first_downloaded_at()
    _upgrade_one_channel_season_setting()
    _upgrade_odysee_site_is_lbry()
    _upgrade_each_source_its_own_choice()
    _upgrade_never_reuse_ids()
    _upgrade_creator_page_collection_sort()
    _upgrade_creator_tiers()
    _upgrade_metadata_fingerprints()


def downgrade() -> None:
    _downgrade_metadata_fingerprints()
    _downgrade_creator_tiers()
    _downgrade_creator_page_collection_sort()
    _downgrade_never_reuse_ids()
    _downgrade_each_source_its_own_choice()
    # The odysee and lbry Sites became one; which of their records were the odysee Site's is no longer known.
    _downgrade_one_channel_season_setting()
    _downgrade_first_downloaded_at()
    _downgrade_move_causes()
    _downgrade_health_checks_and_creator_suggestions()
    _downgrade_collection_health()
    _downgrade_creator_ytdlp_options()
    _downgrade_refused_ytdlp_options()
    _downgrade_unplayable_formats()


def _drop_columns(table: str, *columns: str) -> None:
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table(table) as batch:
            for column in columns:
                batch.drop_column(column)
    else:
        for column in columns:
            op.drop_column(table, column)


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


# Media that yt-dlp only downloads with --allow-unplayable-formats.

def _upgrade_unplayable_formats() -> None:
    """Media that yt-dlp only downloads with --allow-unplayable-formats, for another reason than DRM."""
    op.add_column("media_items", sa.Column(
        "unplayable_formats", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="yt-dlp found no playable formats for the media for another reason than DRM",
    ))


def _downgrade_unplayable_formats() -> None:
    _drop_columns("media_items", "unplayable_formats")


# Your own yt-dlp options that VODLoft now refuses.

# yt-dlp's names of the options VODLoft started refusing in 0.10.1.
_REFUSED = frozenset({
    "test", "no_warnings", "hls_split_discontinuity", "ignore_no_formats_error", "download_ranges", "print_json",
    "matchtitle", "rejecttitle", "break_on_reject", "max_downloads", "remove_chapters", "updatetime", "ratelimit",
})
_NOTE = "# Turned off by VODLoft, which no longer takes this option here: "


def _refused(parser, line: str) -> bool:
    try:
        tokens = shlex.split(line, comments=True)
    except ValueError:
        return False
    for token in tokens:
        if token.startswith("--"):
            try:
                option = parser._long_opt[parser._match_long_opt(token.partition("=")[0])]
            except Exception:
                continue
        elif token.startswith("-") and len(token) > 1:
            option = parser._short_opt.get(token[:2])
            if option is None:
                continue
        else:
            continue
        if option.dest in _REFUSED:
            return True
    return False


def _turned_off(parser, text: str) -> str:
    return "\n".join(
        f"{_NOTE}{line}" if not line.lstrip().startswith("#") and _refused(parser, line) else line
        for line in text.split("\n")
    )


def _upgrade_refused_ytdlp_options() -> None:
    """VODLoft now refuses options that break a download (such as --test or --no-warnings) and options it has a
    setting of its own for (such as --limit-rate or --remove-chapters). A line with one of them would make every
    download of its collection fail, so the line becomes a comment: it stays visible in the options, and does
    nothing."""
    bind = op.get_bind()
    parser = create_parser()
    for table in ("settings", "collections"):
        rows = bind.execute(sa.text(f"SELECT id, ytdlp_options FROM {table} WHERE ytdlp_options <> ''")).all()
        for row_id, text in rows:
            changed = _turned_off(parser, text or "")
            if changed != text:
                bind.execute(sa.text(f"UPDATE {table} SET ytdlp_options = :text WHERE id = :id"),
                             {"text": changed, "id": row_id})


def _downgrade_refused_ytdlp_options() -> None:
    bind = op.get_bind()
    for table in ("settings", "collections"):
        rows = bind.execute(sa.text(f"SELECT id, ytdlp_options FROM {table} WHERE ytdlp_options LIKE :note"),
                            {"note": f"%{_NOTE}%"}).all()
        for row_id, text in rows:
            restored = "\n".join(line.removeprefix(_NOTE) for line in text.split("\n"))
            bind.execute(sa.text(f"UPDATE {table} SET ytdlp_options = :text WHERE id = :id"),
                         {"text": restored, "id": row_id})


# A creator's own yt-dlp options.

def _upgrade_creator_ytdlp_options() -> None:
    """A creator's own yt-dlp options, for every collection of the creator on a Site that takes yt-dlp options."""
    op.add_column("creators", sa.Column(
        "ytdlp_options", sa.Text(), nullable=False, server_default="",
        comment="Your own yt-dlp options for the creator's collections, after the yt-dlp Source's and before each collection's own",
    ))


def _downgrade_creator_ytdlp_options() -> None:
    _drop_columns("creators", "ytdlp_options")


# Collection health.

def _upgrade_collection_health() -> None:
    """Collections store their health: whether anything in them needs the user, and what, such as downloads that wait
    for the Move action. Home and the Library read it instead of working it out for every collection. A 0.10.0
    collection has nothing that waits yet; the nightly collection health check sets it right."""
    op.add_column("collections", sa.Column(
        "healthy", sa.Boolean(), nullable=False, server_default=sa.true(),
        comment="Whether nothing in it needs the user, as its health_issues say",
    ))
    op.add_column("collections", sa.Column(
        "health_issues", sa.JSON(), nullable=False, server_default="{}",
        comment="What it needs the user for, by the kind of issue, with how many things each concerns, such as moves: 3 "
                "downloads that wait for its Move action. Kept up to date as VODLoft works on it, and set right by the "
                "nightly collection health check",
    ))
    op.create_index("ix_collections_healthy", "collections", ["healthy"])


def _downgrade_collection_health() -> None:
    op.drop_index("ix_collections_healthy", table_name="collections")
    _drop_columns("collections", "health_issues", "healthy")


# The collection health check's checks and suggestions.

def _upgrade_health_checks_and_creator_suggestions() -> None:
    """The collection health check finds the creator behind collections, and the user can turn its checks off and put
    off its suggestions."""
    op.add_column("collections", sa.Column(
        "site_creator_ref", sa.String(), nullable=True,
        comment="The Site's id of the creator behind its link, as the collection health check found it, for suggesting "
                "to group a creator's collections; null when none was found or it has not been looked up",
    ))
    op.add_column("collections", sa.Column(
        "site_creator_url", sa.String(), nullable=True,
        comment="The link that site_creator_ref was looked up for: a link it no longer has is looked up again",
    ))
    op.create_index("ix_collections_site_creator_ref", "collections", ["site_creator_ref"])
    op.add_column("settings", sa.Column(
        "health_checks_off", sa.JSON(), nullable=False, server_default="[]",
        comment="The checks of the collection health check that the user turned off, by kind, such as creators",
    ))
    op.create_table(
        "health_dismissals",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(), nullable=False, comment="The check that made the suggestion, such as creators"),
        sa.Column("subject", sa.String(), nullable=False, comment=(
            "What the suggestion is about, within its check, such as a creator's Site key and id: youtube:UC123"
        )),
        sa.Column("until", sa.DateTime(timezone=True), nullable=True, comment=(
            "Until when it is put off, after which it shows again; null when dismissed for good"
        )),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("kind", "subject", name="uq_health_dismissal"),
    )


def _downgrade_health_checks_and_creator_suggestions() -> None:
    op.drop_table("health_dismissals")
    op.drop_index("ix_collections_site_creator_ref", table_name="collections")
    _drop_columns("settings", "health_checks_off")
    _drop_columns("collections", "site_creator_url", "site_creator_ref")


# Why downloads wait for the Move action.

def _upgrade_move_causes() -> None:
    """Collections store the setting changes that put their downloads in another season, which the Move dialog shows.
    A 0.10.0 collection has none recorded."""
    op.add_column("collections", sa.Column(
        "move_causes", sa.JSON(), nullable=False, server_default="[]",
        comment="The setting changes that put its downloads in another season, which wait for its Move action: each "
                "setting as it was before and is now, by where it is changed, such as its Seasons dialog. Empty once "
                "nothing waits, or when none was recorded",
    ))


def _downgrade_move_causes() -> None:
    _drop_columns("collections", "move_causes")


# When each download first had a file.

def _upgrade_first_downloaded_at() -> None:
    """When each download first had a file, kept when the file is downloaded again: the earliest completed attempt in
    the download's history, or its latest download when that is earlier (an adopted file's own time) or the history
    has none."""
    op.add_column("media_downloads", sa.Column(
        "first_downloaded_at", sa.DateTime(timezone=True), nullable=True,
        comment="When this download first had a file; unlike downloaded_at, a new download keeps it",
    ))
    op.execute(sa.text("""
        UPDATE media_downloads SET first_downloaded_at = (
            SELECT MIN(h.occurred_at) FROM media_download_history h
            WHERE h.media_download_id = media_downloads.id AND h.action = 'completed'
        )
    """))
    op.execute(sa.text("""
        UPDATE media_downloads SET first_downloaded_at = downloaded_at
        WHERE downloaded_at IS NOT NULL
          AND (first_downloaded_at IS NULL OR downloaded_at < first_downloaded_at)
    """))


def _downgrade_first_downloaded_at() -> None:
    _drop_columns("media_downloads", "first_downloaded_at")


# How a channel collection groups its own videos.

_channel_collections = sa.table(
    "collections",
    sa.column("id", sa.Integer), sa.column("kind", sa.String), sa.column("link_seasons", sa.String),
    sa.column("loose_videos", sa.String), sa.column("channel_season", sa.String),
)


def _upgrade_one_channel_season_setting() -> None:
    """What the channel season held (``channel_season``: everything or unlisted) and where the videos in no playlist
    went (``loose_videos``: one_season or by_year) were two settings of one choice. They are one now,
    ``loose_videos``: everything, one season with every video of the channel; one_season, one season of what is in no
    playlist; or by_year. A channel collection whose playlists are not seasons put its videos in a season per year, so
    it keeps that."""
    bind = op.get_bind()
    table = _channel_collections
    rows = bind.execute(sa.select(
        table.c.id, table.c.link_seasons, table.c.loose_videos, table.c.channel_season,
    ).where(table.c.kind == "channel")).all()
    for row in rows:
        if row.link_seasons == "off" or row.loose_videos == "by_year":
            grouping = "by_year"
        else:
            grouping = "everything" if row.channel_season == "everything" else "one_season"
        bind.execute(table.update().where(table.c.id == row.id).values(loose_videos=grouping))
    _drop_columns("collections", "channel_season")


def _downgrade_one_channel_season_setting() -> None:
    op.add_column("collections", sa.Column(
        "channel_season", sa.String(), nullable=False, server_default="unlisted",
        comment="What the channel season holds: everything, every video of the feeds, or unlisted, those in no list",
    ))
    table = _channel_collections
    op.get_bind().execute(table.update().where(table.c.loose_videos == "everything").values(
        channel_season="everything", loose_videos="one_season",
    ))


# Odysee's Site key is lbry.

_OLD_ODYSEE, _LBRY = "odysee", "lbry"
_SITE_REFERRING = ("collections", "media_items_video", "creator_accounts", "collection_lists")


def _upgrade_odysee_site_is_lbry() -> None:
    """Odysee's contract went by the key odysee, while every Odysee link a Site was made from got the key lbry, the
    yt-dlp module that reads them. Only a Site added by Odysee's home page got the key odysee. Its collections, videos,
    creators, lists and Local Media Profile choices move to the lbry Site, which takes the odysee Site's place."""
    bind = op.get_bind()
    sites = sa.table(
        "sites", sa.column("key", sa.String), sa.column("name", sa.String), sa.column("domains", sa.JSON),
        sa.column("preferred_source_key", sa.String), sa.column("position", sa.Integer),
        sa.column("downloads_paused_until", sa.DateTime),
    )
    profiles = sa.table("local_media_profiles", sa.column("id", sa.Integer), sa.column("site_keys", sa.JSON))
    old = bind.execute(sa.select(sites).where(sites.c.key == _OLD_ODYSEE)).mappings().first()
    if old is None:
        return
    new = bind.execute(sa.select(sites).where(sites.c.key == _LBRY)).mappings().first()
    if new is None:
        bind.execute(sites.insert().values({**old, "key": _LBRY, "name": "Odysee"}))
    else:
        new_domains = list(_json(new["domains"]) or [])
        domains = new_domains + [d for d in (_json(old["domains"]) or []) if d not in new_domains]
        bind.execute(sites.update().where(sites.c.key == _LBRY).values(name="Odysee", domains=domains))
    for name in _SITE_REFERRING:
        referring = sa.table(name, sa.column("site_key", sa.String))
        bind.execute(referring.update().where(referring.c.site_key == _OLD_ODYSEE).values(site_key=_LBRY))
    for profile in bind.execute(sa.select(profiles.c.id, profiles.c.site_keys)).all():
        keys = list(_json(profile.site_keys) or [])
        if _OLD_ODYSEE in keys:
            moved = list(dict.fromkeys(_LBRY if key == _OLD_ODYSEE else key for key in keys))
            bind.execute(profiles.update().where(profiles.c.id == profile.id).values(site_keys=moved))
    bind.execute(sites.delete().where(sites.c.key == _OLD_ODYSEE))


# Each of a collection's sources has a choice of its own.

_source_collections = sa.table(
    "collections",
    sa.column("id", sa.Integer), sa.column("link_seasons", sa.String), sa.column("list_layout", sa.String),
    sa.column("outside_videos", sa.String), sa.column("loose_videos", sa.String), sa.column("new_lists", sa.JSON),
)
_collection_lists = sa.table(
    "collection_lists",
    sa.column("collection_id", sa.Integer), sa.column("enabled", sa.Boolean), sa.column("status", sa.String),
    sa.column("as_season", sa.Boolean), sa.column("added_by_user", sa.Boolean),
)
_LINK_SEASONS = {"all": "on", "selected": "on"}


def _upgrade_each_source_its_own_choice() -> None:
    """Every list of a collection is a season of its own, part of the collection, or off, and so is every feed of its
    channel.

    Lists were in by one of two settings: every list (``link_seasons`` all) or the ones the user picked (selected).
    Now a collection's lists are simply on or off (``link_seasons`` on), and each list says what it is. A collection
    that had every list in has each of them on, and takes new ones the same way.

    A collection that laid its lists out by year (``list_layout`` by_year) includes its lists as part of the
    collection, with every video in a season per year: what is in none of its lists too, when it has videos of its
    own.

    A feed of a channel collection can be a season of its own: ``feed_seasons`` holds the feeds that are, with their
    season. A list remembers its type, such as an album or a playlist on SoundCloud, once VODLoft lists it again."""
    bind = op.get_bind()
    table, lists = _source_collections, _collection_lists
    rows = bind.execute(sa.select(
        table.c.id, table.c.link_seasons, table.c.list_layout, table.c.outside_videos, table.c.new_lists,
    )).all()
    for row in rows:
        values: dict = {}
        only = row.outside_videos == "only"
        by_year = row.list_layout == "by_year" and row.link_seasons != "off"
        if row.link_seasons == "all":
            # Every list was in; new ones came in the same way. Lists laid out by year beside videos of the
            # collection's own were part of it, not seasons.
            as_season = only or not by_year
            bind.execute(lists.update().where(
                lists.c.collection_id == row.id, lists.c.added_by_user.is_(False),
            ).values(enabled=True, status="known", as_season=as_season))
            action = "add" if as_season else "contents"
            values["new_lists"] = {key: action for key in (_json(row.new_lists) or {})}
        if by_year:
            bind.execute(lists.update().where(lists.c.collection_id == row.id).values(as_season=False))
            values["loose_videos"] = "by_year"
        if row.link_seasons in _LINK_SEASONS:
            values["link_seasons"] = _LINK_SEASONS[row.link_seasons]
        if values:
            bind.execute(table.update().where(table.c.id == row.id).values(**values))
    _drop_columns("collections", "list_layout")
    op.add_column("collections", sa.Column(
        "feed_seasons", sa.JSON(), nullable=False, server_default="{}",
        comment="The feeds of the channel that are a season of their own, by ref, with their season's id once it has "
                "one, which lists or other feeds may share",
    ))
    op.add_column("collection_lists", sa.Column(
        "type_key", sa.String(), nullable=True,
        comment="The key of the list's type on its Site, such as album or playlist, once VODLoft listed it",
    ))


def _downgrade_each_source_its_own_choice() -> None:
    _drop_columns("collections", "feed_seasons")
    _drop_columns("collection_lists", "type_key")
    op.add_column("collections", sa.Column("list_layout", sa.String(), nullable=False, server_default="season_each"))
    table = _source_collections
    op.get_bind().execute(table.update().where(table.c.link_seasons == "on").values(link_seasons="selected"))


# Never give a deleted record's id to a new one.

# Every table whose own integer id SQLite hands out. Tables of a subtype share the id of their parent's row.
_TABLES = (
    "collection_lists", "collection_local_assets", "collections", "creator_accounts", "creators",
    "custom_index_states", "download_profile_filters", "download_profiles", "existing_file_scans",
    "health_dismissals", "import_links", "import_runs", "import_steps", "local_media_profiles",
    "media_download_assets", "media_download_history", "media_downloads", "media_items", "metadata",
    "movie_extra_sources", "notification_deliveries", "notification_destinations", "notification_events",
    "notification_rules", "push_subscriptions", "push_vapid_keys", "quick_download_history", "seasons", "settings",
    "stream_profiles", "task_definitions", "task_operation_dependencies", "task_operation_targets", "task_runs",
    "task_schedules", "users",
)

_CREATE = re.compile(r'^\s*CREATE\s+TABLE\s+(?:"[^"]+"|\S+)\s*\(', re.IGNORECASE)
_ID_COLUMN = re.compile(r'(\(\s*|,\s*)("?id"?\s+INTEGER)\b((?:\s+NOT\s+NULL)?)(\s+PRIMARY\s+KEY)?', re.IGNORECASE)
_TABLE_KEY = re.compile(r',\s*(?:CONSTRAINT\s+(?:"[^"]+"|\S+)\s+)?PRIMARY\s+KEY\s*\(\s*"?id"?\s*\)', re.IGNORECASE)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _with_autoincrement(table: str, sql: str, new_name: str) -> str:
    """The table's own CREATE TABLE, named ``new_name``, with AUTOINCREMENT on its id."""
    sql, created = _CREATE.subn(f"CREATE TABLE {_quote(new_name)} (", sql, count=1)
    id_column = _ID_COLUMN.search(sql)
    if not created or id_column is None:
        raise RuntimeError(f"Cannot find the id of table {table} in: {sql}")
    if not id_column.group(4):
        sql, keys = _TABLE_KEY.subn("", sql)
        if keys != 1:
            raise RuntimeError(f"Cannot find the primary key of table {table} in: {sql}")
        id_column = _ID_COLUMN.search(sql)
    start, end = id_column.span()
    return (
        sql[:start] + id_column.group(1) + id_column.group(2) + id_column.group(3)
        + " PRIMARY KEY AUTOINCREMENT" + sql[end:]
    )


_AUTOINCREMENT_ID = re.compile(r'("?id"?\s+INTEGER\s+NOT\s+NULL)\s+PRIMARY\s+KEY\s+AUTOINCREMENT', re.IGNORECASE)


def _without_autoincrement(table: str, sql: str, new_name: str) -> str:
    """The table's CREATE TABLE as the migrations before this one left it: its id a plain named primary key."""
    sql, created = _CREATE.subn(f"CREATE TABLE {_quote(new_name)} (", sql, count=1)
    sql, ids = _AUTOINCREMENT_ID.subn(r"\1", sql, count=1)
    if not created or not ids:
        raise RuntimeError(f"Cannot find the id of table {table} in: {sql}")
    end = sql.rindex(")")
    return sql[:end].rstrip() + f", \n\tCONSTRAINT pk_{table} PRIMARY KEY (id)\n" + sql[end:]


def _rebuild(table: str, rewrite, *, done) -> None:
    """Build ``table`` again from its own SQL as ``rewrite`` changes it, with its rows, indexes and triggers."""
    bind = op.get_bind()
    sql = bind.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).scalar_one_or_none()
    if sql is None or done(sql):
        return
    # Indexes made for UNIQUE constraints have no SQL of their own and come back with the table.
    others = bind.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE tbl_name = ? AND type IN ('index', 'trigger') AND sql IS NOT NULL",
        (table,),
    ).scalars().all()
    columns = ", ".join(_quote(row[1]) for row in bind.exec_driver_sql(f"PRAGMA table_info({_quote(table)})"))
    new_name = f"_rebuilt_{table}"

    bind.exec_driver_sql(rewrite(table, sql, new_name))
    # Rows keep their ids; with AUTOINCREMENT, SQLite then counts on from the highest of them.
    bind.exec_driver_sql(f"INSERT INTO {_quote(new_name)} ({columns}) SELECT {columns} FROM {_quote(table)}")
    bind.exec_driver_sql(f"DROP TABLE {_quote(table)}")
    bind.exec_driver_sql(f"ALTER TABLE {_quote(new_name)} RENAME TO {_quote(table)}")
    for other in others:
        bind.exec_driver_sql(other)


def _has_autoincrement(sql: str) -> bool:
    return re.search(r"\bAUTOINCREMENT\b", sql, re.IGNORECASE) is not None


def _upgrade_never_reuse_ids() -> None:
    """SQLite gives a new row the highest id in its table plus one, so the id of the record deleted last came back
    for the next one: a new collection could get the id of a deleted collection. A table whose id says AUTOINCREMENT
    never hands out an id twice. SQLite cannot add that to a table, so each table with an id of its own is built again
    from the SQL it was made with, with AUTOINCREMENT on its id, and keeps its rows, its indexes and the highest id it
    gave so far. PostgreSQL never reuses an id, so this changes nothing there."""
    if op.get_bind().dialect.name != "sqlite":
        return
    for table in _TABLES:
        _rebuild(table, _with_autoincrement, done=_has_autoincrement)


def _downgrade_never_reuse_ids() -> None:
    if op.get_bind().dialect.name != "sqlite":
        return
    for table in _TABLES:
        _rebuild(table, _without_autoincrement, done=lambda sql: not _has_autoincrement(sql))


# Each user's order for the collections on a creator page.

def _upgrade_creator_page_collection_sort() -> None:
    """Each user's order for the collections on a creator page, apart from the Library's."""
    op.add_column("users", sa.Column(
        "creator_collection_sort", sa.String(), nullable=False, server_default="recently_used",
        comment="How the user lists a creator page's Collections: recently_used, often_used, name, release_date or added_at",
    ))
    op.add_column("users", sa.Column(
        "creator_collection_sort_reversed", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="Whether the user turned that order around",
    ))


def _downgrade_creator_page_collection_sort() -> None:
    _drop_columns("users", "creator_collection_sort_reversed", "creator_collection_sort")


# Tiers creators set up themselves on a Site.

def _upgrade_creator_tiers() -> None:
    """Tiers creators set up themselves on a Site, such as Patreon's, each with an id of VODLoft's own. Media that
    needs one points to it. Media that pointed to a Patreon pledge by its amount (keys starting with ``pledge-``)
    needs any patron's access until VODLoft looks it up again."""
    op.create_table(
        "creator_tiers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("site_key", sa.String(), nullable=False, comment="The key of the Site the tier is on"),
        sa.Column("site_tier_id", sa.String(), nullable=False, comment="The Site's own id of the tier"),
        sa.Column("name", sa.String(), nullable=True, comment="What the creator calls the tier; None until VODLoft learns it"),
        sa.Column("amount", sa.String(), nullable=True, comment='What the tier costs, as people write it, such as "$5"'),
        sa.Column(
            "rank", sa.Integer(), nullable=True,
            comment="Where the tier stands among the creator's tiers, such as its price in cents: a tier gives what a lower one gives",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_creator_tiers"),
        sa.UniqueConstraint("site_key", "site_tier_id", name="uq_creator_tiers_site_key"),
        sqlite_autoincrement=True,
    )
    column = sa.Column(
        "creator_tier_id", sa.Integer(), nullable=True,
        comment="The creator's tier the media needs, when ``access`` is a tier creators on the Site set up themselves",
    )
    if op.get_bind().dialect.name == "sqlite":
        # SQLite adds a reference by rebuilding the table, which keeps its AUTOINCREMENT id.
        with op.batch_alter_table("media_items", recreate="always", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.add_column(column)
            batch.create_foreign_key(
                "fk_media_items_creator_tier_id_creator_tiers", "creator_tiers", ["creator_tier_id"], ["id"], ondelete="SET NULL",
            )
    else:
        op.add_column("media_items", column)
        op.create_foreign_key(
            "fk_media_items_creator_tier_id_creator_tiers", "media_items", "creator_tiers", ["creator_tier_id"], ["id"],
            ondelete="SET NULL",
        )
    op.create_index("ix_media_items_creator_tier_id", "media_items", ["creator_tier_id"])
    op.execute("UPDATE media_items SET access = 'members' WHERE access LIKE 'pledge-%'")


def _downgrade_creator_tiers() -> None:
    op.drop_index("ix_media_items_creator_tier_id", table_name="media_items")
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("media_items", recreate="always", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.drop_constraint("fk_media_items_creator_tier_id_creator_tiers", type_="foreignkey")
            batch.drop_column("creator_tier_id")
    else:
        op.drop_constraint("fk_media_items_creator_tier_id_creator_tiers", "media_items", type_="foreignkey")
        op.drop_column("media_items", "creator_tier_id")
    op.drop_table("creator_tiers")


# Fingerprints of the metadata VODLoft last wrote.

def _upgrade_metadata_fingerprints() -> None:
    """Fingerprints of the metadata VODLoft last wrote completely to a downloaded file: its tags and its NFO, so that
    rewriting metadata only writes what changes. Files downloaded before them have none, and are written once."""
    op.add_column("media_downloads", sa.Column(
        "tags_fingerprint", sa.String(length=64), nullable=True,
        comment='The fingerprint of the tags VODLoft last embedded in the file, "none" when it embedded none; None when unknown',
    ))
    op.add_column("media_downloads", sa.Column(
        "nfo_fingerprint", sa.String(length=64), nullable=True,
        comment='The fingerprint of the NFO VODLoft last wrote beside the file, "none" when it wrote none; None when unknown',
    ))


def _downgrade_metadata_fingerprints() -> None:
    _drop_columns("media_downloads", "nfo_fingerprint", "tags_fingerprint")
