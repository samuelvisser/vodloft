"""Toasts are events for one person.

Revision ID: 58a70dd25daf
Revises: ffabbe4bfebc
Create Date: 2026-11-30

How an action someone started ended is an event of theirs, shown as a toast until they saw it, instead of a flag on
the action. An import remembers who started it, so its file scans can tell them when they are done.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "58a70dd25daf"
down_revision = "ffabbe4bfebc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notification_events", sa.Column(
        "toast_seen_at", sa.DateTime(timezone=True), nullable=True,
        comment="When its person saw it as a toast, for a kind that shows as one",
    ))
    started_by = sa.Column(
        "started_by_id", sa.Integer(), nullable=True, comment="Who started it, to tell them when its file scans are done",
    )
    op.drop_index("ix_task_operations_notification_seen_at", table_name="task_operations")
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("import_runs", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.add_column(started_by)
            batch.create_foreign_key("fk_import_runs_started_by_id_users", "users", ["started_by_id"], ["id"], ondelete="SET NULL")
        with op.batch_alter_table("task_operations") as batch:
            batch.drop_column("notification_seen_at")
    else:
        op.add_column("import_runs", started_by)
        op.create_foreign_key(
            "fk_import_runs_started_by_id_users", "import_runs", "users", ["started_by_id"], ["id"], ondelete="SET NULL",
        )
        op.drop_column("task_operations", "notification_seen_at")


def downgrade() -> None:
    op.add_column("task_operations", sa.Column("notification_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_task_operations_notification_seen_at", "task_operations", ["notification_seen_at"])
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("import_runs", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.drop_constraint("fk_import_runs_started_by_id_users", type_="foreignkey")
            batch.drop_column("started_by_id")
        with op.batch_alter_table("notification_events", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.drop_column("toast_seen_at")
    else:
        op.drop_constraint("fk_import_runs_started_by_id_users", "import_runs", type_="foreignkey")
        op.drop_column("import_runs", "started_by_id")
        op.drop_column("notification_events", "toast_seen_at")
