"""HTTP Basic sign-in, as apps send it to the stream profiles that require a user name and password."""
from __future__ import annotations

import base64
import binascii
from typing import Optional

from fastapi import HTTPException, Request

# Asks an app for the user name and password; the charset lets it send names outside ASCII.
CHALLENGE = {"WWW-Authenticate": 'Basic realm="VODLoft", charset="UTF-8"'}


def basic_credentials(request: Request) -> Optional[tuple[str, str]]:
    """The user name and password the request signs in with, if it gives a password."""
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        username, _, password = base64.b64decode(value.strip(), validate=True).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError):
        return None
    return (username, password) if password else None


def sign_in_needed(what: str) -> HTTPException:
    """The answer that makes an app ask for the user name and password."""
    return HTTPException(status_code=401, detail=f"Sign in to this {what}", headers=CHALLENGE)
