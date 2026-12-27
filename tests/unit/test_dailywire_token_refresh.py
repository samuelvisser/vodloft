"""Renewing The Daily Wire's access token: one caller at a time, and a refused renewal signs VODLoft out."""
from __future__ import annotations

import threading
import time

import pytest
import requests

from sources.dailywire.auth.client import DeviceAuthClient
from sources.dailywire.auth.config import DeviceAuthConfig, OAuthTokens


class _Store:
    def __init__(self, record: OAuthTokens | None):
        self.record = record

    def load(self, _key):
        return self.record

    def save(self, _key, record):
        self.record = record

    def delete(self, _key):
        self.record = None


class _Answer:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        raise requests.HTTPError(f"{self.status_code}")


class _Issuer:
    def __init__(self, answer: _Answer, *, wait: threading.Event | None = None):
        self.answer = answer
        self.wait = wait
        self.posts = 0

    def post(self, _url, data, timeout):
        self.posts += 1
        if self.wait is not None:
            self.wait.wait(5)
        return self.answer


def _client(store: _Store, issuer: _Issuer) -> DeviceAuthClient:
    config = DeviceAuthConfig(issuer="https://issuer.example", client_id="id", scope="openid", audience="aud")
    return DeviceAuthClient(config=config, store=store, session=issuer)


def _expiring() -> OAuthTokens:
    return OAuthTokens(access_token="old", refresh_token="refresh", token_type="Bearer", expires_at=time.time() + 10)


def test_callers_that_find_the_token_running_out_renew_it_once():
    store = _Store(_expiring())
    release = threading.Event()
    issuer = _Issuer(_Answer(200, {"access_token": "new", "expires_in": 3600}), wait=release)
    tokens: list = []
    callers = [threading.Thread(target=lambda: tokens.append(_client(store, issuer).get_token())) for _ in range(4)]
    for caller in callers:
        caller.start()
    time.sleep(0.2)
    release.set()
    for caller in callers:
        caller.join(5)

    assert issuer.posts == 1
    assert [token.access_token for token in tokens] == ["new"] * 4


def test_a_refused_renewal_signs_vodloft_out(monkeypatch):
    monkeypatch.setattr("sources.dailywire.membership.remember_level", lambda _level: None)
    store = _Store(_expiring())
    client = _client(store, _Issuer(_Answer(403, {"error": "invalid_grant"})))

    assert client.get_token() is None
    assert store.record is None
    assert client.status().authenticated is False


@pytest.mark.parametrize("code", [429, 503])
def test_an_issuer_that_cannot_answer_now_keeps_the_sign_in(code):
    store = _Store(_expiring())
    client = _client(store, _Issuer(_Answer(code, {})))

    with pytest.raises(requests.HTTPError):
        client.get_token()
    assert store.record is not None

