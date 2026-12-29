from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from config.network import is_no_internet_error
from sources import Source


logger = logging.getLogger(__name__)


class SourceRequestError(RuntimeError):
    """A Source could not answer a request. The API reports it as a bad gateway."""


@contextmanager
def asking_source(failure: str, *, link: tuple[Source, str] | None = None) -> Iterator[None]:
    """Report a failed request to a Source as a ``SourceRequestError`` that starts with ``failure``. A request about
    a ``link`` (its Source and the link) that failed because the link's Site wants someone signed in says so instead,
    with the Site to sign in on (``SignInNeededError``).

    Losing the internet connection is left as it is, so the app reports it the same way everywhere.
    """
    try:
        yield
    except Exception as exc:
        if is_no_internet_error(exc):
            raise
        logger.warning("%s: %s", failure, exc)
        if link is not None:
            from backend.services.sign_in_needed import sign_in_needed

            needed = sign_in_needed(*link, exc)
            if needed is not None:
                raise needed from exc
        raise SourceRequestError(f"{failure}: {exc}") from exc
