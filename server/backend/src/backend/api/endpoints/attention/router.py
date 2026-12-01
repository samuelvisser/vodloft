"""Needs attention: the open states the signed-in person may see, for Home."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.models.attention import AttentionPutOff, AttentionRead
from backend.app import db_session
from backend.db.core import run_write_transaction
from backend.security.access import Access
from backend.security.deps import SignedIn
from backend.services.attention import FOREVER, LATER, open_states, put_off

router = APIRouter(prefix="/attention", tags=["Needs attention"])


@router.get("", response_model=list[AttentionRead])
def attention(access: Access = Depends(SignedIn())):
    with db_session() as s:
        return [AttentionRead.model_validate(row) for row in open_states(s, access)]


@router.post("/{state_id}/put-off", status_code=status.HTTP_204_NO_CONTENT)
def attention_put_off(state_id: int, body: AttentionPutOff, access: Access = Depends(SignedIn())):
    """Hide a tip from Home for a week, or for as long as it is open. Only kinds that may be put off."""
    with db_session() as s:
        try:
            visible = any(row.id == state_id for row in open_states(s, access))
        finally:
            s.rollback()
    if not visible:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is nothing to put off")
    until = FOREVER if body.until == "dismiss" else datetime.now(timezone.utc) + LATER
    if run_write_transaction(lambda w: put_off(w, state_id, until), concurrent=True) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This can't be put off")
