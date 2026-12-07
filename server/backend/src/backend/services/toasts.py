"""Toasts: events of a toast kind for one person, shown once wherever they have VODLoft open.

An event of a kind with ``toast`` set is for its ``user_id`` (none without user accounts, where everyone is the same
person). The frontend's pull carries the ones its person has not seen yet; the first page that shows one marks it
seen, so another tab or device does not show it again.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.db.models import NotificationEvent
from backend.security.access import Access
from backend.types.happenings import HAPPENINGS

TOAST_KINDS = tuple(definition.happening.value for definition in HAPPENINGS if definition.toast)

TOASTS_RELEVANT_FOR = timedelta(days=7)
"""A toast nobody saw within a week is old news: it stays a message, but no longer pops up."""

TOAST_LIMIT = 20
"""The most toasts one pull carries, oldest first, so a page opened after a busy night is not buried."""


def _for(access: Access):
    return (
        NotificationEvent.event.in_(TOAST_KINDS),
        NotificationEvent.toast_seen_at.is_(None),
        NotificationEvent.user_id.is_(None) if access.user_id is None else NotificationEvent.user_id == access.user_id,
        NotificationEvent.occurred_at >= datetime.now(timezone.utc) - TOASTS_RELEVANT_FOR,
    )


def unseen_toasts(session: Session, access: Access) -> list[NotificationEvent]:
    """The toasts the signed-in person has not seen yet, oldest first."""
    return list(session.scalars(
        select(NotificationEvent).where(*_for(access)).order_by(NotificationEvent.id).limit(TOAST_LIMIT)
    ))


def mark_toasts_seen(session: Session, access: Access, ids: Iterable[int]) -> None:
    """Mark these toasts of the signed-in person seen. Another person's toasts stay as they are."""
    ids = list(ids)
    if not ids:
        return
    session.execute(
        update(NotificationEvent)
        .where(NotificationEvent.id.in_(ids), *_for(access))
        .values(toast_seen_at=datetime.now(timezone.utc))
        .execution_options(synchronize_session=False)
    )
