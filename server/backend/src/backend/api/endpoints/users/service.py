from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request, Response, status
from sqlalchemy.orm import Session, object_session

from backend.api.models.auth import SiteRulesRead
from backend.api.models.user import (
    AccessAreaRead,
    AccessOptionsRead,
    AccessTemplateRead,
    UserAccessInput,
    UserAccountsSettingsRead,
    UserAccountsSettingsUpdate,
    SingleSignOnSettingsRead,
    SingleSignOnSettingsUpdate,
    UserCreate,
    UserRead,
    UserUpdate,
)
from backend.db.models import User
from backend.security.access import AREA_LEVELS, TEMPLATES, Access, Area, Level
from backend.security.auth import clear_session_cookie, set_session_cookie
from backend.services import single_sign_on, users
from backend.services.users import AccessList, UserError
from backend.types.site_rules import SiteRules
from config import get_settings


def _access_list(body: UserAccessInput) -> AccessList:
    try:
        levels = {Area(area): Level(level) for area, level in body.levels.items()}
    except ValueError as exc:
        raise UserError(str(exc), field="levels") from exc
    return AccessList(
        levels=levels,
        template_key=body.template_key,
        sites=None if body.sites is None else SiteRules.of(body.sites.sites, body.sites.other_sites),
        members_only=body.members_only,
        delete_files=body.delete_files,
    )


def user_read(user: User, issuer: Optional[str] = None) -> UserRead:
    """``issuer``: the configured single sign-on provider; read from the user's session when not given."""
    if issuer is None:
        issuer = single_sign_on.configured_issuer(object_session(user))
    access = users.access_of(user)
    rules = users.site_rules_of(user)
    return UserRead(
        id=user.id,
        username=user.username,
        enabled=user.is_enabled,
        must_change_password=user.must_change_password,
        template_key=user.template_key,
        administrator=access.is_administrator,
        levels={area.value: level.value for area, level in users.levels_of(user).items()},
        sites=None if rules is None else SiteRulesRead.model_validate(rules, from_attributes=True),
        members_only=user.members_only,
        delete_files=user.delete_files,
        has_password=user.password_hash is not None,
        single_sign_on=single_sign_on.linked_name(user, issuer),
        created_by=user.created_by.username if user.created_by else None,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )


def _user(session: Session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


def list_users(session: Session) -> list[UserRead]:
    issuer = single_sign_on.configured_issuer(session)
    return [user_read(user, issuer) for user in users.list_users(session)]


def get_user(session: Session, user_id: int) -> UserRead:
    return user_read(_user(session, user_id))


def create_user(session: Session, body: UserCreate, acting: Access) -> UserRead:
    creator = session.get(User, acting.user_id) if acting.user_id is not None else None
    user = users.create_user(
        session,
        username=body.username,
        password_hash=body.password_hash,
        access=_access_list(body.access),
        created_by=creator,
    )
    session.flush()
    return user_read(user)


def update_user(session: Session, user_id: int, body: UserUpdate) -> UserRead:
    user = _user(session, user_id)
    users.update_user(
        session,
        user,
        username=body.username,
        enabled=body.enabled,
        access=None if body.access is None else _access_list(body.access),
    )
    session.flush()
    return user_read(user)


def reset_password(session: Session, user_id: int, password_hash: str) -> None:
    users.reset_password(_user(session, user_id), password_hash)


def sign_out_everywhere(session: Session, user_id: int, acting: Access, response: Response) -> None:
    user = _user(session, user_id)
    users.sign_out_everywhere(user)
    if user.id == acting.user_id:
        clear_session_cookie(response)


def delete_user(session: Session, user_id: int, stream_profiles: str, acting: Access) -> None:
    users.delete_user(session, _user(session, user_id), stream_profiles=stream_profiles, heir_id=acting.user_id)


def accounts_settings(session: Session) -> UserAccountsSettingsRead:
    return UserAccountsSettingsRead(
        enabled=users.accounts_enabled(session),
        environment_password=get_settings().admin_auth.enabled,
        administrators=len(users.enabled_administrators(session)),
    )


def update_accounts_settings(
    session: Session, body: UserAccountsSettingsUpdate, acting: Access, request: Request, response: Response,
) -> UserAccountsSettingsRead:
    first: Optional[tuple[str, str]] = None
    if body.first_administrator is not None:
        first = (body.first_administrator.username, body.first_administrator.password_hash)
    was_enabled = users.accounts_enabled(session)
    created = users.set_accounts_enabled(session, body.enabled, first_administrator=first)
    session.flush()

    if body.enabled and not was_enabled and not acting.is_user:
        # A shared-password session ends with accounts on. Keep the person signed
        # in as the administrator they just created; otherwise they sign in as one.
        if created is not None:
            set_session_cookie(response, request, user_id=created.id, session_version=created.session_version)
        else:
            clear_session_cookie(response)
    elif not body.enabled and was_enabled:
        # Without accounts only the shared password signs in; this session was a user's.
        clear_session_cookie(response)
    return accounts_settings(session)


def access_options() -> AccessOptionsRead:
    return AccessOptionsRead(
        areas=[AccessAreaRead(area=area.value, levels=[level.value for level in AREA_LEVELS[area]]) for area in Area],
        templates=[
            AccessTemplateRead(
                key=template.key,
                name=template.name,
                levels={area.value: level.value for area, level in template.levels.items()},
                delete_files=template.delete_files,
            )
            for template in TEMPLATES.values()
        ],
    )


__all__ = [
    "UserError",
    "access_options",
    "accounts_settings",
    "create_user",
    "delete_user",
    "get_user",
    "list_users",
    "reset_password",
    "sign_out_everywhere",
    "update_accounts_settings",
    "update_user",
]


# Single sign-on --------------------------------------------------------------


def single_sign_on_settings(session: Session) -> SingleSignOnSettingsRead:
    provider = single_sign_on.provider_settings(session)
    return SingleSignOnSettingsRead(
        enabled=provider.enabled,
        provider_name=provider.provider_name,
        issuer=provider.issuer,
        client_id=provider.client_id,
        client_secret_configured=bool(provider.client_secret),
        scopes=provider.scopes,
        username_claim=provider.username_claim,
        match_usernames=provider.match_usernames,
        create_users=provider.create_users,
        new_user_template=provider.new_user_template,
        passwords=provider.passwords,
        linked_users=single_sign_on.linked_users(session, provider.issuer),
    )


def checked_single_sign_on_changes(session: Session, body: SingleSignOnSettingsUpdate) -> single_sign_on.ProviderChanges:
    """The changes, checked against what is stored. Reads only."""
    return single_sign_on.check_changes(
        single_sign_on.ProviderChanges(
            enabled=body.enabled,
            provider_name=body.provider_name,
            issuer=body.issuer,
            client_id=body.client_id,
            client_secret=body.client_secret,
            scopes=body.scopes,
            username_claim=body.username_claim,
            match_usernames=body.match_usernames,
            create_users=body.create_users,
            new_user_template=body.new_user_template,
            passwords=body.passwords,
        ),
        single_sign_on.provider_settings(session),
    )


def unlink_single_sign_on(session: Session, user_id: int) -> UserRead:
    user = _user(session, user_id)
    single_sign_on.unlink(session, user)
    return user_read(user)
