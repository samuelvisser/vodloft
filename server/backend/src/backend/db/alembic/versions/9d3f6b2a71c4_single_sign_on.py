"""Sign in through an OpenID Connect provider.

Revision ID: 9d3f6b2a71c4
Revises: 2ea1dd4e61f5
Create Date: 2026-12-27

The settings row gets the provider and what a first sign-in does. A user may be linked to one identity at the
provider, and a user created at their first sign-in has no password of their own.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "9d3f6b2a71c4"
down_revision = "2ea1dd4e61f5"
branch_labels = None
depends_on = None

# SQLite changes these tables by rebuilding them, which keeps their AUTOINCREMENT, so an id is never given twice.
_KEEP_IDS = {"sqlite_autoincrement": True}


def upgrade() -> None:
    with op.batch_alter_table("settings", table_kwargs=_KEEP_IDS) as batch:
        batch.add_column(sa.Column(
            "oidc_enabled", sa.Boolean(), server_default=sa.false(), nullable=False,
            comment="Users may sign in through the OpenID Connect provider below",
        ))
        batch.add_column(sa.Column(
            "oidc_provider_name", sa.String(64), nullable=True,
            comment="The provider's name on the sign-in button, such as Authentik",
        ))
        batch.add_column(sa.Column(
            "oidc_issuer", sa.String(512), nullable=True,
            comment="The provider's issuer, as its discovery document names it",
        ))
        batch.add_column(sa.Column("oidc_client_id", sa.String(255), nullable=True))
        batch.add_column(sa.Column(
            "oidc_encrypted_client_secret", sa.Text(), nullable=True, comment="The client secret, encrypted",
        ))
        batch.add_column(sa.Column(
            "oidc_scopes", sa.String(255), server_default="openid profile email", nullable=False,
        ))
        batch.add_column(sa.Column(
            "oidc_username_claim", sa.String(64), server_default="preferred_username", nullable=False,
            comment="The claim that holds the username a new or matched user gets",
        ))
        batch.add_column(sa.Column(
            "oidc_match_usernames", sa.Boolean(), server_default=sa.false(), nullable=False,
            comment="A first sign-in links the user whose username is the provider's username",
        ))
        batch.add_column(sa.Column(
            "oidc_create_users", sa.Boolean(), server_default=sa.false(), nullable=False,
            comment="A first sign-in without a user to link creates one",
        ))
        batch.add_column(sa.Column(
            "oidc_new_user_template", sa.String(32), server_default="viewer", nullable=False,
            comment="The access template a user created at their first sign-in gets",
        ))
        batch.add_column(sa.Column(
            "oidc_passwords", sa.Boolean(), server_default=sa.true(), nullable=False,
            comment="Off: only administrators may still sign in with a password",
        ))

    with op.batch_alter_table("users", table_kwargs=_KEEP_IDS) as batch:
        batch.alter_column(
            "password_hash", existing_type=sa.String(), nullable=True,
            comment="scrypt over the value the browser derives from the password; null: signs in only through OpenID Connect",
            existing_comment="scrypt over the value the browser derives from the password",
        )
        batch.add_column(sa.Column(
            "oidc_issuer", sa.String(), nullable=True, comment="The OpenID Connect provider the user is linked to",
        ))
        batch.add_column(sa.Column(
            "oidc_subject", sa.String(), nullable=True, comment="The user's own id at that provider (its sub claim)",
        ))
        batch.add_column(sa.Column(
            "oidc_name", sa.String(), nullable=True, comment="The user's name at that provider when it was linked, to show",
        ))
    op.create_index("uq_users_oidc_identity", "users", ["oidc_issuer", "oidc_subject"], unique=True)


def downgrade() -> None:
    # A user without a password of their own gets one nobody knows; an administrator can give them a new one.
    from config.security.passwords import hash_password_scrypt
    import secrets

    users = sa.table("users", sa.column("id", sa.Integer()), sa.column("password_hash", sa.String()))
    bind = op.get_bind()
    for (user_id,) in bind.execute(sa.select(users.c.id).where(users.c.password_hash.is_(None))):
        bind.execute(
            users.update().where(users.c.id == user_id).values(password_hash=hash_password_scrypt(secrets.token_urlsafe(32)))
        )

    op.drop_index("uq_users_oidc_identity", table_name="users")
    with op.batch_alter_table("users", table_kwargs=_KEEP_IDS) as batch:
        batch.drop_column("oidc_name")
        batch.drop_column("oidc_subject")
        batch.drop_column("oidc_issuer")
        batch.alter_column(
            "password_hash", existing_type=sa.String(), nullable=False,
            comment="scrypt over the value the browser derives from the password",
            existing_comment="scrypt over the value the browser derives from the password; null: signs in only through OpenID Connect",
        )

    with op.batch_alter_table("settings", table_kwargs=_KEEP_IDS) as batch:
        for column in (
            "oidc_passwords", "oidc_new_user_template", "oidc_create_users", "oidc_match_usernames",
            "oidc_username_claim", "oidc_scopes", "oidc_encrypted_client_secret", "oidc_client_id", "oidc_issuer",
            "oidc_provider_name", "oidc_enabled",
        ):
            batch.drop_column(column)
