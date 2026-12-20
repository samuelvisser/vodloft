from __future__ import annotations

from datetime import datetime

from pydantic import Field

from backend.api.models.base import ResponseBase
from backend.api.models.collection_contract import CollectionContractsAPIRead


class PublicSessionConfig(ResponseBase):
    ttl_seconds: int


class PublicAdminAuth(ResponseBase):
    enabled: bool = Field(description="Whether admin auth is enabled (derived from presence of a configured password hash)")


class PublicUserAccounts(ResponseBase):
    enabled: bool = Field(description="Whether everyone signs in with their own username and password")


class PublicDemo(ResponseBase):
    """This VODLoft is the public demo, which downloads nothing and starts over every hour."""
    next_reset: datetime
    """When it starts over next."""


class ConfigPublicRead(ResponseBase):
    app_version: str
    login_session: PublicSessionConfig
    admin_auth: PublicAdminAuth
    user_accounts: PublicUserAccounts
    collection_contracts: CollectionContractsAPIRead
    """What each collection type calls its seasons and episodes, which every page names them by."""
    demo: PublicDemo | None = None
    """Set when this VODLoft is the public demo."""
