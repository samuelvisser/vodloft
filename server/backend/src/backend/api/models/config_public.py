from __future__ import annotations

from pydantic import Field

from backend.api.models.base import ResponseBase
from backend.api.models.collection_contract import CollectionContractsAPIRead


class PublicSessionConfig(ResponseBase):
    ttl_seconds: int


class PublicAdminAuth(ResponseBase):
    enabled: bool = Field(description="Whether admin auth is enabled (derived from presence of a configured password hash)")


class PublicSingleSignOn(ResponseBase):
    label: str = Field(description="What the sign-in button says, such as Sign in with Authentik")
    passwords: bool = Field(description="False: only administrators still sign in with a password")


class PublicUserAccounts(ResponseBase):
    enabled: bool = Field(description="Whether everyone signs in with their own username and password")
    single_sign_on: PublicSingleSignOn | None = Field(
        default=None, description="The OpenID Connect provider users may sign in through, when there is one",
    )


class ConfigPublicRead(ResponseBase):
    app_version: str
    login_session: PublicSessionConfig
    admin_auth: PublicAdminAuth
    user_accounts: PublicUserAccounts
    collection_contracts: CollectionContractsAPIRead
    """What each collection type calls its seasons and episodes, which every page names them by."""
