from __future__ import annotations

from fastapi import APIRouter, HTTPException

from backend.api.datetime import api_timezone_payload
from sources.dailywire.api.records import DwUserInfo
from .service import get_user_info
from backend.security.access import Area, Level
from backend.security.deps import requires


router = APIRouter(prefix="/user-info", tags=["DailyWire User"])


@router.get("", dependencies=[requires(Area.SOURCES, Level.MANAGE)], response_model=DwUserInfo)
def user_info():
    """
    Return the details of The Daily Wire account VODLoft is signed in with: its email address, name and plan. Only
    for whoever may manage Sources, like the sign-in itself.

    Proxies the DailyWire middleware API, returning 502 if upstream is unavailable.
    """
    try:
        return api_timezone_payload(get_user_info())
    except Exception as e:
        if str(e).lower().__contains__("no valid access token"):
            raise HTTPException(status_code=401, detail=str(e))

        # Map any unhandled error to a 502 Bad Gateway since we're proxying upstream
        raise HTTPException(status_code=502, detail=str(e))
