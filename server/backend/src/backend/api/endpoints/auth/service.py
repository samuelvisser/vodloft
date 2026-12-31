from __future__ import annotations

from sqlalchemy.orm import Session

from backend.api.models.auth import AuthMeRead, AuthUserRead, SiteRulesRead
from backend.db.models import User
from backend.security.access import Access
from backend.services import single_sign_on, users


def describe_access(session: Session, access: Access) -> AuthMeRead:
    user = session.get(User, access.user_id) if access.user_id is not None else None
    return AuthMeRead(
        accounts_enabled=users.accounts_enabled(session),
        recovery=access.recovery,
        user=None if user is None else AuthUserRead(
            id=user.id,
            username=user.username,
            template_key=user.template_key,
            must_change_password=user.must_change_password,
            has_password=user.password_hash is not None,
            single_sign_on=single_sign_on.linked_name(user, single_sign_on.configured_issuer(session)),
        ),
        levels={area.value: level.value for area, level in access.levels.items()},
        administrator=access.is_administrator,
        sites=None if access.site_rules is None else SiteRulesRead.model_validate(access.site_rules, from_attributes=True),
        members_only=access.members_only,
        delete_files=access.delete_files,
    )
