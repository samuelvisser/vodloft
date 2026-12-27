from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, Optional
import requests

from .config import DeviceAuthConfig, OAuthTokens, get_default_config, DeviceAuthStatus
from .storage import TokenStore

from config import get_settings  # type: ignore

logger = logging.getLogger(__name__)
# Downloads, listings and the API all ask for the token, each with a client of its own. One of them renews it at a
# time, so they do not all send the same refresh token, and a renewed refresh token is not lost to a second renewal.
_refresh_lock = threading.Lock()
# The issuer's answers that are worth asking again later rather than reading as a refused sign-in.
_TRANSIENT_CODES = frozenset({408, 429})

class DeviceAuthClient:
    """
    RFC 8628-compliant device authorization grant.
    """

    def __init__(self, config: Optional[DeviceAuthConfig] = None, store: Optional[TokenStore] = None, session: Optional[requests.Session] = None):
        # Prefer explicit config; otherwise derive from VODLoft settings
        self.config = config or get_default_config()
        self.store = store or TokenStore()
        self.session = session or requests.Session()
        self._store_key = self.make_store_key()

    # ---------- Public API ----------

    def make_store_key(self) -> str:
        return f"{self.config.issuer}|{self.config.client_id}|{self.config.audience}|{self.config.scope}"

    def ensure_token(self) -> OAuthTokens:
        token = self.get_token()
        if token:
            return token

        rec = self._device_authorize_interactive()
        self.store.save(self._store_key, rec)
        return OAuthTokens(**rec.__dict__)

    def get_token(self) -> Optional[OAuthTokens]:
        """The access token, renewed when it is about to run out. None when VODLoft is not signed in, or The Daily Wire
        refused to renew the sign-in, which signs VODLoft out. Raises when the issuer could not be asked."""
        rec = self.store.load(self._store_key)
        if rec and rec.expires_at - time.time() > 60:
            return OAuthTokens(**rec.__dict__)
        if not (rec and rec.refresh_token):
            return None

        with _refresh_lock:
            # Another caller may have renewed it while this one waited.
            rec = self.store.load(self._store_key)
            if rec and rec.expires_at - time.time() > 60:
                return OAuthTokens(**rec.__dict__)
            if not (rec and rec.refresh_token):
                return None
            refreshed = self._refresh(rec.refresh_token)
            if refreshed is None:
                return None
            self.store.save(self._store_key, refreshed)
            return OAuthTokens(**refreshed.__dict__)

    def revoke(self) -> None:
        from ..membership import remember_level

        self.store.delete(self._store_key)
        remember_level(None)

    def start_device_flow(self) -> Dict[str, Any]:
        return self._start_device_flow()

    def poll_until_authorized(
        self, device_code: str, interval: int, expires_in: int, stop: Optional[Callable[[float], bool]] = None,
    ) -> OAuthTokens:
        """Ask until the user entered the code. ``stop`` waits the seconds it is given and tells whether to give up;
        giving up or a code the user turned down raises PermissionError, a code that ran out RuntimeError."""
        from ..membership import look_up_level

        rec = self._poll_for_token(device_code, interval, expires_in, stop=stop)
        self.store.save(self._store_key, rec)
        # Once per sign-in: the badges show an open lock on what the account's level gives.
        look_up_level()
        return OAuthTokens(**rec.__dict__)

    def status(self) -> DeviceAuthStatus:
        rec = self.store.load(self._store_key)

        if not rec:
            return DeviceAuthStatus(authenticated=False, contains_refresh_token=False)
        else:
            return DeviceAuthStatus(
                authenticated=True,
                contains_refresh_token=bool(rec.refresh_token),
                expires_at=rec.expires_at,
            )

    # ---------- Internals ----------

    def _start_device_flow(self) -> Dict[str, Any]:
        payload = {
            "client_id": self.config.client_id,
            "scope": self.config.scope,
        }
        if self.config.audience:
            payload["audience"] = self.config.audience

        r = self.session.post(self.config.device_authorization_endpoint, data=payload, timeout=30)
        r.raise_for_status()
        j = r.json()
        return {
            "device_code": j["device_code"],
            "user_code": j["user_code"],
            "verification_uri": j["verification_uri"],
            "verification_uri_complete": j.get("verification_uri_complete"),
            "expires_in": int(j["expires_in"]),
            "interval": int(j.get("interval", 5)),
        }

    def _poll_for_token(
        self, device_code: str, interval: int, expires_in: int, stop: Optional[Callable[[float], bool]] = None,
    ) -> OAuthTokens | None:
        import time as _t
        start = _t.time()
        current_interval = max(1, interval)

        def _wait(seconds: float):
            if stop is not None:
                if stop(seconds):
                    raise PermissionError("Signing in was cancelled.")
            else:
                _t.sleep(seconds)

        while True:
            if stop is not None and stop(0):
                raise PermissionError("Signing in was cancelled.")

            if _t.time() - start > expires_in:
                raise RuntimeError("Device code expired before authorization.")

            data = {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": device_code,
                "client_id": self.config.client_id,
            }
            r = self.session.post(self.config.token_endpoint, data=data, timeout=30)
            if r.status_code == 200:
                j = r.json()
                return self._to_record(j)
            else:
                try:
                    e = r.json()
                except Exception:
                    r.raise_for_status()
                    raise

                err = e.get("error")
                if err == "authorization_pending":
                    _wait(current_interval)
                    continue
                elif err == "slow_down":
                    current_interval += 5
                    _wait(current_interval)
                    continue
                elif err == "access_denied":
                    raise PermissionError("User denied the request.")
                elif err == "expired_token":
                    raise RuntimeError("The device_code expired.")
                else:
                    raise RuntimeError(f"Token polling failed: {e}")

    def _device_authorize_interactive(self) -> OAuthTokens:
        start = self._start_device_flow()
        if start.get("verification_uri_complete"):
            print("To authorize, visit:", start["verification_uri_complete"])
        else:
            print("To authorize, visit:", start["verification_uri"])

        print("Enter code:", start["user_code"])
        return self._poll_for_token(start["device_code"], start["interval"], start["expires_in"])

    def _refresh(self, refresh_token: str) -> Optional[OAuthTokens]:
        data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": self.config.client_id,
        }
        r = self.session.post(self.config.token_endpoint, data=data, timeout=30)
        if r.status_code == 200:
            return self._to_record(r.json(), existing_refresh=refresh_token)
        if r.status_code >= 500 or r.status_code in _TRANSIENT_CODES:
            # The issuer could not answer now: the sign-in may still be good, so it is kept.
            r.raise_for_status()
        try:
            error = r.json().get("error")
        except Exception:
            error = None
        if error == "invalid_grant":
            # The refresh token was revoked or ran out: the stored sign-in is no good any more, so VODLoft shows
            # itself signed out and the user knows to sign in again.
            logger.warning("The Daily Wire refused to renew VODLoft's sign-in; sign in again under Settings, Sites, Authentication")
            self.revoke()
        return None

    @staticmethod
    def _to_record(j: Dict[str, Any], existing_refresh: Optional[str] = None) -> OAuthTokens:
        import time as _t
        expires_in = int(j.get("expires_in", 3600))
        refresh_token = j.get("refresh_token") or existing_refresh
        return OAuthTokens(
            access_token=j["access_token"],
            refresh_token=refresh_token,
            token_type=j.get("token_type", "Bearer"),
            scope=j.get("scope"),
            expires_at=_t.time() + expires_in - 30,
        )
