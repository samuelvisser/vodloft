"""Let apps sign in to a stream profile with a user name and password.

Revision ID: b6f2d8a41c93
Revises: 5083c7947bba
Create Date: 2026-12-27

Every stream profile gets a user name and a password VODLoft makes. With require_sign_in on, apps open it with them
(HTTP Basic) instead of by its secret address alone. New WebDAV profiles start with it on; every existing profile
keeps it off, so the apps that use it keep working.
"""
from __future__ import annotations

import secrets

import sqlalchemy as sa
from alembic import op


revision = "b6f2d8a41c93"
down_revision = "5083c7947bba"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("stream_profiles", sa.Column(
        "require_sign_in", sa.Boolean(), nullable=False, server_default=sa.false(),
        comment="Apps open the profile with its user name and password (HTTP Basic), not by its address alone",
    ))
    op.add_column("stream_profiles", sa.Column(
        "sign_in_username", sa.String(64), nullable=False, server_default="vodloft",
        comment="The user name apps sign in to the profile with",
    ))
    op.add_column("stream_profiles", sa.Column(
        "sign_in_password", sa.String(64), nullable=True,
        comment="The password apps sign in to the profile with; VODLoft makes it, so it is no password of the user's",
    ))
    bind = op.get_bind()
    for (profile_id,) in bind.execute(sa.text("SELECT id FROM stream_profiles")).all():
        bind.execute(
            sa.text("UPDATE stream_profiles SET sign_in_password = :password WHERE id = :id"),
            {"password": secrets.token_urlsafe(18), "id": profile_id},
        )
    with op.batch_alter_table("stream_profiles", table_kwargs={"sqlite_autoincrement": True}) as batch:
        batch.alter_column("sign_in_password", existing_type=sa.String(64), nullable=False)
        batch.create_index("ix_stream_profiles_sign_in_password", ["sign_in_password"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("stream_profiles", table_kwargs={"sqlite_autoincrement": True}) as batch:
        batch.drop_index("ix_stream_profiles_sign_in_password")
        batch.drop_column("sign_in_password")
        batch.drop_column("sign_in_username")
        batch.drop_column("require_sign_in")
