"""Forget the two debug tasks VODLoft no longer has.

Revision ID: c304d5b54c31
Revises: 7efb4511f16a
Create Date: 2026-12-19

debug_ep_details printed The Daily Wire's raw episode details, and trigger_task_worker started a scan of collection 2;
both came from WireLoft and are gone. Their task definitions, runs and schedules go with them. Foreign keys are off
while SQLite migrates, so each table is cleared in turn.
"""
from __future__ import annotations

from alembic import op


revision = "c304d5b54c31"
down_revision = "7efb4511f16a"
branch_labels = None
depends_on = None

_KEYS = "('debug_ep_details', 'trigger_task_worker')"
_DEFINITIONS = f"SELECT id FROM task_definitions WHERE key IN {_KEYS}"
_RUNS = f"SELECT id FROM task_runs WHERE definition_id IN ({_DEFINITIONS})"


def upgrade() -> None:
    op.execute(f"DELETE FROM task_operation_runs WHERE task_run_id IN ({_RUNS})")
    op.execute(f"DELETE FROM task_runs WHERE definition_id IN ({_DEFINITIONS})")
    op.execute(f"DELETE FROM task_schedules WHERE definition_id IN ({_DEFINITIONS})")
    op.execute(f"DELETE FROM task_definitions WHERE key IN {_KEYS}")


def downgrade() -> None:
    # The tasks are gone from the code, so there is nothing to put back.
    pass
