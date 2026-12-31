"""The Xtream Codes server IPTV apps sign in to: the account, channels, guide and catch-up of an IPTV profile."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from test_iptv import _channel, _collection, _episode


@pytest.fixture
def db_session():
    import backend.db.models  # noqa: F401
    from backend.db import Base

    # The routes run in another thread than the test.
    engine = create_engine(
        "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    session = Session(engine)
    Base.metadata.create_all(engine)
    yield session
    session.close()
    engine.dispose()


@pytest.fixture
def client(db_session, monkeypatch):
    from backend.api.endpoints.xtream import router as xtream

    @contextmanager
    def session():
        yield db_session

    monkeypatch.setattr(xtream, "db_session", session)
    app = FastAPI()
    app.include_router(xtream.router)
    with TestClient(app, base_url="https://vodloft.test") as test_client:
        yield test_client


LOGIN = {"username": "tv", "password": "tv-password"}


def _signed_in_channel(db_session):
    now = datetime.now(timezone.utc)
    collection = _collection(db_session, "news")
    _episode(db_session, collection, 1, at=now - timedelta(hours=3))
    _episode(db_session, collection, 2, at=now - timedelta(minutes=10))
    return _channel(
        db_session, collection, number=5, require_sign_in=True,
        sign_in_username="tv", sign_in_password="tv-password",
    )


def test_an_app_signs_in_with_the_profiles_user_name_and_password(db_session, client):
    from backend.services.errors import NotFoundError
    from backend.services.iptv import channels_for_token

    _signed_in_channel(db_session)

    account = client.get("/player_api.php", params=LOGIN).json()
    assert account["user_info"]["auth"] == 1 and account["user_info"]["status"] == "Active"
    assert account["server_info"] | {"timestamp_now": 0, "time_now": ""} == {
        "url": "vodloft.test", "port": "443", "https_port": "443", "server_protocol": "https", "rtmp_port": "0",
        "timezone": "UTC", "timestamp_now": 0, "time_now": "",
    }
    assert client.get("/player_api.php", params={**LOGIN, "password": "wrong"}).status_code == 401
    assert client.get("/player_api.php", params={**LOGIN, "username": "else"}).status_code == 401
    assert client.get("/player_api.php").status_code == 401
    # A profile that requires signing in does not open by its playlist's address.
    with pytest.raises(NotFoundError):
        channels_for_token(db_session, "news-token")


def test_the_api_lists_the_channels_their_category_and_guide(db_session, client):
    from backend.api.endpoints.xtream.service import stream_id

    channel = _signed_in_channel(db_session)
    number = stream_id(channel)

    categories = client.get("/player_api.php", params={**LOGIN, "action": "get_live_categories"}).json()
    assert [category["category_name"] for category in categories] == ["The Daily Wire"]
    streams = client.get("/player_api.php", params={**LOGIN, "action": "get_live_streams"}).json()
    assert [(stream["num"], stream["name"], stream["stream_id"], stream["epg_channel_id"]) for stream in streams] == [
        (5, "The News", number, channel.id),
    ]
    assert streams[0]["category_id"] == categories[0]["category_id"] and streams[0]["tv_archive"] == 1
    other = client.get("/player_api.php", params={**LOGIN, "action": "get_live_streams", "category_id": "1"}).json()
    assert other == []
    assert client.get("/player_api.php", params={**LOGIN, "action": "get_vod_streams"}).json() == []

    short = client.get("/player_api.php", params={**LOGIN, "action": "get_short_epg", "stream_id": number}).json()
    titles = [base64.b64decode(listing["title"]).decode() for listing in short["epg_listings"]]
    assert titles[0] == "Episode 2" and len(titles) <= 4
    full = client.get("/player_api.php", params={**LOGIN, "action": "get_simple_data_table", "stream_id": number}).json()
    listings = full["epg_listings"]
    assert sum(listing["now_playing"] for listing in listings) == 1
    assert any(listing["has_archive"] for listing in listings)


def test_a_channel_plays_and_plays_again_at_its_iptv_addresses(db_session, client):
    from backend.api.endpoints.xtream.service import stream_id

    channel = _signed_in_channel(db_session)
    number = stream_id(channel)

    live = client.get(f"/live/tv/tv-password/{number}.m3u8", follow_redirects=False)
    assert (live.status_code, live.headers["location"]) == (
        302, "https://vodloft.test/iptv/news-token/channels/news/channel.m3u8",
    )
    assert client.get(f"/live/tv/wrong/{number}.ts", follow_redirects=False).status_code == 401
    assert client.get("/live/tv/tv-password/999.ts", follow_redirects=False).status_code == 404

    again = client.get(f"/timeshift/tv/tv-password/30/2026-12-27:19-05/{number}.ts", follow_redirects=False)
    assert again.headers["location"] == (
        "https://vodloft.test/iptv/news-token/channels/news/catchup.m3u8?utc="
        f"{int(datetime(2026, 12, 27, 19, 5, tzinfo=timezone.utc).timestamp())}"
    )
    query = client.get(
        "/streaming/timeshift.php", follow_redirects=False,
        params={**LOGIN, "stream": number, "start": "2026-12-27:19-05", "duration": 30},
    )
    assert query.headers["location"] == again.headers["location"]


def test_the_playlist_and_guide_answer_with_this_login(db_session, client):
    _signed_in_channel(db_session)

    playlist = client.get("/get.php", params={**LOGIN, "type": "m3u_plus", "output": "ts"})
    assert playlist.status_code == 200
    assert 'url-tvg="https://vodloft.test/xmltv.php?username=tv&password=tv-password"' in playlist.text
    assert "https://vodloft.test/iptv/news-token/channels/news/channel.m3u8" in playlist.text
    guide = client.get("/xmltv.php", params=LOGIN)
    assert guide.status_code == 200 and b"<programme" in guide.content
    assert client.get("/xmltv.php", params={**LOGIN, "password": "x"}).status_code == 401
