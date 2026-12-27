from __future__ import annotations

from typing import Optional

from pydantic import Field

from backend.api.models.base import RequestBase, ResponseBase


class LoginInput(RequestBase):
    """Input for login endpoint"""

    username: Optional[str] = Field(
        default=None,
        description="Needed once user accounts are on; leave out to sign in with the environment password",
    )
    passwordHash: str


class AuthResponse(ResponseBase):
    """Response for authentication status"""

    authenticated: bool


class PasswordChangeInput(RequestBase):
    current_password_hash: str
    new_password_hash: str


class SiteRulesRead(ResponseBase):
    """The Sites a limited user may use."""

    sites: dict[str, bool] = Field(description="Site key -> whether the user may use it")
    other_sites: bool = Field(description="Whether the user may use a Site without a switch of its own")


class AuthUserRead(ResponseBase):
    id: int
    username: str
    template_key: Optional[str]
    must_change_password: bool
    has_password: bool = Field(description="False: the user signs in only through single sign-on")
    single_sign_on: Optional[str] = Field(description="The user's name at the single sign-on provider they are linked to")


class AuthMeRead(ResponseBase):
    """Who is signed in and what they may do."""

    accounts_enabled: bool
    recovery: bool = Field(description="Signed in with the environment password because no administrator can sign in")
    user: Optional[AuthUserRead]
    levels: dict[str, str] = Field(description="Level per area: none, view or manage")
    administrator: bool
    sites: Optional[SiteRulesRead] = Field(description="The Sites this user may use; null: every Site")
    members_only: bool
    delete_files: bool
