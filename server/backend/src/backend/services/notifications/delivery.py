"""Which rules want an event, and sending what is due in the background.

Nothing in an API request or a download waits for an outside service: ``emit`` only stores deliveries, and a
background thread sends them a few seconds later. New downloads of one Collection that arrive close together
go out as one message, the same problem is sent again only after a day, and a daily summary waits for its time.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.core import run_write_transaction
from backend.db.models import (
    Collection, NotificationDelivery, NotificationDestination, NotificationRule, PushSubscription, PushVapidKey, User,
)
from backend.db.models import NotificationEvent as EventRow
from backend.services.attention import open_state, resolve_state
from backend.services.users import access_of, is_administrator
from backend.types.happenings import DEFINITIONS, HAPPENINGS, Happening, HappeningDefinition, Tone

from .destinations import ACTION_KINDS, MEDIA_SERVERS, Kind, config_of, record_attempt
from .push import send_push, vapid_key
from .senders import Outcome, call_webhook, refresh_media_server, run_script, send_message, tone_of, webhook_payload

logger = logging.getLogger(__name__)

REPEAT_AFTER = timedelta(days=1)
"""The same problem, for the same rule, is sent again only after this long."""
DOWNLOAD_GROUPING = timedelta(minutes=1)
"""New downloads of one Collection within this long of each other go out as one message."""
GROUPED_WINDOW = timedelta(hours=1)
"""A rule that groups per Collection collects this long before sending."""
REFRESH_GROUPING = timedelta(minutes=1)
"""Media server refreshes are batched over this long, so 40 downloads in a row are one refresh."""
MAX_ATTEMPTS = 5
WEBHOOK_RETRY_SECONDS = (30, 60, 120)
"""A webhook is tried again three times over a few minutes before it counts as failed."""
_DUE_PER_PASS = 200
_TITLES_IN_A_MESSAGE = 10
_BATCHED_EVENTS = frozenset({Happening.EPISODE_DOWNLOADED, Happening.EPISODE_REPLACED, Happening.NEW_EPISODES})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def next_summary_at(summary_time: str, now: datetime) -> datetime:
    """The next time a daily summary set to ``HH:MM`` (this machine's time zone) goes out."""
    hours, minutes = (int(part) for part in summary_time.split(":"))
    local = now.astimezone()
    at = datetime.combine(local.date(), time(hours, minutes), tzinfo=local.tzinfo)
    if at <= local:
        at += timedelta(days=1)
    return at.astimezone(timezone.utc)


def _rule_wants(session: Session, rule: NotificationRule, event: EventRow) -> bool:
    definition = DEFINITIONS.get(Happening(event.event))
    wanted = DEFINITIONS.get(Happening(rule.event))
    if definition is None or wanted is None:
        return False
    if wanted.happening == Happening.EVERYTHING:
        if rule.delivery != "daily":
            return False
    elif wanted.covers is not None:
        if definition.severity != wanted.covers:
            return False
    elif rule.event != event.event:
        return False
    if event.reminder and not rule.remind_daily:
        return False
    if definition.toast:
        # How something a person started ended is theirs alone.
        return rule.personal and event.user_id == rule.user_id
    user = session.get(User, rule.user_id) if rule.personal and rule.user_id is not None else None
    if rule.personal and not (definition.personal or user is None or definition.may_be_chosen_by(access_of(user))):
        return False
    if not definition.collections or event.collection_id is None:
        return True
    if rule.collection_scope == "chosen" and event.collection_id not in (rule.collection_ids or []):
        return False
    collection = session.get(Collection, event.collection_id)
    if collection is None:
        return False
    if rule.personal:
        if rule.collection_scope == "added" and collection.added_by_id != rule.user_id:
            return False
        # A person only hears about Collections they can see.
        if user is not None and not access_of(user).allows_source(collection.source_key):
            return False
    return True


def _repeated(session: Session, rule: NotificationRule, event: EventRow) -> bool:
    if not event.dedupe_key:
        return False
    return session.scalar(
        select(NotificationDelivery.id)
        .join(EventRow, EventRow.id == NotificationDelivery.event_id)
        .where(
            NotificationDelivery.rule_id == rule.id,
            NotificationDelivery.status != "CANCELED",
            EventRow.dedupe_key == event.dedupe_key,
            EventRow.id != event.id,
            EventRow.occurred_at > event.occurred_at - REPEAT_AFTER,
        )
        .limit(1)
    ) is not None


def _push_targets(session: Session, rule: NotificationRule) -> list[PushSubscription]:
    devices = list(session.scalars(select(PushSubscription)))
    if rule.personal:
        return [device for device in devices if device.user_id == rule.user_id]
    administrators = {
        user.id for user in session.scalars(select(User).where(User.is_enabled.is_(True))) if is_administrator(user)
    }
    # A device saved while VODLoft had no user accounts belongs to whoever ran it: an administrator.
    return [device for device in devices if device.user_id is None or device.user_id in administrators]


def rule_kinds_for(definition: HappeningDefinition) -> list[str]:
    """The kinds a rule can choose to hear about this kind: itself, its whole severity, and everything."""
    return [
        definition.happening.value, Happening.EVERYTHING.value,
        *(other.happening.value for other in HAPPENINGS if other.covers == definition.severity),
    ]


def enqueue(session: Session, event: EventRow) -> None:
    """Add a delivery for every destination and device each matching rule sends this event to."""
    now = event.occurred_at
    definition = DEFINITIONS[Happening(event.event)]
    rules = session.scalars(
        select(NotificationRule).where(
            NotificationRule.enabled.is_(True),
            NotificationRule.event.in_(rule_kinds_for(definition)),
        ).order_by(NotificationRule.position, NotificationRule.id)
    )
    for rule in rules:
        if not _rule_wants(session, rule, event) or _repeated(session, rule, event):
            continue
        if rule.delivery == "daily":
            at, group = next_summary_at(rule.summary_time, now), f"daily:{rule.id}"
        elif rule.delivery == "grouped" and event.collection_id is not None:
            at, group = now + GROUPED_WINDOW, f"collection:{rule.id}:{event.collection_id}:{event.event}"
        elif Happening(event.event) in _BATCHED_EVENTS and event.collection_id is not None:
            at, group = now + DOWNLOAD_GROUPING, f"collection:{rule.id}:{event.collection_id}:{event.event}"
        else:
            at, group = now, None
        if rule.push:
            for device in _push_targets(session, rule):
                session.add(NotificationDelivery(
                    event_id=event.id, rule_id=rule.id, subscription_id=device.id, user_id=device.user_id,
                    group_key=group, status="PENDING", attempts=0, next_attempt_at=at,
                ))
        if rule.personal:
            continue
        for destination_id in rule.destination_ids or []:
            destination = session.get(NotificationDestination, destination_id)
            if destination is None or not destination.enabled:
                continue
            kind = Kind(destination.kind)
            if kind in ACTION_KINDS:
                if not definition.actions or rule.delivery == "daily":
                    continue
                destination_at, destination_group = now, None
                if kind in MEDIA_SERVERS:
                    destination_at, destination_group = now + REFRESH_GROUPING, f"refresh:{destination.id}"
            else:
                destination_at, destination_group = at, group
            session.add(NotificationDelivery(
                event_id=event.id, rule_id=rule.id, destination_id=destination.id, group_key=destination_group,
                status="PENDING", attempts=0, next_attempt_at=destination_at,
            ))
    session.flush()


@dataclass(frozen=True)
class Message:
    title: str
    body: str
    url: str | None
    tone: str
    tag: str | None


def compose(events: list[EventRow], *, daily: bool) -> Message:
    """One message for one event, several new downloads of a Collection, or a day's summary."""
    events = sorted(events, key=lambda event: event.occurred_at)
    first = events[0]
    tone = tone_of(first.event)
    if len(events) == 1 and not daily:
        return Message(first.title, first.body, first.url, tone, f"event-{first.id}")
    titles = [event.title for event in events[:_TITLES_IN_A_MESSAGE]]
    more = len(events) - len(titles)
    lines = [f"• {title}" for title in titles] + ([f"…and {more} more"] if more > 0 else [])
    if daily:
        counts: dict[str, int] = defaultdict(int)
        for event in events:
            counts[DEFINITIONS[Happening(event.event)].when] += 1
        summary = "; ".join(f"{count}× {when}" for when, count in counts.items())
        return Message("VODLoft daily summary", f"{summary}\n" + "\n".join(lines), "/", "info", None)
    collection = (first.data or {}).get("collection")
    noun = {
        Happening.EPISODE_DOWNLOADED: "new downloads", Happening.EPISODE_REPLACED: "downloads replaced by a better version",
        Happening.NEW_EPISODES: "new episodes found",
    }.get(Happening(first.event), "events")
    title = f"{len(events)} {noun}" + (f" in {collection}" if collection else "")
    return Message(title, "\n".join(lines), first.url, tone, f"group-{first.id}")


@dataclass
class _Batch:
    delivery_ids: list[int]
    events: list[EventRow]
    destination: NotificationDestination | None
    subscription: PushSubscription | None
    daily: bool
    webhook_attempts: int


def _batches(session: Session, now: datetime) -> list[_Batch]:
    due = list(session.scalars(
        select(NotificationDelivery)
        .where(NotificationDelivery.status == "PENDING", NotificationDelivery.next_attempt_at <= now)
        .order_by(NotificationDelivery.id)
        .limit(_DUE_PER_PASS)
    ))
    grouped: dict[tuple, list[NotificationDelivery]] = {}
    for delivery in due:
        key = (delivery.group_key or f"single:{delivery.id}", delivery.destination_id, delivery.subscription_id)
        grouped.setdefault(key, []).append(delivery)
    batches = []
    for (group, destination_id, subscription_id), deliveries in grouped.items():
        if not group.startswith("single:"):
            # Everything still waiting in the group goes along, so a group is sent once.
            seen = {delivery.id for delivery in deliveries}
            deliveries += [
                delivery for delivery in session.scalars(select(NotificationDelivery).where(
                    NotificationDelivery.status == "PENDING", NotificationDelivery.group_key == group,
                    NotificationDelivery.destination_id.is_(None) if destination_id is None
                    else NotificationDelivery.destination_id == destination_id,
                    NotificationDelivery.subscription_id.is_(None) if subscription_id is None
                    else NotificationDelivery.subscription_id == subscription_id,
                )) if delivery.id not in seen
            ]
        destination = session.get(NotificationDestination, destination_id) if destination_id else None
        subscription = session.get(PushSubscription, subscription_id) if subscription_id else None
        batches.append(_Batch(
            [delivery.id for delivery in deliveries], [delivery.event for delivery in deliveries], destination, subscription,
            group.startswith("daily:"), max(delivery.attempts for delivery in deliveries),
        ))
    return batches


def _send(session: Session, batch: _Batch) -> Outcome | str:
    """Send one batch. Push answers SENT, EXPIRED or an Outcome; everything else an Outcome."""
    message = compose(batch.events, daily=batch.daily)
    if batch.subscription is not None:
        key = vapid_key(session) if session.get(PushVapidKey, 1) is not None else run_write_transaction(vapid_key)
        return send_push(key, batch.subscription, {
            "title": message.title, "body": message.body, "url": message.url or "/", "tag": message.tag,
        })
    destination = batch.destination
    if destination is None:
        return Outcome(False, "The destination was deleted")
    config = config_of(destination)
    if config is None:
        return Outcome(False, "VODLoft cannot read this destination's settings. Enter them again")
    kind = Kind(destination.kind)
    if kind == Kind.APPRISE:
        return send_message(config, title=message.title, body=message.body, tone=Tone(message.tone))
    if kind in MEDIA_SERVERS:
        folders = sorted({str((event.data or {}).get("folder")) for event in batch.events if (event.data or {}).get("folder")})
        return refresh_media_server(kind, config, folders)
    if kind == Kind.WEBHOOK:
        return call_webhook(config, webhook_payload(batch.events[0]))
    return run_script(config, batch.events[0])


def _record(session: Session, batch: _Batch, outcome: Outcome | str, now: datetime) -> None:
    deliveries = [session.get(NotificationDelivery, delivery_id) for delivery_id in batch.delivery_ids]
    deliveries = [delivery for delivery in deliveries if delivery is not None and delivery.status == "PENDING"]
    if isinstance(outcome, str):
        if outcome == "EXPIRED" and batch.subscription is not None:
            device = session.get(PushSubscription, batch.subscription.id)
            if device is not None:
                session.delete(device)
            return
        outcome = Outcome(outcome == "SENT", None if outcome == "SENT" else "The device is no longer subscribed")
    destination = session.get(NotificationDestination, batch.destination.id) if batch.destination else None
    if destination is not None:
        record_attempt(destination, delivered=outcome.delivered, error=outcome.error)
    webhook = destination is not None and destination.kind == Kind.WEBHOOK
    for delivery in deliveries:
        delivery.attempts += 1
        if outcome.delivered:
            delivery.status, delivery.error, delivery.sent_at = "SENT", None, now
            continue
        delivery.error = outcome.error
        retries = WEBHOOK_RETRY_SECONDS if webhook else None
        if not outcome.retry:
            delivery.status = "FAILED"
        elif retries is not None and delivery.attempts <= len(retries):
            delivery.next_attempt_at = now + timedelta(seconds=retries[delivery.attempts - 1])
        elif retries is None and delivery.attempts < MAX_ATTEMPTS:
            delivery.next_attempt_at = now + timedelta(seconds=min(600, 15 * 2 ** (delivery.attempts - 1)))
        else:
            delivery.status = "FAILED"
    if destination is None:
        return
    subject = f"destination:{destination.id}"
    if outcome.delivered:
        resolve_state(session, Happening.DESTINATION_FAILING, subject, now=now)
    elif any(delivery.status == "FAILED" for delivery in deliveries):
        # A failing destination stays a problem until its next call succeeds. While it is open, failing again sends
        # nothing, so a broken Apprise service does not try to tell about itself through itself.
        open_state(
            session, Happening.DESTINATION_FAILING, subject, title=f"{destination.name} keeps failing",
            body=outcome.error or "The action failed", url="/settings?tab=notifications", now=now,
        )


def deliver_pending(session: Session, *, now: datetime | None = None) -> int:
    """Send everything that is due. Returns how many batches went out.

    ``now`` fixes the clock for the whole pass. Without it, each outcome is recorded at the moment its send
    finished, so a slow destination does not shorten the wait before the next try.

    ``session`` only reads: each send happens outside a write transaction, and its outcome is
    recorded in a short write of its own.
    """
    clock = _now if now is None else (lambda: now)
    batches = _batches(session, clock())
    sent = 0
    for batch in batches:
        if batch.destination is not None and not batch.destination.enabled:
            run_write_transaction(lambda w, batch=batch: _cancel(w, batch))
            continue
        try:
            outcome = _send(session, batch)
        except Exception as error:  # A destination must never stop the rest from being sent.
            logger.exception("Sending a notification failed")
            # An exception is a fault in VODLoft or a library, not a busy service: retrying gives the same result.
            outcome = Outcome(False, f"Sending failed ({type(error).__name__})", retry=False)
        finished = clock()
        run_write_transaction(lambda w, batch=batch, outcome=outcome: _record(w, batch, outcome, finished))
        sent += 1
    return sent


def _cancel(session: Session, batch: _Batch) -> None:
    for delivery_id in batch.delivery_ids:
        delivery = session.get(NotificationDelivery, delivery_id)
        if delivery is not None:
            delivery.status = "CANCELED"
