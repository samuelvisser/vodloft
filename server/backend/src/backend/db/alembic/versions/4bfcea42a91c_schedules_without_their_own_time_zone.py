"""Schedules no longer keep a time zone of their own

Revision ID: 4bfcea42a91c
Revises: ad6c8a25effc
Create Date: 2026-12-19

A stored schedule could name its own time zone in its trigger's arguments, which VODLoft has ignored for a long
time: every schedule runs in VODLoft's own time zone. The key is removed from the stored arguments, so the scheduler
no longer has to leave it out.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "4bfcea42a91c"
down_revision = "ad6c8a25effc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    schedules = sa.table("task_schedules", sa.column("id", sa.Integer()), sa.column("trigger_args", sa.JSON()))
    connection = op.get_bind()
    for schedule_id, trigger_args in connection.execute(sa.select(schedules.c.id, schedules.c.trigger_args)).all():
        if isinstance(trigger_args, dict) and "timezone" in trigger_args:
            kept = {key: value for key, value in trigger_args.items() if key != "timezone"}
            connection.execute(schedules.update().where(schedules.c.id == schedule_id).values(trigger_args=kept))


def downgrade() -> None:
    # A schedule without a time zone of its own already ran in VODLoft's.
    pass
