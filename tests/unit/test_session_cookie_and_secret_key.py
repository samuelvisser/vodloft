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


def _crypto_settings(**values):
    from config.settings.submodels import CryptoSettings

    return CryptoSettings(default_secret_file="/config/vodloft_secret.key", **values)


def test_only_a_generated_secret_key_is_accepted():
    import pytest
    from cryptography.fernet import Fernet
    from pydantic import ValidationError

    key = Fernet.generate_key().decode()
    assert _crypto_settings(secret_key=f"{key}\n").secret_key == key
    for text in ("my own secret", "a" * 44, key[:-4]):
        with pytest.raises(ValidationError, match="must be a generated key"):
            _crypto_settings(secret_key=text)


def _key_from(monkeypatch, path):
    from backend.security import crypto

    monkeypatch.setattr(crypto, "get_settings", lambda: SimpleNamespace(crypto=SimpleNamespace(
        secret_key=None, secret_key_file=path, default_secret_file=path,
    )))
    return crypto._derive_key_from_env()


def test_a_secret_key_file_without_a_generated_key_stops_vodloft_and_is_kept(tmp_path, monkeypatch):
    import pytest
    from backend.security.crypto import SecretKeyFileError

    path = tmp_path / "vodloft_secret.key"
    path.write_text("my own secret\n", encoding="utf-8")
    with pytest.raises(SecretKeyFileError, match="does not hold a generated key"):
        _key_from(monkeypatch, path)
    assert path.read_text(encoding="utf-8") == "my own secret\n"


def test_a_generated_secret_key_file_is_used_as_it_is(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    key = Fernet.generate_key()
    path = tmp_path / "vodloft_secret.key"
    path.write_bytes(key + b"\n")
    assert _key_from(monkeypatch, path) == key

    path.unlink()
    generated = _key_from(monkeypatch, path)
    assert path.read_bytes() == generated and Fernet(generated)
