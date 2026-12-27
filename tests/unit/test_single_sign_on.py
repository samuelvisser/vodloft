"""Signing in through an OpenID Connect provider, against a provider faked in this file."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from config.security.passwords import derive_admin_password_client_value

ISSUER = "https://id.example.test/application/o/vodloft/"
CLIENT_ID = "vodloft"
CLIENT_SECRET = "client-secret"


def pw(password: str) -> str:
    """What the browser sends for a password."""
    return derive_admin_password_client_value(password)


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from backend.db import core
    from backend.db.core import Base
    import backend.db.models  # noqa: F401  (registers every table)
    from backend.db.models import Settings

    path = tmp_path / "vodloft-sso.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False})
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(core, "_engine", engine)
    monkeypatch.setattr(core, "_SessionLocal", factory)
    monkeypatch.setattr(core, "_db_path", path)
    Base.metadata.create_all(engine)
    with factory() as session:
        session.add(Settings(onboarding_completed=True))
        session.commit()
    yield factory
    engine.dispose()


@pytest.fixture
def app(database):
    from backend.app import create_app

    return create_app()


def client(app) -> TestClient:
    # No ``with``: the app's lifespan would start the scheduler.
    return TestClient(app)


def sign_in(c: TestClient, password: str, username: str):
    return c.post("/api/v1/auth/login", json={"username": username, "passwordHash": pw(password)})


def turn_accounts_on(c: TestClient, username: str = "samuel", password: str = "admin-password"):
    return c.put("/api/v1/users/settings", json={
        "enabled": True,
        "firstAdministrator": {"username": username, "passwordHash": pw(password)},
    })


@dataclass
class FakeProvider:
    """Answers discovery, keys and token requests, and remembers who signs in next."""

    key: Any = field(default_factory=lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048))
    subject: str = "user-1"
    username: str | None = "alice"
    nonces: dict[str, str] = field(default_factory=dict)
    token_requests: list[dict] = field(default_factory=list)
    issued_nonce: str | None = None

    def discovery(self) -> dict:
        return {
            "issuer": ISSUER,
            "authorization_endpoint": "https://id.example.test/authorize/",
            "token_endpoint": "https://id.example.test/token/",
            "jwks_uri": "https://id.example.test/jwks/",
            "userinfo_endpoint": "https://id.example.test/userinfo/",
            "id_token_signing_alg_values_supported": ["RS256"],
        }

    def jwks(self) -> dict:
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**public, "kid": "key-1", "use": "sig", "alg": "RS256"}]}

    def id_token(self, **overrides) -> str:
        now = int(time.time())
        claims = {
            "iss": ISSUER, "aud": CLIENT_ID, "sub": self.subject, "iat": now, "exp": now + 300,
            "nonce": self.issued_nonce,
        }
        if self.username is not None:
            claims["preferred_username"] = self.username
        claims.update(overrides)
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "key-1"})


class _Answer:
    def __init__(self, data: dict, status: int = 200) -> None:
        self._data = data
        self.status_code = status

    def json(self) -> dict:
        return self._data

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(str(self.status_code))


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch):
    from backend.services import single_sign_on

    fake = FakeProvider()
    single_sign_on._cache.clear()

    def get(url: str, **_kwargs):
        if url.endswith("/.well-known/openid-configuration"):
            return _Answer(fake.discovery())
        if url == fake.discovery()["jwks_uri"]:
            return _Answer(fake.jwks())
        if url == fake.discovery()["userinfo_endpoint"]:
            return _Answer({"sub": fake.subject})
        raise AssertionError(f"unexpected GET {url}")

    def post(url: str, data: dict, auth=None, **_kwargs):
        assert url == fake.discovery()["token_endpoint"]
        assert auth == (CLIENT_ID, CLIENT_SECRET)
        fake.token_requests.append(data)
        return _Answer({"id_token": fake.id_token(), "access_token": "at"})

    monkeypatch.setattr(single_sign_on.requests, "get", get)
    monkeypatch.setattr(single_sign_on.requests, "post", post)
    yield fake
    single_sign_on._cache.clear()


def set_up(c: TestClient, **settings) -> None:
    body = {
        "enabled": True, "providerName": "Authentik", "issuer": ISSUER, "clientId": CLIENT_ID,
        "clientSecret": CLIENT_SECRET, **settings,
    }
    answer = c.put("/api/v1/users/single-sign-on", json=body)
    assert answer.status_code == 200, answer.text


def sso_sign_in(c: TestClient, fake: FakeProvider, *, link: bool = False) -> str:
    """Go through the provider's sign-in page; returns where VODLoft sends the browser afterwards."""
    started = c.get("/api/v1/auth/oidc/start" + ("?link=true" if link else ""), follow_redirects=False)
    assert started.status_code == 303, started.text
    query = parse_qs(urlparse(started.headers["location"]).query)
    if "state" not in query:
        return started.headers["location"]
    assert query["code_challenge_method"] == ["S256"]
    fake.issued_nonce = query["nonce"][0]
    back = c.get(
        "/api/v1/auth/oidc/callback", params={"code": "the-code", "state": query["state"][0]}, follow_redirects=False,
    )
    assert back.status_code == 303, back.text
    return back.headers["location"]


def test_saving_checks_the_provider_and_never_returns_the_secret(app, provider):
    c = client(app)
    turn_accounts_on(c)
    set_up(c)
    settings = c.get("/api/v1/users/single-sign-on").json()
    assert settings["clientSecretConfigured"] is True
    assert "clientSecret" not in settings
    assert settings["issuer"] == ISSUER
    public = c.get("/api/v1/config/public").json()["userAccounts"]
    assert public["singleSignOn"] == {"label": "Sign in with Authentik", "passwords": True}


def test_switching_on_needs_user_accounts_and_the_client(app, provider):
    c = client(app)
    turn_accounts_on(c)
    answer = c.put("/api/v1/users/single-sign-on", json={"enabled": True, "issuer": ISSUER})
    assert answer.status_code == 422
    fields = {item["loc"][-1] for item in answer.json()["detail"]}
    assert fields == {"clientId", "clientSecret"}


def test_an_unknown_identity_is_refused_without_creating_users(app, provider):
    c = client(app)
    turn_accounts_on(c)
    set_up(c)
    anonymous = client(app)
    assert sso_sign_in(anonymous, provider).endswith("/?ssoError=unknown_user")
    assert anonymous.get("/api/v1/auth/me").status_code == 401


def test_a_first_sign_in_can_create_a_user_without_a_password(app, provider):
    c = client(app)
    turn_accounts_on(c)
    set_up(c, createUsers=True, newUserTemplate="viewer")
    alice = client(app)
    assert sso_sign_in(alice, provider) == "http://testserver/"
    me = alice.get("/api/v1/auth/me").json()
    assert me["user"]["username"] == "alice"
    assert me["user"]["hasPassword"] is False
    assert me["user"]["singleSignOn"] == "alice"
    assert me["administrator"] is False
    assert provider.token_requests[0]["code_verifier"]
    # The same identity signs in to the same user again.
    again = client(app)
    sso_sign_in(again, provider)
    assert again.get("/api/v1/auth/me").json()["user"]["id"] == me["user"]["id"]


def test_matching_usernames_links_an_existing_user(app, provider):
    c = client(app)
    turn_accounts_on(c, username="alice")
    set_up(c, matchUsernames=True)
    alice = client(app)
    sso_sign_in(alice, provider)
    assert alice.get("/api/v1/auth/me").json()["user"]["username"] == "alice"


def test_a_signed_in_user_links_their_account_and_can_unlink_it(app, provider):
    c = client(app)
    turn_accounts_on(c, username="samuel")
    set_up(c)
    provider.username = "someone-else"
    assert sso_sign_in(c, provider, link=True) == "http://testserver/account?sso=linked"
    assert c.get("/api/v1/auth/me").json()["user"]["singleSignOn"] == "someone-else"

    fresh = client(app)
    sso_sign_in(fresh, provider)
    assert fresh.get("/api/v1/auth/me").json()["user"]["username"] == "samuel"

    assert c.delete("/api/v1/auth/oidc/link").status_code == 204
    assert c.get("/api/v1/auth/me").json()["user"]["singleSignOn"] is None


def test_a_user_without_a_password_cannot_be_unlinked(app, provider):
    c = client(app)
    turn_accounts_on(c)
    set_up(c, createUsers=True)
    sso_sign_in(client(app), provider)
    alice = next(user for user in c.get("/api/v1/users").json() if user["username"] == "alice")
    assert c.delete(f"/api/v1/users/{alice['id']}/single-sign-on").status_code == 409


def test_a_forged_or_replayed_token_is_refused(app, provider, monkeypatch):
    c = client(app)
    turn_accounts_on(c)
    set_up(c, createUsers=True)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    honest = provider.id_token
    monkeypatch.setattr(provider, "id_token", lambda **kw: jwt.encode(
        jwt.decode(honest(**kw), options={"verify_signature": False}), other_key, algorithm="RS256",
        headers={"kid": "key-1"},
    ))
    assert sso_sign_in(client(app), provider).endswith("ssoError=token")

    monkeypatch.setattr(provider, "id_token", lambda **kw: honest(nonce="someone-elses", **kw))
    assert sso_sign_in(client(app), provider).endswith("ssoError=token")


def test_a_callback_without_the_flow_cookie_is_refused(app, provider):
    c = client(app)
    turn_accounts_on(c)
    set_up(c, createUsers=True)
    back = client(app).get("/api/v1/auth/oidc/callback?code=x&state=y", follow_redirects=False)
    assert back.headers["location"].endswith("ssoError=expired")


def test_without_passwords_only_administrators_use_one(app, provider):
    c = client(app)
    turn_accounts_on(c, username="samuel", password="admin-password")
    assert c.post("/api/v1/users", json={
        "username": "bob", "passwordHash": pw("bob-password"),
        "access": {"templateKey": "viewer", "levels": {"library": "view"}},
    }).status_code == 201
    set_up(c, passwords=False)
    assert sign_in(client(app), "bob-password", "bob").status_code == 400
    assert sign_in(client(app), "admin-password", "samuel").status_code == 204
