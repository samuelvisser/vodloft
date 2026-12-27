"""Signing in through the OpenID Connect provider, and linking a user to it.

The browser goes to ``/start``, which sends it on to the provider's sign-in page; the provider sends it back to
``/callback``. Both are full page loads, not API calls, so they answer with redirects: back to the UI, with
``ssoError=<code>`` when something went wrong (the UI says what each code means).
"""
from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from backend.app import db_session
from backend.db.core import run_write_transaction
from backend.db.models import User
from backend.security.auth import request_access, resolve_access, set_session_cookie
from backend.security.deps import signed_in
from backend.security.origins import allowed_origins
from backend.services import single_sign_on, users
from backend.services.single_sign_on import Flow, SignInRefused

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/oidc")

FLOW_COOKIE_NAME = "vodloft_sso"
FLOW_COOKIE_PATH = "/api/"


def _own_origin(request: Request) -> str:
    return f"{request.url.scheme}://{request.url.netloc}"


def _return_origin(request: Request, wanted: Optional[str]) -> str:
    """Where the browser goes afterwards: VODLoft's own address, or a page allowed to use the API (the dev server)."""
    own = _own_origin(request)
    if not wanted:
        return own
    parsed = urlparse(wanted)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    return origin if origin == own or origin in allowed_origins() else own


def _back(return_to: str, path: str, **query: str) -> RedirectResponse:
    target = f"{return_to}{path}" + (f"?{urlencode(query)}" if query else "")
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)


def _forget_flow(response: Response) -> None:
    response.delete_cookie(FLOW_COOKIE_NAME, path=FLOW_COOKIE_PATH)


def _refused(return_to: str, link: bool, refused: SignInRefused) -> RedirectResponse:
    # The detail can name the provider's own answer, never anything secret; the UI only gets the code.
    logger.warning("Single sign-on did not work (%s): %s", refused.code, refused)
    response = _back(return_to, "/account" if link else "/", ssoError=refused.code)
    _forget_flow(response)
    return response


def _start(request: Request, link: bool, return_to: str) -> RedirectResponse:
    link_user_id: Optional[int] = None
    if link:
        access = resolve_access(request)
        if access is None or access.user_id is None:
            raise SignInRefused(single_sign_on.EXPIRED, "Only a signed-in user can link their account.")
        link_user_id = access.user_id
    with db_session() as s:
        provider = single_sign_on.active_provider(s)
    if provider is None:
        raise SignInRefused(single_sign_on.OFF)
    redirect_uri = str(request.url_for("oidc_callback"))
    target, flow = single_sign_on.start(
        provider, redirect_uri=redirect_uri, return_to=return_to, link_user_id=link_user_id,
    )
    response = RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        FLOW_COOKIE_NAME, flow.to_cookie(), max_age=single_sign_on.FLOW_SECONDS, path=FLOW_COOKIE_PATH,
        secure=request.url.scheme == "https", httponly=True,
        # Lax: the provider sends the browser back with a top-level GET, which carries it.
        samesite="lax",
    )
    return response


@router.get("/start", response_class=RedirectResponse)
async def oidc_start(
    request: Request,
    link: bool = Query(default=False, description="Link the signed-in user instead of signing in"),
    return_to: Optional[str] = Query(default=None, alias="returnTo", description="The UI's address, in development"),
):
    """Go to the provider's sign-in page."""
    back = _return_origin(request, return_to)
    try:
        return await run_in_threadpool(_start, request, link, back)
    except SignInRefused as refused:
        return _refused(back, link, refused)


def _callback(request: Request, flow: Flow, code: str) -> RedirectResponse:
    with db_session() as s:
        provider = single_sign_on.active_provider(s)
    if provider is None:
        raise SignInRefused(single_sign_on.OFF)
    # Talking to the provider happens before the write transaction.
    identity = single_sign_on.finish(provider, code=code, flow=flow)

    def work(s):
        user = single_sign_on.resolve_user(s, provider, identity, link_user_id=flow.link_user_id)
        if flow.link_user_id is None:
            users.record_sign_in(user)
        return user.id, user.session_version

    user_id, session_version = run_write_transaction(work)
    if flow.link_user_id is not None:
        response = _back(flow.return_to, "/account", sso="linked")
    else:
        response = _back(flow.return_to, "/")
        set_session_cookie(response, request, user_id=user_id, session_version=session_version)
    _forget_flow(response)
    return response


@router.get("/callback", name="oidc_callback", response_class=RedirectResponse)
async def oidc_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    """Where the provider sends the browser back to."""
    flow = Flow.from_cookie(request.cookies.get(FLOW_COOKIE_NAME))
    if flow is None or not state or state != flow.state:
        return _refused(_return_origin(request, None), False, SignInRefused(
            single_sign_on.EXPIRED, "The sign-in took too long, or did not start here.",
        ))
    link = flow.link_user_id is not None
    if error or not code:
        code_name = single_sign_on.CANCELLED if error in (None, "access_denied", "login_required") else single_sign_on.PROVIDER_UNREACHABLE
        return _refused(flow.return_to, link, SignInRefused(code_name, f"The provider answered {error or 'without a code'}"))
    try:
        return await run_in_threadpool(_callback, request, flow, code)
    except SignInRefused as refused:
        return _refused(flow.return_to, link, refused)


@router.delete("/link", dependencies=[signed_in()], status_code=status.HTTP_204_NO_CONTENT)
def oidc_unlink(request: Request) -> Response:
    """Stop signing in to the signed-in user's account through the provider."""
    access = request_access(request)
    if access.user_id is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    run_write_transaction(lambda s: single_sign_on.unlink(s, s.get(User, access.user_id)))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
