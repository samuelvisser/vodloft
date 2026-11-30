"""Rules can hear about a whole severity, and remind daily of what stays open.

Revision ID: 7d2b9e41c6a3
Revises: 58a70dd25daf
Create Date: 2026-11-30

The default rules that each pushed one kind of problem, or the new playlist question, to administrators become two:
"any problem" and "VODLoft needs a choice". An installation that still has every one of them as it came gets the two
new rules in their place. One that changed or deleted any of them keeps them as its own rules, and gets the new ones
switched off, so nothing it chose changes. A rule may also send again, every day, what is still open on Home.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "7d2b9e41c6a3"
down_revision = "58a70dd25daf"
branch_labels = None
depends_on = None

_rules = sa.table(
    "notification_rules",
    sa.column("id", sa.Integer()), sa.column("position", sa.Integer()), sa.column("user_id", sa.Integer()),
    sa.column("personal", sa.Boolean()), sa.column("default_key", sa.String()), sa.column("enabled", sa.Boolean()),
    sa.column("event", sa.String()), sa.column("collection_scope", sa.String()), sa.column("collection_ids", sa.JSON()),
    sa.column("push", sa.Boolean()), sa.column("destination_ids", sa.JSON()), sa.column("delivery", sa.String()),
    sa.column("summary_time", sa.String()), sa.column("remind_daily", sa.Boolean()),
)

_MERGED = (
    ("problems", "any_problem", ("download_failed", "sign_in_needed", "disk_almost_full", "task_failing",
                                 "destination_failing")),
    ("choices", "any_needs_you", ("new_lists_found",)),
)
"""Each new default rule, what it hears about, and the old default rules it takes the place of."""


def _as_it_came(row) -> bool:
    return (
        row.enabled and row.push and not row.destination_ids and row.delivery == "now"
        and row.collection_scope == "any" and row.event == row.default_key
    )


def upgrade() -> None:
    op.add_column("notification_rules", sa.Column(
        "remind_daily", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="Also send a reminder every day while something it sent stays open on Home",
    ))
    op.add_column("notification_events", sa.Column(
        "reminder", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="A reminder that a state is still open; only rules that remind send it",
    ))
    op.add_column("attention_states", sa.Column(
        "reminded_at", sa.DateTime(timezone=True), nullable=True,
        comment="When rules that remind daily last sent it again",
    ))

    bind = op.get_bind()
    shared = _rules.c.personal.is_(False)
    if not bind.scalar(sa.select(sa.func.count()).select_from(_rules).where(shared, _rules.c.default_key.is_not(None))):
        # A fresh installation gets its default rules from the initial seed.
        return
    for key, event, old_keys in _MERGED:
        old = list(bind.execute(sa.select(_rules).where(shared, _rules.c.default_key.in_(old_keys))))
        position = min((row.position for row in old), default=None)
        if position is None:
            position = (bind.scalar(sa.select(sa.func.max(_rules.c.position)).where(shared)) or 0) + 1
        untouched = len(old) == len(old_keys) and all(_as_it_came(row) for row in old)
        if untouched:
            bind.execute(_rules.delete().where(_rules.c.id.in_([row.id for row in old])))
        else:
            bind.execute(_rules.update().where(_rules.c.id.in_([row.id for row in old])).values(default_key=None))
        bind.execute(_rules.insert().values(
            position=position, user_id=None, personal=False, default_key=key, enabled=untouched, event=event,
            collection_scope="any", collection_ids=[], push=True, destination_ids=[], delivery="now",
            summary_time="08:00", remind_daily=False,
        ))


def downgrade() -> None:
    bind = op.get_bind()
    shared = _rules.c.personal.is_(False)
    for key, _event, old_keys in _MERGED:
        new = bind.execute(sa.select(_rules).where(shared, _rules.c.default_key == key)).first()
        if new is None:
            continue
        bind.execute(_rules.delete().where(_rules.c.id == new.id))
        kept = set(bind.scalars(sa.select(_rules.c.event).where(shared, _rules.c.event.in_(old_keys))))
        for offset, old_key in enumerate(old_keys):
            if old_key in kept:
                continue
            bind.execute(_rules.insert().values(
                position=new.position + offset, user_id=None, personal=False, default_key=old_key,
                enabled=new.enabled, event=old_key, collection_scope="any", collection_ids=[], push=new.push,
                destination_ids=[], delivery="now", summary_time="08:00", remind_daily=False,
            ))
    bind.execute(_rules.delete().where(_rules.c.event.in_(("any_problem", "any_needs_you", "any_tip"))))
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("attention_states", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.drop_column("reminded_at")
        with op.batch_alter_table("notification_events", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.drop_column("reminder")
        with op.batch_alter_table("notification_rules", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.drop_column("remind_daily")
    else:
        op.drop_column("attention_states", "reminded_at")
        op.drop_column("notification_events", "reminder")
        op.drop_column("notification_rules", "remind_daily")
