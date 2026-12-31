from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status

from backend.api.models.user import (
    AccessOptionsRead,
    SingleSignOnCheckInput,
    SingleSignOnCheckRead,
    SingleSignOnSettingsRead,
    SingleSignOnSettingsUpdate,
    UserAccountsSettingsRead,
    UserAccountsSettingsUpdate,
    UserCreate,
    UserPasswordReset,
    UserRead,
    UserUpdate,
)
from backend.app import db_session
from backend.db.core import run_write_transaction
from backend.security.access import Access, Area, Level
from backend.security.deps import AccessRequirement, requires
from backend.services import single_sign_on

from . import service


router = APIRouter(prefix="/users", tags=["Users"], dependencies=[requires(Area.USERS, Level.MANAGE)])
administrator = AccessRequirement(Area.USERS, Level.MANAGE)


@router.get("/settings", response_model=UserAccountsSettingsRead)
def user_accounts_settings():
    """Whether user accounts are on."""
    with db_session() as s:
        return service.accounts_settings(s)


@router.put("/settings", response_model=UserAccountsSettingsRead)
def user_accounts_settings_update(
    body: UserAccountsSettingsUpdate, request: Request, response: Response, acting: Access = Depends(administrator),
):
    """Turn user accounts on or off. Turning them on the first time creates the first administrator."""
    return run_write_transaction(lambda s: service.update_accounts_settings(s, body, acting, request, response))


@router.get("/single-sign-on", response_model=SingleSignOnSettingsRead)
def single_sign_on_settings():
    """The OpenID Connect provider users may sign in through."""
    with db_session() as s:
        return service.single_sign_on_settings(s)


@router.put("/single-sign-on", response_model=SingleSignOnSettingsRead)
def single_sign_on_settings_update(body: SingleSignOnSettingsUpdate):
    """Set up the OpenID Connect provider. Switching it on first checks that VODLoft can read its discovery document."""
    with db_session() as s:
        changes = service.checked_single_sign_on_changes(s, body)
    # Asking the provider happens before the write transaction.
    issuer = single_sign_on.check_provider(changes.issuer).issuer if changes.enabled and changes.issuer else None

    def work(s):
        single_sign_on.save_settings(s, changes, issuer=issuer)
        return service.single_sign_on_settings(s)

    return run_write_transaction(work)


@router.post("/single-sign-on/check", response_model=SingleSignOnCheckRead)
def single_sign_on_check(body: SingleSignOnCheckInput):
    """Whether VODLoft can read the provider's discovery document."""
    return SingleSignOnCheckRead(issuer=single_sign_on.check_provider(body.issuer.strip()).issuer)


@router.get("/access-options", response_model=AccessOptionsRead)
def user_access_options():
    """The areas, levels and templates of an access list."""
    return service.access_options()


@router.get("", response_model=list[UserRead])
def user_list():
    with db_session() as s:
        return service.list_users(s)


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def user_create(body: UserCreate, acting: Access = Depends(administrator)):
    return run_write_transaction(lambda s: service.create_user(s, body, acting))


@router.get("/{user_id}", response_model=UserRead)
def user_get(user_id: int):
    with db_session() as s:
        return service.get_user(s, user_id)


@router.patch("/{user_id}", response_model=UserRead)
def user_update(user_id: int, body: UserUpdate):
    """Rename, enable, disable or change the access list. A disabled user is signed out everywhere."""
    return run_write_transaction(lambda s: service.update_user(s, user_id, body))


@router.post("/{user_id}/password", status_code=status.HTTP_204_NO_CONTENT)
def user_reset_password(user_id: int, body: UserPasswordReset):
    """Set a one-time password the user must change, and sign them out everywhere."""
    run_write_transaction(lambda s: service.reset_password(s, user_id, body.password_hash))
    return Response(status_code=204)


@router.post("/{user_id}/sign-out", status_code=status.HTTP_204_NO_CONTENT)
def user_sign_out_everywhere(user_id: int, response: Response, acting: Access = Depends(administrator)):
    run_write_transaction(lambda s: service.sign_out_everywhere(s, user_id, acting, response))
    response.status_code = 204
    return response


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def user_delete(
    user_id: int,
    stream_profiles: Literal["transfer", "delete"] = Query(alias="streamProfiles"),
    acting: Access = Depends(administrator),
):
    """Delete a user, giving their Stream Profiles to the administrator deleting them, or deleting those too."""
    run_write_transaction(lambda s: service.delete_user(s, user_id, stream_profiles, acting))
    return Response(status_code=204)


@router.delete("/{user_id}/single-sign-on", response_model=UserRead)
def user_unlink_single_sign_on(user_id: int):
    """Stop the user signing in through the provider. A user without a password needs one first."""
    return run_write_transaction(lambda s: service.unlink_single_sign_on(s, user_id))
