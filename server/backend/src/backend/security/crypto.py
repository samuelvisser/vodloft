from __future__ import annotations

import os
import logging
from pathlib import Path
from functools import lru_cache
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from config import get_settings
from config.settings.submodels import is_generated_key


class SecretKeyFileError(RuntimeError):
    """The secret key file holds something other than a generated key, or cannot be read."""


def _read_key_file(path: Path) -> Optional[bytes]:
    """The key in ``path``, or None when there is no key there yet.

    A file that cannot be read, or holds anything but a generated key, stops VODLoft: a new key in its place would
    sign everyone out and leave what VODLoft encrypted unreadable.
    """
    try:
        if not path.exists():
            return None
        content = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as e:
        raise SecretKeyFileError(f"Could not read the secret key file at {path}: {e}") from e
    if not content:
        return None
    if not is_generated_key(content):
        raise SecretKeyFileError(
            f"The secret key file at {path} does not hold a generated key. Put a key generated as the settings guide "
            "describes in it, or remove the file to let VODLoft generate one, which signs everyone out and makes "
            "what VODLoft encrypted with the old key unreadable."
        )
    return content.encode("ascii")


def _write_key_file(path: Path, key: bytes) -> None:
    """Save the key. Raises OSError when it cannot."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(key.decode("utf-8"), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except (OSError, NotImplementedError):
        # Not fatal, especially on Windows or restricted FS
        pass


def _derive_key_from_env() -> bytes:
    """
    Resolve the application secret key used for encrypting session tokens from central settings.

    Precedence:
    1. settings.crypto.secret_key: a generated key, which the settings check
    2. settings.crypto.secret_key_file: path to a file containing the key
    3. settings.crypto.default_secret_file

    If neither 1 nor 2 is provided and writing the default key file fails, an
    ephemeral key is generated and a warning is logged that tokens won't persist
    across restarts.
    """
    s = get_settings().crypto

    # 1) Literal from settings
    if getattr(s, "secret_key", None):
        return s.secret_key.encode("ascii")

    # 2/3) File path from settings
    path = Path(s.secret_key_file) if getattr(s, "secret_key_file", None) else Path(s.default_secret_file)

    # Try reading the existing file
    key_from_file = _read_key_file(path)
    if key_from_file:
        return key_from_file

    # Not present: generate and persist a new key
    key = Fernet.generate_key()
    try:
        _write_key_file(path, key)
        logging.getLogger(__name__).info(
            "No crypto.secret_key provided; generated persistent secret key at %s. Tokens will persist across restarts.",
            path,
        )
        return key
    except (OSError, UnicodeError) as e:
        # Fall back to a key that lasts until VODLoft stops.
        logging.getLogger(__name__).error(
            "Could not save a new secret key to %s (%s). VODLoft uses a key that is lost when it stops: everyone is "
            "signed out on every restart, and what VODLoft keeps encrypted, such as the keys of notification "
            "destinations, can no longer be read after one. Make that folder writable, or set crypto.secret_key.",
            path, e,
        )
        return key


@lru_cache(maxsize=1)
def get_fernet() -> Fernet:
    return Fernet(_derive_key_from_env())


def encrypt_text(plaintext: str | bytes | None) -> Optional[bytes]:
    if plaintext is None:
        return None
    if isinstance(plaintext, str):
        plaintext = plaintext.encode("utf-8")
    return get_fernet().encrypt(plaintext)


def decrypt_text(token: bytes | str | None) -> Optional[str]:
    if token is None:
        return None
    if isinstance(token, str):
        token_bytes = token.encode("utf-8")
    else:
        token_bytes = token
    try:
        return get_fernet().decrypt(token_bytes).decode("utf-8")
    except InvalidToken:
        return None
