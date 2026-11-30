"""Home's Needs attention is made of attention states only.

Revision ID: ffabbe4bfebc
Revises: bcec37451c0d
Create Date: 2026-11-30

What a collection stored about its own health (downloads that wait to be moved, lists that wait for a choice) becomes
open attention states, and so do the creator suggestions the user put off. The collection health columns and the
health_dismissals table go. The texts are short until the next collection health check writes them in full.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "ffabbe4bfebc"
down_revision = "bcec37451c0d"
branch_labels = None
depends_on = None

_FOREVER = datetime(9999, 1, 1, tzinfo=timezone.utc)
"""A dismissal for good: the put-off time that never comes."""

_collections = sa.table(
    "collections",
    sa.column("id", sa.Integer()), sa.column("slug", sa.String()), sa.column("title", sa.String()),
    sa.column("health_issues", sa.JSON()),
)
_lists = sa.table(
    "collection_lists",
    sa.column("id", sa.Integer()), sa.column("collection_id", sa.Integer()), sa.column("title", sa.String()),
    sa.column("status", sa.String()),
)
_dismissals = sa.table(
    "health_dismissals",
    sa.column("kind", sa.String()), sa.column("subject", sa.String()), sa.column("until", sa.DateTime(timezone=True)),
)
_states = sa.table(
    "attention_states",
    sa.column("kind", sa.String()), sa.column("subject_key", sa.String()), sa.column("collection_id", sa.Integer()),
    sa.column("title", sa.String()), sa.column("body", sa.Text()), sa.column("url", sa.String()),
    sa.column("data", sa.JSON()), sa.column("opened_at", sa.DateTime(timezone=True)),
    sa.column("put_off_until", sa.DateTime(timezone=True)), sa.column("resolved_at", sa.DateTime(timezone=True)),
)


def _json(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


def _drop_columns(table: str, *columns: str) -> None:
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table(table, table_kwargs={"sqlite_autoincrement": True}) as batch:
            for column in columns:
                batch.drop_column(column)
    else:
        for column in columns:
            op.drop_column(table, column)


def upgrade() -> None:
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    states = []
    for collection_id, slug, title, issues in bind.execute(sa.select(
        _collections.c.id, _collections.c.slug, _collections.c.title, _collections.c.health_issues,
    )):
        issues = _json(issues)
        state = {"collection_id": collection_id, "body": "", "opened_at": now}
        if issues.get("moves"):
            count = int(issues["moves"])
            states.append({
                **state, "kind": "moves_waiting", "subject_key": f"collection:{collection_id}",
                "title": f"{count} to move in {title}"[:255], "url": f"/collection/{slug}?move=1",
                "data": {"count": count},
            })
        if issues.get("new_lists"):
            names = list(bind.scalars(sa.select(_lists.c.title).where(
                _lists.c.collection_id == collection_id, _lists.c.status == "new",
            ).order_by(_lists.c.id)))
            states.append({
                **state, "kind": "new_lists_found", "subject_key": f"collection:{collection_id}",
                "title": f"New lists for {title}"[:255], "url": f"/edit-collection/{collection_id}?seasons=1",
                "data": {"count": len(names) or int(issues["new_lists"]), "lists": names},
            })
    for subject, until in bind.execute(sa.select(_dismissals.c.subject, _dismissals.c.until).where(
        _dismissals.c.kind == "creators",
    )):
        states.append({
            "kind": "creators_to_group", "subject_key": subject[:128], "collection_id": None,
            "title": "Group a creator's collections", "body": "", "url": None, "data": {}, "opened_at": now,
            "put_off_until": until or _FOREVER,
        })
    if states:
        bind.execute(_states.insert(), [{"put_off_until": None, **state} for state in states])

    op.drop_index("ix_collections_healthy", table_name="collections")
    _drop_columns("collections", "health_issues", "healthy")
    op.drop_table("health_dismissals")


def downgrade() -> None:
    op.create_table(
        "health_dismissals",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("kind", "subject", name="uq_health_dismissal"),
    )
    op.add_column("collections", sa.Column("healthy", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("collections", sa.Column("health_issues", sa.JSON(), nullable=False, server_default="{}"))
    op.create_index("ix_collections_healthy", "collections", ["healthy"])
    bind = op.get_bind()
    for kind, subject, until in bind.execute(sa.select(
        _states.c.kind, _states.c.subject_key, _states.c.put_off_until,
    ).where(_states.c.resolved_at.is_(None), _states.c.put_off_until.is_not(None))):
        if kind == "creators_to_group":
            bind.execute(_dismissals.insert().values(
                kind="creators", subject=subject, until=None if until.year >= 9999 else until,
            ))
    bind.execute(_states.delete().where(_states.c.kind.in_(("moves_waiting", "new_lists_found", "creators_to_group"))))
