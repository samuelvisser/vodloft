"""A read-only WebDAV share of a WebDAV stream profile's show, or of all of a user's shows.

A media player signs in at /webdav/ with a user name and password (HTTP Basic): a profile's own, or a user's name with
their stream token (the install's, as "vodloft", without user accounts). A profile that does not require signing in,
and a user's or the install's share, also open without signing in at /webdav/<token>/, as an RSS feed does. It
answers OPTIONS, PROPFIND (depth 0 and 1), GET and HEAD, the last two with byte ranges, and refuses every change.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

from backend.api.basic_auth import basic_credentials, sign_in_needed
from backend.app import db_session
from backend.services.errors import NotFoundError
from backend.services.webdav import ShareFile, ShareFolder, artwork_file, find, shows_for_sign_in, shows_for_token
from .service import render_propfind

router = APIRouter(prefix="/webdav", tags=["WebDAV"])

_READ_METHODS = "OPTIONS, PROPFIND, GET, HEAD"
_WRITE_METHODS = ["PUT", "DELETE", "MKCOL", "COPY", "MOVE", "PROPPATCH", "LOCK", "UNLOCK", "POST", "PATCH"]
_DAV_HEADERS = {"DAV": "1", "Allow": _READ_METHODS, "MS-Author-Via": "DAV"}


def _parts(path: str) -> list[str]:
    return [part for part in path.split("/") if part]


def _node(request: Request, path: str) -> tuple[str, list[str], ShareFolder | ShareFile]:
    """Where the share starts, the path within it and what is there; a 401 asks the player to sign in."""
    parts = _parts(path)
    credentials = basic_credentials(request)
    with db_session() as s:
        # A secret address opens its share whatever the player signs in with, as older players were told to
        # leave the user name and password empty and some fill them in anyway.
        try:
            base, shows, parts = f"/webdav/{parts[0]}", shows_for_token(s, parts[0]), parts[1:]
        except (IndexError, NotFoundError):
            if credentials is None:
                raise sign_in_needed("share") from None
            try:
                base, shows = "/webdav", shows_for_sign_in(s, *credentials)
            except NotFoundError:
                raise sign_in_needed("share") from None
        node = find(s, shows, parts)
    if node is None:
        raise HTTPException(status_code=404, detail="Not in this share")
    return base, parts, node


def _options() -> Response:
    return Response(status_code=200, headers=_DAV_HEADERS)


def _propfind(request: Request, base: str, parts: list[str], node: ShareFolder | ShareFile) -> Response:
    # A client that asks for the whole tree gets one level at a time, as most servers answer.
    depth = 0 if request.headers.get("depth", "1").strip() == "0" else 1
    body = render_propfind(base, parts, node, depth=depth)
    return Response(content=body, status_code=207, media_type="application/xml; charset=utf-8", headers={"DAV": "1"})


def _get(request: Request, node: ShareFolder | ShareFile) -> Response:
    if isinstance(node, ShareFolder):
        # A browser that opens the share sees what WebDAV apps are for, instead of an empty page.
        names = "\n".join(f"{name}/" if isinstance(child, ShareFolder) else name for name, child in node.children.items())
        return Response(content=names + "\n", media_type="text/plain; charset=utf-8")
    if node.content is not None:
        content = b"" if request.method == "HEAD" else node.content
        return Response(content=content, media_type=node.content_type, headers={"Content-Length": str(len(node.content))})
    try:
        file_path = node.path if node.artwork is None else artwork_file(node.artwork, fetch=True)
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=502, detail="Could not fetch this picture") from error
    if file_path is None or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Not in this share")
    return FileResponse(file_path, media_type=node.content_type, filename=node.name, content_disposition_type="inline")


@router.api_route("", methods=["OPTIONS", "PROPFIND", "GET", "HEAD"], include_in_schema=False)
@router.api_route("/{path:path}", methods=["OPTIONS", "PROPFIND", "GET", "HEAD"])
def webdav_read(request: Request, path: str = ""):
    if request.method == "OPTIONS":
        # Players ask what the server can do before they sign in.
        return _options()
    base, parts, node = _node(request, path)
    if request.method == "PROPFIND":
        return _propfind(request, base, parts, node)
    return _get(request, node)


@router.api_route("/{path:path}", methods=_WRITE_METHODS, include_in_schema=False)
def webdav_refuse_changes(path: str = ""):
    return Response(status_code=405, headers={"Allow": _READ_METHODS})
