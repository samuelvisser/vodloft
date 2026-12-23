"""What needs attention: states that stay open until whatever found them no longer does.

A check calls ``open_state`` when it finds something and ``resolve_state`` when it no longer does, inside its write
transaction. While a state stays open, finding it again only refreshes its text, so a broken Plex is one item on
Home and one message, not one per download. A state that really opens also sends an event of its kind: that is the
one place Home and messages meet. A resolved state simply disappears from Home.

Every function only writes what changed, so a check that finds the same as last time stays a read for
``write_when_changed``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.db.models import AttentionState, Collection
from backend.security.access import Access
from backend.types.happenings import DEFINITIONS, Happening, Severity, Shape

SEVERITY_ORDER = (Severity.PROBLEM, Severity.NEEDS_YOU, Severity.TIP)
"""How Home lists open states: problems first. News never opens a state."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _open(session: Session, kind: Happening, subject_key: str) -> AttentionState | None:
    return session.scalar(select(AttentionState).where(
        AttentionState.kind == kind.value, AttentionState.subject_key == subject_key,
        AttentionState.resolved_at.is_(None),
    ))


def is_open(session: Session, kind: Happening, subject_key: str) -> bool:
    return _open(session, kind, subject_key) is not None


def open_data(session: Session, kind: Happening, subject_key: str) -> dict[str, Any] | None:
    """What the open state of ``kind`` about ``subject_key`` keeps, or None when none is open."""
    row = _open(session, kind, subject_key)
    return row.data if row is not None else None


def _set(row: AttentionState, **values: Any) -> None:
    for name, value in values.items():
        if getattr(row, name) != value:
            setattr(row, name, value)


def open_state(
    session: Session,
    kind: Happening,
    subject_key: str,
    *,
    title: str,
    body: str = "",
    url: str | None = None,
    collection_id: int | None = None,
    data: dict[str, Any] | None = None,
    dedupe_key: str | None = None,
    tell: bool = True,
    now: datetime | None = None,
) -> AttentionState:
    """Open a state of ``kind`` about ``subject_key``, or refresh the one that is open.

    Only a state that really opens sends its event; a refresh sends nothing. ``dedupe_key`` lets rules send many
    states that open together, such as downloads that failed for one reason, as one message a day. ``tell=False``
    opens it without an event, for a migration that brings over what was already there.
    """
    definition = DEFINITIONS[kind]
    if definition.shape != Shape.STATE:
        raise ValueError(f"{kind} is an event, not a state")
    title = title[:255]
    row = _open(session, kind, subject_key)
    if row is not None:
        _set(row, title=title, body=body, url=url, collection_id=collection_id, data=data or {})
        return row
    from backend.services.notifications.events import emit

    now = now or _now()
    row = AttentionState(
        kind=kind.value, subject_key=subject_key, collection_id=collection_id, title=title, body=body, url=url,
        data=data or {}, opened_at=now,
    )
    session.add(row)
    session.flush()
    if tell:
        emit(
            session, kind, title=title, body=body, url=url, collection_id=collection_id, data=data,
            dedupe_key=dedupe_key, occurred_at=now,
        )
    return row


def resolve_state(session: Session, kind: Happening, subject_key: str, *, now: datetime | None = None) -> bool:
    """Close the open state of ``kind`` about ``subject_key``. Returns whether one was open."""
    row = _open(session, kind, subject_key)
    if row is None:
        return False
    row.resolved_at = now or _now()
    return True


def resolve_others(
    session: Session, kind: Happening, still_open: set[str], *, now: datetime | None = None,
    unknown: Callable[[str], bool] | None = None,
) -> int:
    """Close every open state of ``kind`` whose subject a check no longer found. A subject for which ``unknown`` is
    true is one the check could not look at this time, and its state stays as it is."""
    resolved = 0
    for row in session.scalars(select(AttentionState).where(
        AttentionState.kind == kind.value, AttentionState.resolved_at.is_(None),
    )):
        if row.subject_key not in still_open and not (unknown and unknown(row.subject_key)):
            row.resolved_at = now or _now()
            resolved += 1
    return resolved


@dataclass(frozen=True)
class Found:
    """What a check found about one subject: what its state says."""

    title: str
    body: str = ""
    url: str | None = None
    collection_id: int | None = None
    data: dict[str, Any] = field(default_factory=dict)
    dedupe_key: str | None = None


def sync_states(
    session: Session, kind: Happening, found: dict[str, Found], *, tell: bool = True, now: datetime | None = None,
    unknown: Callable[[str], bool] | None = None,
) -> None:
    """Make the open states of ``kind`` what a check found, by subject: open or refresh each, resolve the rest, apart
    from the subjects the check could not look at (``unknown``, as in ``resolve_others``).
    ``tell=False`` opens them without events, as ``open_state`` does."""
    for subject_key, facts in found.items():
        open_state(
            session, kind, subject_key, title=facts.title, body=facts.body, url=facts.url,
            collection_id=facts.collection_id, data=facts.data, dedupe_key=facts.dedupe_key, tell=tell, now=now,
        )
    resolve_others(session, kind, set(found), now=now, unknown=unknown)


FOREVER = datetime(9999, 1, 1, tzinfo=timezone.utc)
"""Put off for good: the state stays out of sight for as long as it is open."""
LATER = timedelta(days=7)
"""How long Later puts a state off."""


def put_off(session: Session, state_id: int, until: datetime) -> AttentionState | None:
    """Keep an open state out of sight until ``until``, or for good with ``FOREVER``. None when it is closed or its
    kind may not be put off."""
    row = session.get(AttentionState, state_id)
    if row is None or row.resolved_at is not None or not DEFINITIONS[Happening(row.kind)].may_put_off:
        return None
    _set(row, put_off_until=until)
    return row


def put_off_states(session: Session, *, now: datetime | None = None) -> list[AttentionState]:
    """The open states the user put off and that are still out of sight. Reading only."""
    return list(session.scalars(select(AttentionState).where(
        AttentionState.resolved_at.is_(None), AttentionState.put_off_until > (now or _now()),
    )))


def bring_back_put_off(session: Session, *, now: datetime | None = None) -> int:
    """Show every state the user put off again. Returns how many there were."""
    rows = put_off_states(session, now=now)
    for row in rows:
        row.put_off_until = None
    return len(rows)


def _may_see(session: Session, access: Access, row: AttentionState) -> bool:
    definition = DEFINITIONS[Happening(row.kind)]
    area, level = definition.audience
    if access.allows(area, level):
        return True
    # Anyone hears what needs them about the collections they added.
    if row.collection_id is None or access.user_id is None or definition.severity == Severity.PROBLEM:
        return False
    collection = session.get(Collection, row.collection_id)
    return collection is not None and collection.added_by_id == access.user_id and access.allows_site(collection.site_key)


def open_states(
    session: Session, access: Access, *, now: datetime | None = None,
) -> list[AttentionState]:
    """The open states this person may see and has not put off, problems first, the newest first within each."""
    now = now or _now()
    rows = session.scalars(select(AttentionState).where(
        AttentionState.resolved_at.is_(None),
        or_(AttentionState.put_off_until.is_(None), AttentionState.put_off_until <= now),
    ).order_by(AttentionState.opened_at.desc(), AttentionState.id.desc()))
    order = {severity: index for index, severity in enumerate(SEVERITY_ORDER)}
    visible = [row for row in rows if _may_see(session, access, row)]
    return sorted(visible, key=lambda row: order[DEFINITIONS[Happening(row.kind)].severity])


REMIND_EVERY = timedelta(days=1)
"""How often a rule that reminds sends an open state again."""


def remind_open_states(session: Session, now: datetime | None = None) -> int:
    """Send again every state that has been open a day since it opened or was last sent, for the rules that remind.

    Only kinds such a rule hears about are sent, so nothing is stored when no rule reminds. A state put off is not
    sent until it shows on Home again. Returns how many were sent.
    """
    from backend.db.models import NotificationRule
    from backend.services.notifications.delivery import rule_kinds_for
    from backend.services.notifications.events import emit

    now = now or _now()
    wanted = set(session.scalars(select(NotificationRule.event).where(
        NotificationRule.enabled.is_(True), NotificationRule.remind_daily.is_(True),
    )))
    if not wanted:
        return 0
    due = now - REMIND_EVERY
    sent = 0
    for row in session.scalars(select(AttentionState).where(
        AttentionState.resolved_at.is_(None),
        or_(AttentionState.put_off_until.is_(None), AttentionState.put_off_until <= now),
        func.coalesce(AttentionState.reminded_at, AttentionState.opened_at) <= due,
    ).order_by(AttentionState.id)):
        kind = Happening(row.kind)
        if wanted.isdisjoint(rule_kinds_for(DEFINITIONS[kind])):
            continue
        row.reminded_at = now
        opened = row.opened_at.astimezone()
        since = f"{opened.day} {opened:%B}"
        emit(
            session, kind, title=row.title, body=f"Still open since {since}." + (f"\n{row.body}" if row.body else ""),
            url=row.url, collection_id=row.collection_id, data=row.data, occurred_at=now, reminder=True,
        )
        sent += 1
    return sent
