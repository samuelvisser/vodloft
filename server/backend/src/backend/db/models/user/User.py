from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import JSON, ForeignKey, Index, false, func, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db import Base
from backend.db.datetime_types import UTCDateTime
from backend.db.text_types import case_insensitive_string
from backend.utils.helpers import generate_stream_profile_token

if TYPE_CHECKING:
    from .UserAccess import UserAccess
    from .UserSiteAccess import UserSiteAccess


class User(Base):
    """A person who signs in to VODLoft once user accounts are on.

    Its access is one row per area in ``user_access``. With ``all_sites``
    off, it may use the Sites ``user_site_access`` allows, and any other Site
    only with ``other_sites`` on.
    """

    __tablename__ = "users"
    __table_args__ = (Index("uq_users_oidc_identity", "oidc_issuer", "oidc_subject", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(
        case_insensitive_string(64), unique=True,
        comment="Sign-in name; unique regardless of upper or lower case",
    )
    password_hash: Mapped[Optional[str]] = mapped_column(
        comment="scrypt over the value the browser derives from the password; null: signs in only through OpenID Connect",
    )
    is_enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    must_change_password: Mapped[bool] = mapped_column(
        default=True, server_default=true(),
        comment="Set by an administrator's first or reset password; cleared when the user picks their own",
    )
    session_version: Mapped[int] = mapped_column(
        default=1, server_default="1",
        comment="Sessions carry this number; raising it signs the user out everywhere",
    )
    template_key: Mapped[Optional[str]] = mapped_column(
        comment="The template the access list was filled in from, as long as it still matches",
    )
    all_sites: Mapped[bool] = mapped_column(
        default=True, server_default=true(),
        comment="Off: only the Sites user_site_access allows, and other Sites by other_sites",
    )
    other_sites: Mapped[bool] = mapped_column(
        default=False, server_default=false(),
        comment="With all_sites off: may use the Sites without a row in user_site_access",
    )
    members_only: Mapped[bool] = mapped_column(
        default=False, server_default=false(),
        comment="May use media that needs the install's Source memberships",
    )
    delete_files: Mapped[bool] = mapped_column(
        default=False, server_default=false(),
        comment="May delete downloaded files from disk",
    )
    quick_download_preferences: Mapped[Optional[dict]] = mapped_column(
        JSON, comment="The user's own Quick download defaults; null: the install's defaults",
    )
    library_collection_sort: Mapped[str] = mapped_column(
        default="recently_used", server_default="recently_used",
        comment="How the user lists the Library's Collections: recently_used, often_used, name, release_date or added_at",
    )
    library_collection_sort_reversed: Mapped[bool] = mapped_column(
        default=False, server_default=false(), comment="Whether the user turned that order around",
    )
    creator_collection_sort: Mapped[str] = mapped_column(
        default="recently_used", server_default="recently_used",
        comment="How the user lists a creator page's Collections: recently_used, often_used, name, release_date or added_at",
    )
    creator_collection_sort_reversed: Mapped[bool] = mapped_column(
        default=False, server_default=false(), comment="Whether the user turned that order around",
    )
    stream_token: Mapped[str] = mapped_column(
        unique=True, default=generate_stream_profile_token,
        comment="Secret in the addresses of the user's own playlist and guide, with all their channels",
    )
    oidc_issuer: Mapped[Optional[str]] = mapped_column(
        comment="The OpenID Connect provider the user is linked to",
    )
    oidc_subject: Mapped[Optional[str]] = mapped_column(
        comment="The user's own id at that provider (its sub claim)",
    )
    oidc_name: Mapped[Optional[str]] = mapped_column(
        comment="The user's name at that provider when it was linked, to show",
    )
    created_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), server_default=func.now())
    last_login_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime())

    access: Mapped[list["UserAccess"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin",
    )
    site_access: Mapped[list["UserSiteAccess"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin",
    )
    created_by: Mapped[Optional["User"]] = relationship(remote_side=[id])

    def __repr__(self) -> str:
        return f"<User(id={self.id}, username={self.username!r}, is_enabled={self.is_enabled})>"
