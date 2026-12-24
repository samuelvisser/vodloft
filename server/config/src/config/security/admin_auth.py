from .passwords import verify_scrypt
from ..registry import get_settings


class AdminAuth:
    """The administrator password from the settings, which signs in while no user account can."""

    def __init__(self):
        settings = get_settings().admin_auth
        self._hash = settings.password_hash
        self._is_enabled = settings.enabled

    @property
    def is_enabled(self) -> bool:
        return self._is_enabled

    def verify(self, candidate: str) -> bool:
        if not self.is_enabled:
            return False
        if self._hash.startswith("scrypt$"):
            return verify_scrypt(candidate, str(self._hash))
        return False
