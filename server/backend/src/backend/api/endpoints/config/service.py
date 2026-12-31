from __future__ import annotations

from config import get_settings
from backend.types.demo_locks import DEMO_LOCKS
from config.demo import demo_mode, next_reset

from backend.db import get_session
from backend.services import single_sign_on
from backend.services.users import accounts_enabled

from backend.api.models.collection_contract import CollectionContractsAPIRead
from backend.api.models.config_public import *
from backend.types.collection_contracts import CONTRACTS, DEFAULT_WORDS
from backend.types.resource_names import RESOURCE_NAMES


def get_public_config() -> ConfigPublicRead:
    s = get_settings()

    ## We assign values very explicitly to prevent ever exposing app secrets to the public API
    config = ConfigPublicRead(
        app_version=s.app_version,
        login_session=PublicSessionConfig(
            ttl_seconds=s.login_session.ttl_seconds
        ),
        admin_auth=PublicAdminAuth(
            enabled=s.admin_auth.enabled
        ),
        user_accounts=_user_accounts(),
        collection_contracts=get_collection_contracts(),
        demo=PublicDemo(next_reset=next_reset(), locks=DEMO_LOCKS) if demo_mode() else None,
    )

    return config

def _user_accounts() -> PublicUserAccounts:
    with get_session() as session:
        provider = single_sign_on.active_provider(session)
        return PublicUserAccounts(
            enabled=accounts_enabled(session),
            single_sign_on=None if provider is None else PublicSingleSignOn(
                label=provider.button_label, passwords=provider.passwords,
            ),
        )


def get_collection_contracts() -> CollectionContractsAPIRead:
    """What each collection type calls its seasons and episodes. It is the same for everyone and holds nothing of the
    Library, so the UI gets it with the public config, before anyone signs in."""
    return CollectionContractsAPIRead.model_validate({
        "words": DEFAULT_WORDS, "types": list(CONTRACTS.values()), "resource_names": RESOURCE_NAMES,
    })
