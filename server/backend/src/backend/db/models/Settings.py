from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, Boolean, String, Text, false, func, true
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base
from backend.db.datetime_types import UTCDateTime
from backend.utils.helpers import generate_stream_profile_token


class Settings(Base):
    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    onboarding_completed: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=false(),
        nullable=False,
    )
    health_checks_off: Mapped[list[str]] = mapped_column(
        JSON, default=list, server_default="[]", nullable=False,
        comment="The checks of the collection health check that the user turned off, by kind, such as creators",
    )
    user_accounts_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=false(),
        nullable=False,
        comment="Everyone signs in with their own account instead of the one shared password",
    )
    ytdlp_options: Mapped[str] = mapped_column(
        Text, default="", server_default="", nullable=False,
        comment="Your own yt-dlp options for every download of the yt-dlp Source, one or more per line",
    )
    stream_token: Mapped[str] = mapped_column(
        String(64), default=generate_stream_profile_token,
        comment="Secret in the addresses of the playlist and guide with every channel, for an install without user accounts",
    )
    api_key_note_after: Mapped[Optional[datetime]] = mapped_column(
        UTCDateTime(), nullable=True,
        comment="Until when Home does not ask for an API key, after Remind me later",
    )
    api_key_note_off: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False,
        comment="Home never asks for an API key",
    )
    oidc_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False,
        comment="Users may sign in through the OpenID Connect provider below",
    )
    oidc_provider_name: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True, comment="The provider's name on the sign-in button, such as Authentik",
    )
    oidc_issuer: Mapped[Optional[str]] = mapped_column(
        String(512), nullable=True, comment="The provider's issuer, as its discovery document names it",
    )
    oidc_client_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    oidc_encrypted_client_secret: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="The client secret, encrypted",
    )
    oidc_scopes: Mapped[str] = mapped_column(
        String(255), default="openid profile email", server_default="openid profile email", nullable=False,
    )
    oidc_username_claim: Mapped[str] = mapped_column(
        String(64), default="preferred_username", server_default="preferred_username", nullable=False,
        comment="The claim that holds the username a new or matched user gets",
    )
    oidc_match_usernames: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False,
        comment="A first sign-in links the user whose username is the provider's username",
    )
    oidc_create_users: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False,
        comment="A first sign-in without a user to link creates one",
    )
    oidc_new_user_template: Mapped[str] = mapped_column(
        String(32), default="viewer", server_default="viewer", nullable=False,
        comment="The access template a user created at their first sign-in gets",
    )
    oidc_passwords: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False,
        comment="Off: only administrators may still sign in with a password",
    )
    alembic_version_num: Mapped[Optional[str]] = mapped_column(
        String(32),
        nullable=True,
    )
    background_migration_version: Mapped[Optional[str]] = mapped_column(
        String(32),
        nullable=True,
    )
    initial_seed_done: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False,
        comment="Whether this database got the data every new VODLoft starts with",
    )

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self):
        return (
            f"<Settings(id={self.id}, onboarding_completed={self.onboarding_completed}, "
            f"alembic_version_num={self.alembic_version_num}, "
            f"background_migration_version={self.background_migration_version}, "
            f"created_at={self.created_at}, updated_at={self.updated_at})>"
        )
