"""The request pacer's waits are no longer named for The Daily Wire.

Revision ID: 5b8e2f0c7a91
Revises: c1e6f150006e
Create Date: 2026-12-01

A wait reported by the request pacer is stored in the progress of a task run or operation. Its reasons
``daily_wire_request_cooldown`` and ``daily_wire_request_queue`` become ``request_cooldown`` and ``request_queue``,
and the messages stored beside them, the one of ``upstream_retry`` included, no longer name The Daily Wire.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "5b8e2f0c7a91"
down_revision = "c1e6f150006e"
branch_labels = None
depends_on = None

_RENAMED = {
    "daily_wire_request_cooldown": "request_cooldown",
    "daily_wire_request_queue": "request_queue",
    "Waiting for The Daily Wire request cooldown": "Waiting for the request cooldown",
    "Waiting for a turn to request The Daily Wire": "Waiting for a turn to make a request",
    "Waiting for The Daily Wire retry interval": "Waiting for the server's retry interval",
}

_COLUMNS = {
    "task_runs": ("meta", "result"),
    "task_operations": ("result", "context"),
}


def _renamed(value, names: dict[str, str]):
    if isinstance(value, dict):
        return {key: _renamed(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [_renamed(item, names) for item in value]
    if isinstance(value, str):
        return names.get(value, value)
    return value


def _rename(names: dict[str, str], *patterns: str) -> None:
    bind = op.get_bind()
    for table_name, column_names in _COLUMNS.items():
        table = sa.table(table_name, sa.column("id", sa.Integer), *(sa.column(name, sa.JSON) for name in column_names))
        for name in column_names:
            column = table.c[name]
            as_text = sa.cast(column, sa.Text)
            rows = bind.execute(
                sa.select(table.c.id, column).where(
                    sa.or_(*(as_text.like(pattern) for pattern in patterns))
                )
            ).all()
            for row_id, value in rows:
                renamed = _renamed(value, names)
                if renamed != value:
                    bind.execute(sa.update(table).where(table.c.id == row_id).values({name: renamed}))


def upgrade() -> None:
    _rename(_RENAMED, "%daily_wire_request_%", "%The Daily Wire%")


def downgrade() -> None:
    _rename({new: old for old, new in _RENAMED.items()}, "%request_cooldown%", "%request_queue%", "%retry interval%")
