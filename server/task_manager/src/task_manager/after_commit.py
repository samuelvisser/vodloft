"""Work kept in ``session.info`` until the transaction commits, through SAVEPOINTs.

Events, task dispatches, job cancellations and file removals wait in ``session.info``
until the outer transaction commits. A SAVEPOINT that rolls back only undoes what was
queued inside it: what the outer transaction queued before it still happens.
"""
from __future__ import annotations

import copy
import logging
from typing import Callable

from sqlalchemy import event
from sqlalchemy.orm import Session, SessionTransaction

logger = logging.getLogger(__name__)

_SAVEPOINTS_KEY = "vodloft.savepoint_queues"
_CALLBACKS_KEY = "vodloft.after_commit_callbacks"
_KEYS: set[str] = {_CALLBACKS_KEY}


def keep_until_commit(*keys: str) -> None:
    """Have a rolled-back SAVEPOINT restore these ``session.info`` queues to what they held before it."""
    _KEYS.update(keys)


@event.listens_for(Session, "after_transaction_create")
def _remember_queues(session: Session, transaction: SessionTransaction) -> None:
    if not transaction.nested:
        return
    snapshot = {key: copy.copy(session.info[key]) for key in _KEYS if key in session.info}
    session.info.setdefault(_SAVEPOINTS_KEY, {})[transaction] = snapshot


@event.listens_for(Session, "after_soft_rollback")
def _restore_queues(session: Session, previous_transaction: SessionTransaction) -> None:
    savepoints = session.info.get(_SAVEPOINTS_KEY, {})
    if not previous_transaction.nested or previous_transaction not in savepoints:
        for key in _KEYS:
            session.info.pop(key, None)
        session.info.pop(_SAVEPOINTS_KEY, None)
        return
    snapshot = savepoints.pop(previous_transaction)
    for key in _KEYS:
        if key in snapshot:
            session.info[key] = snapshot[key]
        else:
            session.info.pop(key, None)


@event.listens_for(Session, "after_transaction_end")
def _forget_savepoints(session: Session, transaction: SessionTransaction) -> None:
    # The snapshots are read after a SAVEPOINT ends, so they are only dropped with the outer transaction.
    if transaction.parent is None:
        session.info.pop(_SAVEPOINTS_KEY, None)


def call_after_commit(session: Session, callback: Callable[[], None]) -> None:
    """Call ``callback`` once the transaction commits, and never when it rolls back.

    For file work a transaction decides on, such as removing a download's files: done
    inside the transaction it would hold every other writer up, and could not be undone
    when the commit fails. The callbacks run once the next writer may go, but before the
    tasks the transaction queued are dispatched (their module registers its listener
    after this one), so a new download attempt never starts beside an old file's removal.
    """
    session.info.setdefault(_CALLBACKS_KEY, []).append(callback)


@event.listens_for(Session, "after_commit")
def _call_committed_callbacks(session: Session) -> None:
    if session.in_nested_transaction():
        return
    for callback in session.info.pop(_CALLBACKS_KEY, []):
        try:
            callback()
        except Exception:
            # The commit already happened; what could not be done afterwards is only logged.
            logger.exception("Work after a commit failed")
