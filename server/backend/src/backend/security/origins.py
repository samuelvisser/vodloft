"""The pages besides VODLoft's own address that may use the API with the user's sign-in."""
from __future__ import annotations

import os


def allowed_origins() -> list[str]:
    """The origins from VL_CORS_ORIGINS (comma-separated).

    Unset, that is the Vite dev server, which calls the backend on its own port during development. The Docker
    image and the Debian package set it empty: their UI is served from the API's address.
    """
    configured = os.environ.get("VL_CORS_ORIGINS")
    if configured is None:
        return ["http://localhost:5173", "http://127.0.0.1:5173"]
    return [origin.strip().rstrip("/") for origin in configured.split(",") if origin.strip()]
