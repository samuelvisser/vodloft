"""Give every Twitch channel collection the one link of the channel's Videos page.

Revision ID: 38825ebb4254
Revises: 63c37d1837f0
Create Date: 2026-12-28

Twitch's Videos page shows all of a channel's videos without a filter, and ``?filter=all`` gives the same videos, so
VODLoft now keeps a channel's collection as ``https://www.twitch.tv/<channel>/videos``, the channel's name in lower
case, and calls the feed of its videos ``videos``. Collections, their links and their settings of the feed get that
link and that name here, so that adding the same channel again is known to be the same collection. Another filter,
such as only past broadcasts, is a page of its own and stays as it is.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

import sqlalchemy as sa
from alembic import op


revision = "38825ebb4254"
down_revision = "63c37d1837f0"
branch_labels = None
depends_on = None

_OLD_FEED = "videos?filter=all"
_FEED = "videos"
_VIDEOS = re.compile(r"^https?://(?:(?:www|m|go)\.)?twitch\.tv/([A-Za-z0-9_]{2,25})/videos/?$", re.IGNORECASE)
# Twitch's own pages, which are no channel's.
_OWN_PAGES = frozenset({"videos", "collections", "directory", "search", "settings", "p", "team", "user", "embed"})


def _channel_link(url: str | None) -> str | None:
    """The one link of a channel's Videos page of all its videos; None for any other link."""
    if not url:
        return None
    parts = urlsplit(url)
    found = _VIDEOS.match(f"{parts.scheme}://{parts.netloc}{parts.path}")
    if found is None or found.group(1).lower() in _OWN_PAGES:
        return None
    if parse_qs(parts.query).get("filter", ["all"])[0] != "all":
        return None
    return f"https://www.twitch.tv/{found.group(1).lower()}/videos"


def _renamed_feeds(value):
    """A collection's feeds, or its feeds' seasons, with the feed of its videos under its new name."""
    if isinstance(value, list):
        return [_FEED if ref == _OLD_FEED else ref for ref in value]
    if isinstance(value, dict):
        return {(_FEED if ref == _OLD_FEED else ref): season for ref, season in value.items()}
    return value


def _renamed_causes(causes):
    """The setting changes waiting for a Move, with the feeds they name under their new names."""
    if not isinstance(causes, list):
        return causes
    renamed = []
    for cause in causes:
        if isinstance(cause, dict):
            cause = {key: _renamed_feeds(value) if isinstance(value, list) else value for key, value in cause.items()}
        renamed.append(cause)
    return renamed


def upgrade() -> None:
    connection = op.get_bind()
    collections = sa.table(
        "collections", sa.column("id", sa.Integer()), sa.column("site_key", sa.String()),
        sa.column("site_ref", sa.String()), sa.column("sharing_url", sa.String()), sa.column("feeds", sa.JSON()),
        sa.column("feed_seasons", sa.JSON()), sa.column("move_causes", sa.JSON()),
    )
    lists = sa.table("collection_lists", sa.column("id", sa.Integer()), sa.column("url", sa.String()))

    rows = connection.execute(sa.select(
        collections.c.id, collections.c.site_ref, collections.c.sharing_url, collections.c.feeds,
        collections.c.feed_seasons, collections.c.move_causes,
    ).where(collections.c.site_key == "twitch")).all()
    refs = {row.site_ref for row in rows}
    links = set(connection.execute(sa.select(collections.c.sharing_url).where(collections.c.sharing_url.is_not(None))).scalars())
    for row in rows:
        values = {}
        link = _channel_link(row.sharing_url)
        # The same channel added twice, through two of its links, keeps both links: the database takes a link once.
        if link is not None and link != row.sharing_url and link not in links:
            links.discard(row.sharing_url)
            links.add(link)
            values["sharing_url"] = link
        # The Site's id of a channel's collection is the channel's name as its link spelled it.
        if link is not None and row.site_ref and row.site_ref != row.site_ref.lower() and row.site_ref.lower() not in refs:
            refs.discard(row.site_ref)
            refs.add(row.site_ref.lower())
            values["site_ref"] = row.site_ref.lower()
        for column in ("feeds", "feed_seasons"):
            renamed = _renamed_feeds(getattr(row, column))
            if renamed != getattr(row, column):
                values[column] = renamed
        causes = _renamed_causes(row.move_causes)
        if causes != row.move_causes:
            values["move_causes"] = causes
        if values:
            connection.execute(collections.update().where(collections.c.id == row.id).values(**values))

    for list_id, url in connection.execute(sa.select(lists.c.id, lists.c.url).where(lists.c.url.like("%twitch.tv/%"))).all():
        link = _channel_link(url)
        if link is not None and link != url:
            connection.execute(lists.update().where(lists.c.id == list_id).values(url=link))


def downgrade() -> None:
    # The new link and the new name of the feed list the same videos; an older VODLoft reads the link as it is.
    connection = op.get_bind()
    collections = sa.table(
        "collections", sa.column("id", sa.Integer()), sa.column("site_key", sa.String()),
        sa.column("feeds", sa.JSON()), sa.column("feed_seasons", sa.JSON()),
    )
    for collection_id, feeds, feed_seasons in connection.execute(sa.select(
        collections.c.id, collections.c.feeds, collections.c.feed_seasons,
    ).where(collections.c.site_key == "twitch")).all():
        def old(value):
            if isinstance(value, list):
                return [_OLD_FEED if ref == _FEED else ref for ref in value]
            if isinstance(value, dict):
                return {(_OLD_FEED if ref == _FEED else ref): season for ref, season in value.items()}
            return value
        if old(feeds) != feeds or old(feed_seasons) != feed_seasons:
            connection.execute(collections.update().where(collections.c.id == collection_id).values(
                feeds=old(feeds), feed_seasons=old(feed_seasons),
            ))
