"""Remember that a database got VODLoft's initial seed

Revision ID: ad6c8a25effc
Revises: c304d5b54c31
Create Date: 2026-12-19

A new database was seeded once its schema was there, but nothing remembered that it was: a first start that stopped
between the migrations and the seed looked like an existing database on the next start and was never seeded. The
settings now say whether the seed ran.

A database was seeded when it ran its background migrations (the seed marks them done), has collections, or finished
onboarding. One that did none of these is new: the next start seeds it.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "ad6c8a25effc"
down_revision = "c304d5b54c31"
branch_labels = None
depends_on = None


def upgrade() -> None:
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


def downgrade() -> None:
    with op.batch_alter_table("settings") as batch:
        batch.drop_column("initial_seed_done")
