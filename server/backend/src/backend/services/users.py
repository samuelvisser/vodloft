"""User accounts: who they are, what they may do, and keeping one administrator.

Passwords never reach the server in plain text. The browser derives a value
from the password (see ``derive_admin_password_client_value``) and VODLoft
stores an scrypt hash of that value, exactly as it does for the environment
password.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.services.errors import ServiceError
from backend.db.models import Settings, User, UserAccess, UserSiteAccess
from backend.security.access import (
    ADMINISTRATOR_TEMPLATE,
    AREA_LEVELS,
    TEMPLATES,
    Access,
    Area,
    Level,
    is_administrator_levels,
)
from backend.types.site_rules import SiteRules
from config.security.passwords import hash_password_scrypt, verify_scrypt


USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")

# Verified when a username does not exist, so a wrong username takes as long as a wrong password.
_UNKNOWN_USER_HASH = hash_password_scrypt("vodloft-unknown-user")


class UserError(ServiceError):
    """A request about users that VODLoft refuses, with the field it is about."""


class LastAdministratorError(UserError):
    def __init__(self) -> None:
        super().__init__(
            "VODLoft needs at least one enabled administrator. Make another user an administrator first.",
            status_code=409,
        )


@dataclass(frozen=True)
class AccessList:
    """Everything an administrator sets for a user besides their name and password."""

    levels: Mapping[Area, Level]
    template_key: Optional[str] = None
    # ``None``: every Site.
    sites: Optional[SiteRules] = None
    members_only: bool = False
    delete_files: bool = False

    @classmethod
    def from_template(cls, key: str) -> "AccessList":
        template = TEMPLATES[key]
        return cls(levels=template.levels, template_key=key, delete_files=template.delete_files)


# Settings -------------------------------------------------------------------


def settings_row(session: Session) -> Settings:
    row = session.scalars(select(Settings).order_by(Settings.id).limit(1)).first()
    if row is None:
        row = Settings()
        session.add(row)
        session.flush()
    return row


def accounts_enabled(session: Session) -> bool:
    enabled = session.scalars(select(Settings.user_accounts_enabled).order_by(Settings.id).limit(1)).first()
    return bool(enabled)


# Reading --------------------------------------------------------------------


def levels_of(user: User) -> dict[Area, Level]:
    stored = {row.area: row.level for row in user.access}
    return {area: Level(stored.get(area.value, Level.NONE.value)) for area in Area}


def site_rules_of(user: User) -> Optional[SiteRules]:
    """The Sites a user may use; ``None`` for every Site."""
    if user.all_sites:
        return None
    return SiteRules.of({row.site_key: row.allowed for row in user.site_access}, user.other_sites)


def access_of(user: User) -> Access:
    return Access.for_user(
        user_id=user.id,
        username=user.username,
        levels=levels_of(user),
        site_rules=site_rules_of(user),
        members_only=user.members_only,
        delete_files=user.delete_files,
        must_change_password=user.must_change_password,
        template_key=user.template_key,
        session_version=user.session_version,
    )


def is_administrator(user: User) -> bool:
    return is_administrator_levels(levels_of(user))


def find_user(session: Session, username: str) -> Optional[User]:
    return session.scalars(select(User).where(User.username == username.strip())).first()


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(func.lower(User.username))))


def enabled_administrators(session: Session) -> list[User]:
    users = session.scalars(
        select(User).join(UserAccess).where(
            User.is_enabled.is_(True),
            UserAccess.area == Area.USERS.value,
            UserAccess.level == Level.MANAGE.value,
        )
    )
    return list(users)


def load_session_access(session: Session, user_id: int, session_version: int) -> Optional[Access]:
    """The access behind a signed-in session, or ``None`` when it no longer counts."""
    user = session.get(User, user_id)
    if user is None or not user.is_enabled or user.session_version != session_version:
        return None
    return access_of(user)


# Signing in -----------------------------------------------------------------


def authenticate(session: Session, username: str, password_hash: str) -> Optional[User]:
    user = find_user(session, username) if username.strip() else None
    if user is None or user.password_hash is None:
        # A user who signs in only through OpenID Connect has no password to check.
        verify_scrypt(password_hash, _UNKNOWN_USER_HASH)
        return None
    if not verify_scrypt(password_hash, user.password_hash):
        return None
    if not user.is_enabled:
        return None
    return user


def record_sign_in(user: User) -> None:
    user.last_login_at = datetime.now(timezone.utc)


def change_own_password(user: User, current_password_hash: str, new_password_hash: str) -> None:
    if user.password_hash is None:
        raise UserError(
            "You sign in through single sign-on. Ask an administrator for a password if you need one.",
            field="currentPassword", status_code=409,
        )
    if not verify_scrypt(current_password_hash, user.password_hash):
        raise UserError("That is not your current password.", field="currentPassword", status_code=400)
    if verify_scrypt(new_password_hash, user.password_hash):
        raise UserError("Choose a password that differs from the current one.", field="newPassword")
    user.password_hash = hash_password_scrypt(new_password_hash)
    user.must_change_password = False
    user.session_version += 1


# Changing -------------------------------------------------------------------


def _validate_username(session: Session, username: str, *, current: Optional[User] = None) -> str:
    username = username.strip()
    if not USERNAME_PATTERN.match(username):
        raise UserError(
            "Use 2 to 64 letters, digits, dots, dashes or underscores, starting with a letter or digit.",
            field="username",
        )
    existing = find_user(session, username)
    if existing is not None and existing is not current:
        raise UserError("Another user already has this username.", field="username", status_code=409)
    return username


def _validate_levels(levels: Mapping[Area, Level]) -> dict[Area, Level]:
    resolved: dict[Area, Level] = {}
    for area in Area:
        level = Level(levels.get(area, Level.NONE))
        if level not in AREA_LEVELS[area]:
            raise UserError(f"{area.value} cannot be set to {level.value}.", field="levels")
        resolved[area] = level
    return resolved


def _apply_access(user: User, access: AccessList) -> None:
    levels = _validate_levels(access.levels)
    administrator = is_administrator_levels(levels)
    if access.template_key is not None and access.template_key not in TEMPLATES:
        raise UserError("Unknown template.", field="templateKey")
    if administrator and access.sites is not None:
        raise UserError("Administrators may always use every site.", field="sites")
    if administrator:
        # An administrator can give themselves everything, so they are given it.
        levels = dict(TEMPLATES[ADMINISTRATOR_TEMPLATE].levels)

    by_area = {row.area: row for row in user.access}
    for area, level in levels.items():
        row = by_area.get(area.value)
        if row is None:
            user.access.append(UserAccess(area=area.value, level=level.value))
        else:
            row.level = level.value
    user.template_key = access.template_key

    if access.sites is None:
        user.all_sites = True
        user.other_sites = False
        user.site_access.clear()
    else:
        user.all_sites = False
        user.other_sites = access.sites.other_sites
        wanted = {key.strip(): allowed for key, allowed in access.sites.sites.items() if key.strip()}
        user.site_access[:] = [row for row in user.site_access if row.site_key in wanted]
        by_site = {row.site_key: row for row in user.site_access}
        for key, allowed in wanted.items():
            row = by_site.get(key)
            if row is None:
                user.site_access.append(UserSiteAccess(site_key=key, allowed=allowed))
            else:
                row.allowed = allowed
    user.members_only = administrator or access.members_only
    user.delete_files = administrator or access.delete_files


def create_user(
    session: Session,
    *,
    username: str,
    password_hash: Optional[str],
    access: AccessList,
    created_by: Optional[User] = None,
    must_change_password: bool = True,
) -> User:
    user = User(
        username=_validate_username(session, username),
        # None: the user signs in only through OpenID Connect.
        password_hash=None if password_hash is None else hash_password_scrypt(password_hash),
        is_enabled=True,
        must_change_password=must_change_password,
        session_version=1,
        created_by=created_by,
        access=[],
        site_access=[],
    )
    _apply_access(user, access)
    session.add(user)
    session.flush()
    return user


def _would_leave_no_administrator(session: Session, user: User) -> bool:
    if not accounts_enabled(session):
        return False
    return not any(admin.id != user.id for admin in enabled_administrators(session))


def update_user(
    session: Session,
    user: User,
    *,
    username: Optional[str] = None,
    access: Optional[AccessList] = None,
    enabled: Optional[bool] = None,
) -> None:
    was_administrator = user.is_enabled and is_administrator(user)
    if username is not None:
        user.username = _validate_username(session, username, current=user)
    if access is not None:
        demoted = was_administrator and not is_administrator_levels(_validate_levels(access.levels))
        if demoted and _would_leave_no_administrator(session, user):
            raise LastAdministratorError()
        _apply_access(user, access)
        # A changed access list takes effect on the next request, so nobody needs signing out.
    if enabled is not None and enabled != user.is_enabled:
        if not enabled and was_administrator and _would_leave_no_administrator(session, user):
            raise LastAdministratorError()
        user.is_enabled = enabled
        if not enabled:
            user.session_version += 1
    session.flush()


def reset_password(user: User, password_hash: str, *, must_change: bool = True) -> None:
    user.password_hash = hash_password_scrypt(password_hash)
    user.must_change_password = must_change
    user.session_version += 1


def sign_out_everywhere(user: User) -> None:
    user.session_version += 1


def delete_user(session: Session, user: User, *, stream_profiles: str, heir_id: Optional[int]) -> None:
    """Delete a user. Their Stream Profiles go to ``heir_id`` with ``stream_profiles="transfer"``, or are deleted."""
    if user.is_enabled and is_administrator(user) and _would_leave_no_administrator(session, user):
        raise LastAdministratorError()
    from backend.db.models import StreamProfileBase

    owned = session.scalars(select(StreamProfileBase).where(StreamProfileBase.owner_user_id == user.id)).all()
    for profile in owned:
        if stream_profiles == "transfer":
            profile.owner_user_id = heir_id
        else:
            session.delete(profile)
    session.delete(user)
    session.flush()


def _adopt_ownerless_stream_profiles(session: Session, administrator: User) -> None:
    """Stream Profiles made before user accounts belong to the first administrator."""
    from sqlalchemy import update
    from backend.db.models import StreamProfileBase

    session.execute(
        update(StreamProfileBase)
        .where(StreamProfileBase.owner_user_id.is_(None))
        .values(owner_user_id=administrator.id)
    )


def set_accounts_enabled(
    session: Session,
    enabled: bool,
    *,
    first_administrator: Optional[tuple[str, str]] = None,
) -> Optional[User]:
    """Turn user accounts on or off.

    Turning them on needs an enabled administrator. When none exists yet,
    ``first_administrator`` (username, password hash) creates one, and it is
    returned so the caller can sign it in.
    """
    row = settings_row(session)
    created: Optional[User] = None
    if enabled and not row.user_accounts_enabled:
        if not enabled_administrators(session):
            if first_administrator is None:
                raise UserError(
                    "Create the first administrator to turn user accounts on.", field="firstAdministrator",
                )
            username, password_hash = first_administrator
            created = create_user(
                session,
                username=username,
                password_hash=password_hash,
                access=AccessList.from_template(ADMINISTRATOR_TEMPLATE),
                must_change_password=False,
            )
    row.user_accounts_enabled = enabled
    session.flush()
    if enabled:
        administrators = created and [created] or sorted(enabled_administrators(session), key=lambda user: user.id)
        if administrators:
            _adopt_ownerless_stream_profiles(session, administrators[0])
    return created
