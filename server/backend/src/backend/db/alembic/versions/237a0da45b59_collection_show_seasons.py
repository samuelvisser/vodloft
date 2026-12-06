"""Collections get a Show seasons setting, and a channel season no longer holds what has a season of its own.

Show seasons is whether a collection's page shows one season at a time. Every collection starts without it, as its page
showed every episode together unless another setting made it show its seasons, which those settings still do.

A channel season that also held the videos with a season of their own (``loose_videos`` ``everything``) now holds only
what is in none of them (``one_season``). The next time the collection plans its seasons, the second episode of each
such video leaves; a downloaded one is kept. A change of that setting that waits for the Move action says the same, or
drops out when it no longer changes anything.

Revision ID: 237a0da45b59
Revises: 5b8e2f0c7a91
Create Date: 2026-12-04
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "237a0da45b59"
down_revision = "5b8e2f0c7a91"
branch_labels = None
depends_on = None

_collections = sa.table(
    "collections", sa.column("id", sa.Integer()), sa.column("loose_videos", sa.String()), sa.column("move_causes", sa.JSON()),
)


def _causes_now(causes: list[dict]) -> list[dict]:
    """The stored setting changes, with the channel season holding everything read as one season."""
    now = []
    for cause in causes:
        if cause.get("setting") == "loose_videos":
            cause = {**cause, **{side: "one_season" for side in ("before", "after") if cause.get(side) == "everything"}}
            if cause.get("before") == cause.get("after"):
                continue
        now.append(cause)
    return now


def upgrade() -> None:
    op.add_column("collections", sa.Column(
        "show_seasons", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="Its page shows one season at a time, rather than every episode together; some settings always show them",
    ))
    bind = op.get_bind()
    bind.execute(
        _collections.update().where(_collections.c.loose_videos == "everything").values(loose_videos="one_season")
    )
    for collection_id, causes in bind.execute(sa.select(_collections.c.id, _collections.c.move_causes)).all():
        if causes and _causes_now(causes) != causes:
            bind.execute(_collections.update().where(_collections.c.id == collection_id).values(
                move_causes=_causes_now(causes),
            ))


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("collections", table_kwargs={"sqlite_autoincrement": True}) as batch:
            batch.drop_column("show_seasons")
    else:
        op.drop_column("collections", "show_seasons")
