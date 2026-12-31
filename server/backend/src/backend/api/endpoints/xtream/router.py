"""An Xtream Codes server for IPTV apps: they sign in with the server's address, a user name and a password.

The user name and password are an IPTV stream profile's own, or a user's name with their stream token (as with a
WebDAV share). Apps send them in each address, as Xtream Codes has them do, so these answer at the root, the only
place apps look. A channel plays at the same address it has in the IPTV playlist: these redirect there.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import PurePosixPath
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from backend.app import db_session
from backend.services.errors import NotFoundError
from backend.services.iptv import Channel, channel_programmes, channels_for_sign_in, listed_channels
from backend.utils.feed_urls import request_base_url
from ..iptv.service import render_guide, render_playlist
from .service import (
    SHORT_GUIDE, account_info, catch_up_start, channel_with_stream_id, guide_listings, live_categories, live_streams,
)

router = APIRouter(tags=["Xtream Codes"], include_in_schema=False)

_NO_CACHE = {"Cache-Control": "no-store"}
# What the API lists of films and series: VODLoft has none there.
_EMPTY_LISTS = {"get_vod_categories", "get_vod_streams", "get_series_categories", "get_series"}


def _signed_in(s, username: str | None, password: str | None) -> list[Channel]:
    try:
        return channels_for_sign_in(s, username or "", password or "")
    except NotFoundError:
        # As Xtream Codes servers refuse a wrong login; apps then ask for it again.
        raise HTTPException(status_code=401, detail="Wrong user name or password") from None


def _channel(s, username: str, password: str, stream: str) -> Channel:
    """The channel an app plays, by its stream id with or without the extension it asks for."""
    channels = _signed_in(s, username, password)
    number = PurePosixPath(stream).stem
    channel = channel_with_stream_id(channels, int(number)) if number.isdigit() else None
    if channel is None:
        raise HTTPException(status_code=404, detail="No such channel")
    return channel


def _redirect(target: str) -> Response:
    return Response(status_code=302, headers={"Location": target, **_NO_CACHE})


def _login(request: Request) -> tuple[str, str]:
    query = request.query_params
    return query.get("username", ""), query.get("password", "")


@router.api_route("/player_api.php", methods=["GET", "POST"])
def player_api(request: Request):
    """The account, and the channels, categories and guide the app lists, by the ``action`` it asks for."""
    username, password = _login(request)
    query = request.query_params
    action = query.get("action", "")
    base_url = request_base_url(request)
    now = datetime.now(timezone.utc)
    with db_session() as s:
        channels = listed_channels(s, _signed_in(s, username, password), now)
        if action == "get_live_categories":
            answer = live_categories(channels)
        elif action == "get_live_streams":
            answer = live_streams(channels, base_url=base_url, category=query.get("category_id"))
        elif action in ("get_short_epg", "get_simple_data_table"):
            stream = query.get("stream_id", "")
            channel = channel_with_stream_id(channels, int(stream)) if stream.isdigit() else None
            if channel is None:
                raise HTTPException(status_code=404, detail="No such channel")
            programmes = channel_programmes(s, channel, now)
            short = action == "get_short_epg"
            if short:
                limit = query.get("limit", "")
                programmes = [programme for programme in programmes if programme.stop > now]
                programmes = programmes[:int(limit) if limit.isdigit() else SHORT_GUIDE]
            answer = guide_listings(channel, programmes, now, short=short)
        elif action in _EMPTY_LISTS:
            answer = []
        else:
            # Signing in, and every action VODLoft does not know, answer with the account, as servers do.
            answer = account_info(username, password, base_url=base_url, now=now)
    return JSONResponse(answer, headers=_NO_CACHE)


@router.api_route("/get.php", methods=["GET", "POST"])
def playlist(request: Request):
    """The channels as an M3U playlist, as the IPTV playlist address gives them, with this login's guide."""
    username, password = _login(request)
    base_url = request_base_url(request)
    with db_session() as s:
        channels = listed_channels(s, _signed_in(s, username, password), datetime.now(timezone.utc))
        guide_url = f"{base_url}/xmltv.php?{urlencode({'username': username, 'password': password})}"
        content = render_playlist(channels, base_url=base_url, guide_url=guide_url)
    return Response(content=content, media_type="audio/x-mpegurl; charset=utf-8", headers=_NO_CACHE)


@router.get("/xmltv.php")
def guide(request: Request):
    """The channels' guide in XMLTV, as the IPTV guide address gives it."""
    username, password = _login(request)
    now = datetime.now(timezone.utc)
    with db_session() as s:
        channels = listed_channels(s, _signed_in(s, username, password), now)
        content = render_guide(s, channels, now, base_url=request_base_url(request))
    return Response(content=content, media_type="application/xml; charset=utf-8", headers=_NO_CACHE)


@router.api_route("/live/{username}/{password}/{stream}", methods=["GET", "HEAD"])
def live(username: str, password: str, stream: str, request: Request):
    """What a channel plays now, at its address in the IPTV playlist."""
    with db_session() as s:
        channel = _channel(s, username, password, stream)
        return _redirect(f"{request_base_url(request)}{channel.path}/channel.m3u8")


def _catch_up(request: Request, username: str, password: str, stream: str, start: str) -> Response:
    moment = catch_up_start(start)
    if moment is None:
        raise HTTPException(status_code=400, detail="Not a time VODLoft knows")
    with db_session() as s:
        channel = _channel(s, username, password, stream)
        return _redirect(f"{request_base_url(request)}{channel.path}/catchup.m3u8?utc={int(moment.timestamp())}")


@router.api_route("/timeshift/{username}/{password}/{duration}/{start}/{stream}", methods=["GET", "HEAD"])
def timeshift(username: str, password: str, duration: str, start: str, stream: str, request: Request):
    """An episode the channel had on before (catch-up), by the start of its guide entry."""
    return _catch_up(request, username, password, stream, start)


@router.api_route("/streaming/timeshift.php", methods=["GET", "HEAD"])
def timeshift_query(request: Request):
    """Catch-up, as some apps ask for it: the login, channel and start in the query."""
    username, password = _login(request)
    query = request.query_params
    return _catch_up(request, username, password, query.get("stream", ""), query.get("start") or query.get("utc", ""))
