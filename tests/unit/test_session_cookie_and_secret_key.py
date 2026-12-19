"""The session cookie is Secure over HTTPS, and a secret key VODLoft cannot save is said so."""
from __future__ import annotations

import logging
from types import SimpleNamespace


def _cookie(scheme: str) -> str:
    from starlette.requests import Request
    from starlette.responses import Response
    from backend.security.auth import set_session_cookie

    request = Request({"type": "http", "scheme": scheme, "method": "POST", "path": "/", "headers": [(b"host", b"vodloft.example")]})
    response = Response()
    set_session_cookie(response, request, user_id=1, session_version=0)
    return response.headers["set-cookie"]


def test_the_session_cookie_is_secure_when_the_browser_came_over_https():
    # Behind a reverse proxy, uvicorn takes the scheme from VODLoft's nginx, which passes X-Forwarded-Proto on.
    assert "secure" in _cookie("https").lower()
    # On the local network over plain HTTP, a Secure cookie would never come back.
    assert "secure" not in _cookie("http").lower()


def test_a_secret_key_that_cannot_be_saved_is_said_so(tmp_path, monkeypatch, caplog):
    from backend.security import crypto

    blocked = tmp_path / "a file"
    blocked.write_text("")
    path = blocked / "vodloft_secret.key"
    monkeypatch.setattr(crypto, "get_settings", lambda: SimpleNamespace(crypto=SimpleNamespace(
        secret_key=None, secret_key_file=path, default_secret_file=path,
    )))

    with caplog.at_level(logging.INFO, logger=crypto.__name__):
        key = crypto._derive_key_from_env()

    assert key and not path.exists()
    (record,) = [record for record in caplog.records if record.name == crypto.__name__]
    assert record.levelno == logging.ERROR
    assert "Could not save a new secret key" in record.getMessage()
