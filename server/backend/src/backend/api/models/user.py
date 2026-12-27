from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import Field

from backend.api.models.auth import SiteRulesRead
from backend.api.models.base import RequestBase, ResponseBase


class SiteRulesInput(RequestBase):
    sites: dict[str, bool] = Field(default_factory=dict, description="Site key -> whether the user may use it")
    other_sites: bool = Field(default=False, description="Whether the user may use a Site without a switch of its own")


class UserAccessInput(RequestBase):
    """A user's access list as the user editor sends it."""

    template_key: Optional[str] = Field(default=None, description="The template it was filled in from, while it still matches")
    levels: dict[str, str] = Field(description="Level per area: none, view or manage. Missing areas are none")
    sites: Optional[SiteRulesInput] = Field(default=None, description="null: every Site")
    members_only: bool = False
    delete_files: bool = False


class UserCreate(RequestBase):
    username: str
    password_hash: str = Field(description="The value the browser derives from the first password")
    access: UserAccessInput


class UserUpdate(RequestBase):
    username: Optional[str] = None
    enabled: Optional[bool] = None
    access: Optional[UserAccessInput] = None


class UserPasswordReset(RequestBase):
    password_hash: str = Field(description="A one-time password the user must change at their next sign-in")


class UserRead(ResponseBase):
    id: int
    username: str
    enabled: bool
    must_change_password: bool
    template_key: Optional[str]
    administrator: bool
    levels: dict[str, str]
    sites: Optional[SiteRulesRead]
    members_only: bool
    delete_files: bool
    has_password: bool = Field(description="False: the user signs in only through single sign-on")
    single_sign_on: Optional[str] = Field(description="The user's name at the single sign-on provider they are linked to")
    created_by: Optional[str] = Field(description="Username of the administrator who created this user")
    created_at: datetime
    last_login_at: Optional[datetime]


class FirstAdministratorInput(RequestBase):
    username: str
    password_hash: str


class UserAccountsSettingsRead(ResponseBase):
    enabled: bool
    environment_password: bool = Field(description="Whether VL_ADMIN_AUTH__PASSWORD is set, for recovery")
    administrators: int = Field(description="Enabled administrators")


class UserAccountsSettingsUpdate(RequestBase):
    enabled: bool
    first_administrator: Optional[FirstAdministratorInput] = Field(
        default=None, description="Needed to turn accounts on while there is no administrator yet",
    )


class AccessTemplateRead(ResponseBase):
    key: str
    name: str
    levels: dict[str, str]
    delete_files: bool


class AccessAreaRead(ResponseBase):
    area: str
    levels: list[str]


class AccessOptionsRead(ResponseBase):
    """The areas, their levels and the templates the user editor offers."""

    areas: list[AccessAreaRead]
    templates: list[AccessTemplateRead]


class SingleSignOnSettingsRead(ResponseBase):
    """The OpenID Connect provider users may sign in through. The client secret never leaves VODLoft."""

    enabled: bool
    provider_name: Optional[str]
    issuer: Optional[str]
    client_id: Optional[str]
    client_secret_configured: bool
    scopes: str
    username_claim: str
    match_usernames: bool
    create_users: bool
    new_user_template: str
    passwords: bool
    linked_users: int = Field(description="Users linked to the configured provider")


class SingleSignOnSettingsUpdate(RequestBase):
    enabled: bool
    provider_name: Optional[str] = Field(default=None, max_length=64)
    issuer: Optional[str] = Field(default=None, max_length=512)
    client_id: Optional[str] = Field(default=None, max_length=255)
    client_secret: Optional[str] = Field(default=None, max_length=1024, description="Empty keeps the stored secret")
    scopes: str = Field(default="openid profile email", max_length=255)
    username_claim: str = Field(default="preferred_username", max_length=64)
    match_usernames: bool = False
    create_users: bool = False
    new_user_template: str = "viewer"
    passwords: bool = True


class SingleSignOnCheckInput(RequestBase):
    issuer: str = Field(max_length=512)


class SingleSignOnCheckRead(ResponseBase):
    issuer: str = Field(description="The issuer as the provider names it")
