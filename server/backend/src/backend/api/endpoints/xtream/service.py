"""What the Xtream Codes API answers, made of an IPTV stream profile's channels and guide.

IPTV apps sign in to an Xtream Codes server with its address, a user name and a password, and read its channels,
their categories and their guide from player_api.php. VODLoft answers as such a server for the channels the login
opens; it has no films or series of its own there, so those lists are empty. Its own playlist and guide (get.php,
xmltv.php) are the ones the IPTV addresses give.

Apps keep a channel by its ``stream_id`` and a category by its ``category_id``, both numbers that must not change.
A channel's is made of its profile's and its collection's ids, and a category's of its name.
"""
from __future__ import annotations

import base64
import zlib
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit

from backend.services.iptv import Channel, Programme, channel_group, channel_name
from ..iptv.service import channel_logo

# What every guide time is told in. Apps read the guide's times in the server's time zone.
_TIME_ZONE = "UTC"
# How many guide entries get_short_epg gives when the app does not say.
SHORT_GUIDE = 4


def stream_id(channel: Channel) -> int:
    """The channel's number in the API, the same for as long as its profile covers its collection.

    The Cantor pairing of the two ids, which stays small enough for apps that keep it in 32 bits.
    """
    a, b = channel.profile.id, channel.collection.id
    return (a + b) * (a + b + 1) // 2 + b


def channel_with_stream_id(channels: list[Channel], number: int) -> Optional[Channel]:
    return next((channel for channel in channels if stream_id(channel) == number), None)


def category_id(name: str) -> str:
    return str(zlib.crc32(name.encode()) & 0x7FFFFFFF)


def account_info(username: str, password: str, *, base_url: str, now: datetime) -> dict:
    """The answer to a sign-in: an active account without end, and the server the app talks to."""
    address = urlsplit(base_url)
    secure = address.scheme == "https"
    port = str(address.port or (443 if secure else 80))
    return {
        "user_info": {
            "username": username,
            "password": password,
            "message": "VODLoft",
            "auth": 1,
            "status": "Active",
            "exp_date": None,
            "is_trial": "0",
            "active_cons": "0",
            "created_at": None,
            # VODLoft does not count connections; apps refuse to play when this says none are free.
            "max_connections": "50",
            # A channel plays as HLS, or as the episode's file it redirects to.
            "allowed_output_formats": ["m3u8"],
        },
        "server_info": {
            "url": address.hostname,
            # Apps play from the port they signed in on, whichever of these their protocol reads.
            "port": port,
            "https_port": port,
            "server_protocol": address.scheme,
            "rtmp_port": "0",
            "timezone": _TIME_ZONE,
            "timestamp_now": int(now.timestamp()),
            "time_now": now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        },
    }


def live_categories(channels: list[Channel]) -> list[dict]:
    names = dict.fromkeys(channel_group(channel) for channel in channels)
    return [{"category_id": category_id(name), "category_name": name, "parent_id": 0} for name in names]


def live_streams(channels: list[Channel], *, base_url: str, category: Optional[str] = None) -> list[dict]:
    streams = []
    for channel in channels:
        group = category_id(channel_group(channel))
        if category and category != group:
            continue
        catch_up = channel.profile.catch_up_days
        streams.append({
            "num": channel.number,
            "name": channel_name(channel),
            "stream_type": "live",
            "stream_id": stream_id(channel),
            "stream_icon": channel_logo(channel, base_url) or "",
            "epg_channel_id": channel.id,
            "added": str(int(channel.profile.created_at.timestamp())),
            "is_adult": 0,
            "category_id": group,
            "category_ids": [int(group)],
            "custom_sid": "",
            "tv_archive": 1 if catch_up else 0,
            "direct_source": "",
            "tv_archive_duration": catch_up,
        })
    return streams


def _base64(text: Optional[str]) -> str:
    # The API sends a programme's title and description in base64.
    return base64.b64encode((text or "").encode()).decode()


def _guide_time(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def guide_listings(channel: Channel, programmes: list[Programme], now: datetime, *, short: bool) -> dict:
    """The channel's guide, as get_simple_data_table gives it; ``short`` (get_short_epg) leaves out what ended
    and whether a programme is on now."""
    listings = []
    for programme in programmes:
        episode = programme.episode
        listing = {
            "id": f"{stream_id(channel)}-{int(programme.start.timestamp())}",
            "epg_id": channel.id,
            "title": _base64(episode.title if episode is not None else "Off air"),
            "lang": "en",
            "start": _guide_time(programme.start),
            "end": _guide_time(programme.stop),
            "description": _base64(episode.description if episode is not None else None),
            "channel_id": channel.id,
            "start_timestamp": str(int(programme.start.timestamp())),
            "stop_timestamp": str(int(programme.stop.timestamp())),
            "stream_id": str(stream_id(channel)),
            # The guide starts where catch-up does, so every episode that ended can be played again.
            "has_archive": 1 if episode is not None and programme.stop <= now and channel.profile.catch_up_days else 0,
        }
        if not short:
            listing["now_playing"] = 1 if programme.start <= now < programme.stop else 0
        listings.append(listing)
    return {"epg_listings": listings}


def catch_up_start(value: str) -> Optional[datetime]:
    """The start of the programme an app plays again, as Xtream apps write it in UTC: ``2026-12-27:20-05`` or
    ``2026-12-27:20:05:00``, or seconds since 1970."""
    if value.isdigit():
        return datetime.fromtimestamp(int(value), timezone.utc)
    for layout in ("%Y-%m-%d:%H-%M", "%Y-%m-%d:%H:%M:%S", "%Y-%m-%d:%H:%M"):
        try:
            return datetime.strptime(value, layout).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None
