"""Signing in through an OpenID Connect provider, such as Authentik, Authelia, Keycloak or Pocket ID.

Only user accounts sign in this way: the provider says who someone is, and VODLoft finds the user linked to that
identity. A first sign-in links a user the person was already signed in as (from Your account), or, when the
administrator allows it, the user with the same username, or creates a user with the access template the
administrator chose. Everyone else is refused, so the provider alone never lets someone in.

VODLoft uses the authorization code flow with PKCE, a state and a nonce, and checks the ID token's signature against
the provider's published keys before it believes any of its claims. Talking to the provider happens outside every
write transaction.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlencode, urlparse

import jwt
import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import Settings, User
from backend.security.access import ADMINISTRATOR_TEMPLATE, TEMPLATES
from backend.security.crypto import decrypt_text, encrypt_text
from backend.services import users
from backend.services.errors import ServiceError

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10
# How long VODLoft keeps a provider's discovery document and keys before it asks again.
DISCOVERY_SECONDS = 5 * 60
# How long the provider's clock may differ from VODLoft's.
CLOCK_LEEWAY_SECONDS = 60
# How long someone may take at the provider's sign-in page.
FLOW_SECONDS = 10 * 60
DEFAULT_SCOPES = "openid profile email"
DEFAULT_USERNAME_CLAIM = "preferred_username"


class SingleSignOnError(ServiceError):
    """Something about the provider's settings that VODLoft refuses, with the field it is about."""


class SignInRefused(Exception):
    """A sign-in through the provider that did not work. ``code`` tells the sign-in page what to say."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


# What the sign-in page and Your account say for each code lives in the UI; these are the codes.
PROVIDER_UNREACHABLE = "provider"
CANCELLED = "cancelled"
EXPIRED = "expired"
INVALID_TOKEN = "token"
MISSING_USERNAME = "username"
UNKNOWN_USER = "unknown_user"
DISABLED_USER = "disabled"
LINKED_ELSEWHERE = "linked_elsewhere"
OFF = "off"


# Settings -------------------------------------------------------------------


@dataclass(frozen=True)
class ProviderSettings:
    """The provider as the administrator set it up, with the client secret decrypted."""

    enabled: bool
    provider_name: Optional[str]
    issuer: Optional[str]
    client_id: Optional[str]
    client_secret: Optional[str]
    scopes: str
    username_claim: str
    match_usernames: bool
    create_users: bool
    new_user_template: str
    passwords: bool

    @property
    def button_label(self) -> str:
        return f"Sign in with {self.provider_name}" if self.provider_name else "Sign in with single sign-on"

    @property
    def configured(self) -> bool:
        return bool(self.issuer and self.client_id)


def provider_settings(session: Session) -> ProviderSettings:
    row = session.scalars(select(Settings).order_by(Settings.id).limit(1)).first()
    if row is None:
        return ProviderSettings(
            enabled=False, provider_name=None, issuer=None, client_id=None, client_secret=None,
            scopes=DEFAULT_SCOPES, username_claim=DEFAULT_USERNAME_CLAIM, match_usernames=False,
            create_users=False, new_user_template="viewer", passwords=True,
        )
    return ProviderSettings(
        enabled=row.oidc_enabled,
        provider_name=row.oidc_provider_name,
        issuer=row.oidc_issuer,
        client_id=row.oidc_client_id,
        client_secret=decrypt_text(row.oidc_encrypted_client_secret) if row.oidc_encrypted_client_secret else None,
        scopes=row.oidc_scopes,
        username_claim=row.oidc_username_claim,
        match_usernames=row.oidc_match_usernames,
        create_users=row.oidc_create_users,
        new_user_template=row.oidc_new_user_template,
        passwords=row.oidc_passwords,
    )


def active_provider(session: Session) -> Optional[ProviderSettings]:
    """The provider, while user accounts are on and it is switched on; otherwise ``None``."""
    if not users.accounts_enabled(session):
        return None
    provider = provider_settings(session)
    return provider if provider.enabled and provider.configured else None


@dataclass(frozen=True)
class ProviderChanges:
    """What the administrator saves. A client secret of ``None`` keeps the stored one."""

    enabled: bool
    provider_name: Optional[str]
    issuer: Optional[str]
    client_id: Optional[str]
    client_secret: Optional[str]
    scopes: str
    username_claim: str
    match_usernames: bool
    create_users: bool
    new_user_template: str
    passwords: bool


def _clean(value: Optional[str]) -> Optional[str]:
    value = (value or "").strip()
    return value or None


def check_changes(changes: ProviderChanges, stored: ProviderSettings) -> ProviderChanges:
    """Refuse settings that cannot work, before anything is asked of the provider."""
    issuer = _clean(changes.issuer)
    if issuer is not None:
        parsed = urlparse(issuer)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.query or parsed.fragment:
            raise SingleSignOnError("Enter the provider's issuer address, starting with https://.", field="issuer")
    scopes = " ".join((changes.scopes or "").split()) or DEFAULT_SCOPES
    if "openid" not in scopes.split():
        raise SingleSignOnError("The scopes need openid.", field="scopes")
    claim = (changes.username_claim or "").strip() or DEFAULT_USERNAME_CLAIM
    if not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,64}", claim):
        raise SingleSignOnError("Enter the name of one claim, such as preferred_username.", field="usernameClaim")
    template = changes.new_user_template
    if template not in TEMPLATES or template == ADMINISTRATOR_TEMPLATE:
        raise SingleSignOnError("Choose what a new user may do. Make administrators yourself.", field="newUserTemplate")
    secret = changes.client_secret if changes.client_secret and changes.client_secret.strip() else None
    if changes.enabled:
        missing = {}
        if issuer is None:
            missing["issuer"] = "Enter the provider's issuer address."
        if _clean(changes.client_id) is None:
            missing["clientId"] = "Enter the client ID the provider gave VODLoft."
        if secret is None and not stored.client_secret:
            missing["clientSecret"] = "Enter the client secret the provider gave VODLoft."
        if missing:
            first, message = next(iter(missing.items()))
            raise SingleSignOnError(message, field=first, other_fields={k: v for k, v in missing.items() if k != first})
    return ProviderChanges(
        enabled=changes.enabled,
        provider_name=_clean(changes.provider_name),
        issuer=issuer,
        client_id=_clean(changes.client_id),
        client_secret=secret.strip() if secret else None,
        scopes=scopes,
        username_claim=claim,
        match_usernames=changes.match_usernames,
        create_users=changes.create_users,
        new_user_template=template,
        passwords=changes.passwords,
    )


def save_settings(session: Session, changes: ProviderChanges, *, issuer: Optional[str]) -> None:
    """Store checked settings. ``issuer`` is the provider's own spelling of it, from its discovery document."""
    row = users.settings_row(session)
    if changes.enabled and not row.user_accounts_enabled:
        raise SingleSignOnError("Turn on user accounts first.", field="enabled", status_code=409)
    row.oidc_enabled = changes.enabled
    row.oidc_provider_name = changes.provider_name
    row.oidc_issuer = issuer or changes.issuer
    row.oidc_client_id = changes.client_id
    if changes.client_secret is not None:
        encrypted = encrypt_text(changes.client_secret)
        if encrypted is None:
            raise RuntimeError("VODLoft cannot protect the client secret")
        row.oidc_encrypted_client_secret = encrypted.decode("ascii")
    row.oidc_scopes = changes.scopes
    row.oidc_username_claim = changes.username_claim
    row.oidc_match_usernames = changes.match_usernames
    row.oidc_create_users = changes.create_users
    row.oidc_new_user_template = changes.new_user_template
    row.oidc_passwords = changes.passwords
    session.flush()


def password_allowed(session: Session, user: User) -> bool:
    """Whether ``user`` may sign in with a password. Administrators always may, so the provider never locks them out."""
    provider = active_provider(session)
    if provider is None or provider.passwords:
        return True
    return users.is_administrator(user)


def configured_issuer(session: Session) -> Optional[str]:
    return session.scalars(select(Settings.oidc_issuer).order_by(Settings.id).limit(1)).first()


def linked_name(user: User, issuer: Optional[str]) -> Optional[str]:
    """What the user is called at the provider they are linked to, while it is still the configured ``issuer``."""
    if user.oidc_subject is None or issuer is None or user.oidc_issuer != issuer:
        return None
    return user.oidc_name or user.oidc_subject


def linked_users(session: Session, issuer: Optional[str]) -> int:
    if issuer is None:
        return 0
    return len(session.scalars(select(User.id).where(User.oidc_issuer == issuer, User.oidc_subject.is_not(None))).all())


# Talking to the provider ----------------------------------------------------


@dataclass(frozen=True)
class Discovery:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    userinfo_endpoint: Optional[str]
    signing_algorithms: tuple[str, ...]
    token_auth_methods: tuple[str, ...]


@dataclass
class _Cached:
    value: Any
    until: float


_cache: dict[str, _Cached] = {}
_cache_lock = threading.Lock()


def _remembered(key: str) -> Any:
    with _cache_lock:
        entry = _cache.get(key)
        return entry.value if entry is not None and entry.until > time.monotonic() else None


def _remember(key: str, value: Any) -> None:
    with _cache_lock:
        _cache[key] = _Cached(value, time.monotonic() + DISCOVERY_SECONDS)


def _forget(key: str) -> None:
    with _cache_lock:
        _cache.pop(key, None)


def _get_json(url: str) -> dict[str, Any]:
    response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS, headers={"Accept": "application/json"})
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("the answer is not a JSON object")
    return data


def _same_issuer(a: str, b: str) -> bool:
    return a.rstrip("/") == b.rstrip("/")


def discover(issuer: str, *, fresh: bool = False) -> Discovery:
    """The provider's discovery document. Raises ``SignInRefused(PROVIDER_UNREACHABLE)`` with what went wrong."""
    key = f"discovery:{issuer}"
    if not fresh and (known := _remembered(key)) is not None:
        return known
    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    try:
        data = _get_json(url)
    except (requests.RequestException, ValueError) as exc:
        raise SignInRefused(PROVIDER_UNREACHABLE, f"VODLoft could not read {url}: {exc}") from exc
    try:
        found = Discovery(
            issuer=str(data["issuer"]),
            authorization_endpoint=str(data["authorization_endpoint"]),
            token_endpoint=str(data["token_endpoint"]),
            jwks_uri=str(data["jwks_uri"]),
            userinfo_endpoint=str(data["userinfo_endpoint"]) if data.get("userinfo_endpoint") else None,
            signing_algorithms=tuple(data.get("id_token_signing_alg_values_supported") or ("RS256",)),
            token_auth_methods=tuple(data.get("token_endpoint_auth_methods_supported") or ("client_secret_basic",)),
        )
    except KeyError as exc:
        raise SignInRefused(PROVIDER_UNREACHABLE, f"The provider's discovery document has no {exc.args[0]}.") from exc
    if not _same_issuer(found.issuer, issuer):
        raise SignInRefused(
            PROVIDER_UNREACHABLE, f"The provider calls itself {found.issuer}, not {issuer}. Use its own address.",
        )
    _remember(key, found)
    return found


def check_provider(issuer: str) -> Discovery:
    """Read the discovery document again, for the settings page. Raises a ``SingleSignOnError`` on the issuer."""
    try:
        return discover(issuer, fresh=True)
    except SignInRefused as refused:
        raise SingleSignOnError(str(refused), field="issuer") from refused


def _signing_keys(discovery: Discovery, *, fresh: bool = False) -> jwt.PyJWKSet:
    key = f"jwks:{discovery.jwks_uri}"
    if not fresh and (known := _remembered(key)) is not None:
        return known
    try:
        keys = jwt.PyJWKSet.from_dict(_get_json(discovery.jwks_uri))
    except (requests.RequestException, ValueError, jwt.PyJWTError) as exc:
        raise SignInRefused(PROVIDER_UNREACHABLE, f"VODLoft could not read the provider's keys: {exc}") from exc
    _remember(key, keys)
    return keys


def _code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


@dataclass(frozen=True)
class Flow:
    """What VODLoft remembers, in a cookie, while someone is at the provider's sign-in page."""

    state: str
    nonce: str
    verifier: str
    redirect_uri: str
    # Where the browser goes afterwards: VODLoft's own address, or the UI's in development.
    return_to: str
    # Set when a signed-in user links their account.
    link_user_id: Optional[int] = None
    expires: float = field(default_factory=lambda: time.time() + FLOW_SECONDS)

    def to_cookie(self) -> str:
        payload = json.dumps({
            "s": self.state, "n": self.nonce, "v": self.verifier, "r": self.redirect_uri, "t": self.return_to,
            "u": self.link_user_id, "e": self.expires,
        })
        return (encrypt_text(payload) or b"").decode("ascii")

    @staticmethod
    def from_cookie(value: Optional[str]) -> Optional["Flow"]:
        raw = decrypt_text(value) if value else None
        if not raw:
            return None
        try:
            data = json.loads(raw)
            flow = Flow(
                state=str(data["s"]), nonce=str(data["n"]), verifier=str(data["v"]), redirect_uri=str(data["r"]),
                return_to=str(data["t"]), link_user_id=None if data.get("u") is None else int(data["u"]),
                expires=float(data["e"]),
            )
        except (ValueError, KeyError, TypeError):
            return None
        return flow if flow.expires > time.time() else None


def start(provider: ProviderSettings, *, redirect_uri: str, return_to: str, link_user_id: Optional[int]) -> tuple[str, Flow]:
    """The address of the provider's sign-in page, and what to remember until the browser comes back."""
    discovery = discover(provider.issuer or "")
    flow = Flow(
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        verifier=secrets.token_urlsafe(64),
        redirect_uri=redirect_uri,
        return_to=return_to,
        link_user_id=link_user_id,
    )
    query = urlencode({
        "response_type": "code",
        "client_id": provider.client_id,
        "redirect_uri": redirect_uri,
        "scope": provider.scopes,
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": _code_challenge(flow.verifier),
        "code_challenge_method": "S256",
    })
    separator = "&" if "?" in discovery.authorization_endpoint else "?"
    return f"{discovery.authorization_endpoint}{separator}{query}", flow


@dataclass(frozen=True)
class Identity:
    """Who the provider says signed in."""

    issuer: str
    subject: str
    username: Optional[str]


def _exchange_code(provider: ProviderSettings, discovery: Discovery, code: str, flow: Flow) -> dict[str, Any]:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": flow.redirect_uri,
        "code_verifier": flow.verifier,
    }
    auth = None
    if "client_secret_basic" in discovery.token_auth_methods or "client_secret_post" not in discovery.token_auth_methods:
        auth = (provider.client_id or "", provider.client_secret or "")
    else:
        data.update(client_id=provider.client_id or "", client_secret=provider.client_secret or "")
    try:
        response = requests.post(
            discovery.token_endpoint, data=data, auth=auth, timeout=REQUEST_TIMEOUT_SECONDS,
            headers={"Accept": "application/json"},
        )
    except requests.RequestException as exc:
        raise SignInRefused(PROVIDER_UNREACHABLE, f"VODLoft could not reach the provider's token endpoint: {exc}") from exc
    if response.status_code >= 400:
        # The provider's explanation, such as invalid_client, without the request.
        try:
            reason = response.json().get("error") or response.status_code
        except ValueError:
            reason = response.status_code
        raise SignInRefused(INVALID_TOKEN, f"The provider refused the sign-in code: {reason}")
    try:
        tokens = response.json()
    except ValueError as exc:
        raise SignInRefused(INVALID_TOKEN, "The provider's token answer is not JSON") from exc
    if not isinstance(tokens, dict) or not tokens.get("id_token"):
        raise SignInRefused(INVALID_TOKEN, "The provider sent no ID token. Check that the scopes include openid.")
    return tokens


def _verified_claims(provider: ProviderSettings, discovery: Discovery, id_token: str, flow: Flow) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError as exc:
        raise SignInRefused(INVALID_TOKEN, f"The ID token cannot be read: {exc}") from exc
    algorithm = header.get("alg")
    allowed = [alg for alg in discovery.signing_algorithms if alg and alg != "none"]
    if algorithm not in allowed:
        raise SignInRefused(INVALID_TOKEN, f"The ID token is signed with {algorithm}, which the provider does not offer.")

    if algorithm.startswith("HS"):
        # Signed with the client secret, as some providers do when they have no key of their own.
        key: Any = (provider.client_secret or "").encode()
    else:
        key = _public_key(discovery, header.get("kid"))
    try:
        claims = jwt.decode(
            id_token,
            key=key,
            algorithms=[algorithm],
            audience=provider.client_id,
            issuer=discovery.issuer,
            leeway=CLOCK_LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise SignInRefused(INVALID_TOKEN, f"The ID token is not valid: {exc}") from exc
    if not secrets.compare_digest(str(claims.get("nonce", "")), flow.nonce):
        raise SignInRefused(INVALID_TOKEN, "The ID token is not the answer to this sign-in.")
    audience = claims.get("aud")
    if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != provider.client_id:
        raise SignInRefused(INVALID_TOKEN, "The ID token was given to another client.")
    return claims


def _public_key(discovery: Discovery, key_id: Optional[str]) -> Any:
    for fresh in (False, True):
        keys = _signing_keys(discovery, fresh=fresh)
        matching = [key for key in keys.keys if key_id is None or key.key_id == key_id]
        if key_id is None and len(matching) > 1:
            matching = [key for key in matching if getattr(key, "public_key_use", None) in (None, "sig")][:1]
        if matching:
            return matching[0].key
        # The provider may have rotated its keys since VODLoft read them.
    raise SignInRefused(INVALID_TOKEN, "The ID token is signed with a key the provider does not publish.")


def _userinfo(discovery: Discovery, access_token: Optional[str]) -> dict[str, Any]:
    if not discovery.userinfo_endpoint or not access_token:
        return {}
    try:
        response = requests.get(
            discovery.userinfo_endpoint, timeout=REQUEST_TIMEOUT_SECONDS,
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.info("The provider's userinfo endpoint did not answer: %s", exc)
        return {}
    return data if isinstance(data, dict) else {}


def finish(provider: ProviderSettings, *, code: str, flow: Flow) -> Identity:
    """Turn the code the browser brought back into a checked identity."""
    discovery = discover(provider.issuer or "")
    tokens = _exchange_code(provider, discovery, code, flow)
    claims = _verified_claims(provider, discovery, str(tokens["id_token"]), flow)
    username = claims.get(provider.username_claim)
    if not isinstance(username, str) or not username.strip():
        # Many providers only put profile claims in the userinfo answer.
        info = _userinfo(discovery, tokens.get("access_token"))
        if str(info.get("sub", "")) == str(claims["sub"]):
            username = info.get(provider.username_claim)
    return Identity(
        issuer=discovery.issuer,
        subject=str(claims["sub"]),
        username=username.strip() if isinstance(username, str) and username.strip() else None,
    )


# Finding the user -----------------------------------------------------------


def _as_username(value: str) -> str:
    """A VODLoft username made from the provider's: an email address gives its part before the @."""
    local = value.split("@", 1)[0] if "@" in value else value
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", local).strip("-._")[:64]
    return cleaned if len(cleaned) >= 2 else ""


def _free_username(session: Session, wanted: str) -> str:
    if users.find_user(session, wanted) is None:
        return wanted
    for number in range(2, 1000):
        candidate = f"{wanted[:60]}-{number}"
        if users.find_user(session, candidate) is None:
            return candidate
    raise SignInRefused(MISSING_USERNAME, "Every username like this one is taken.")


def _link(user: User, identity: Identity) -> None:
    user.oidc_issuer = identity.issuer
    user.oidc_subject = identity.subject
    user.oidc_name = identity.username


def resolve_user(session: Session, provider: ProviderSettings, identity: Identity, *, link_user_id: Optional[int]) -> User:
    """The user ``identity`` signs in as, linking or creating one where the settings allow it.

    Runs inside a write transaction and may run twice.
    """
    linked = session.scalars(
        select(User).where(User.oidc_issuer == identity.issuer, User.oidc_subject == identity.subject)
    ).first()

    if link_user_id is not None:
        user = session.get(User, link_user_id)
        if user is None or not user.is_enabled:
            raise SignInRefused(EXPIRED, "The user who asked to link is gone.")
        if linked is not None and linked.id != user.id:
            raise SignInRefused(LINKED_ELSEWHERE, f"This identity is already linked to {linked.username}.")
        _link(user, identity)
        session.flush()
        return user

    if linked is not None:
        if not linked.is_enabled:
            raise SignInRefused(DISABLED_USER)
        if identity.username and linked.oidc_name != identity.username:
            linked.oidc_name = identity.username
        return linked

    wanted = _as_username(identity.username or "")
    if provider.match_usernames and wanted:
        user = users.find_user(session, wanted)
        if user is not None and user.oidc_subject is None:
            if not user.is_enabled:
                raise SignInRefused(DISABLED_USER)
            _link(user, identity)
            session.flush()
            return user

    if not provider.create_users:
        raise SignInRefused(UNKNOWN_USER)
    if not wanted:
        raise SignInRefused(MISSING_USERNAME, f"The provider sent no usable {provider.username_claim}.")
    user = users.create_user(
        session,
        username=_free_username(session, wanted),
        password_hash=None,
        access=users.AccessList.from_template(provider.new_user_template),
        must_change_password=False,
    )
    _link(user, identity)
    session.flush()
    return user


def unlink(session: Session, user: User) -> None:
    """Forget the user's identity at the provider. A user without a password must get one first."""
    if user.oidc_subject is None:
        return
    if user.password_hash is None:
        raise SingleSignOnError(
            f"{user.username} has no password, so they could not sign in any more. Give them a password first.",
            status_code=409,
        )
    user.oidc_issuer = None
    user.oidc_subject = None
    user.oidc_name = None
    session.flush()
