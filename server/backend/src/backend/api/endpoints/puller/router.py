from fastapi import APIRouter, status

from backend.security.access import Access

from backend.api.models.puller import FrontendPullAPIRead
from backend.api.models.toasts import ToastsSeen
from backend.db.core import run_write_transaction
from backend.services.toasts import mark_toasts_seen
from .service import get_frontend_pull
from backend.security.deps import signed_in


router = APIRouter(prefix="/pull", tags=["Frontend Puller"])


@router.get("", response_model=FrontendPullAPIRead)
def frontend_pull(access: Access = signed_in()):
    """Return VODLoft's generic changing-execution snapshot, as far as this user may see it."""
    return get_frontend_pull(access)


@router.post("/toasts/seen", status_code=status.HTTP_204_NO_CONTENT)
def toasts_seen(body: ToastsSeen, access: Access = signed_in()):
    """Mark toasts the signed-in person has seen, so no other page of theirs shows them again."""
    run_write_transaction(lambda session: mark_toasts_seen(session, access, body.ids), concurrent=True)
