"""A custom collection's picture: taken from its links by itself, or one the user uploads."""
from __future__ import annotations

import subprocess

import pytest
from sqlalchemy import select

from test_link_seasons import _index, _update, links_source  # noqa: F401
from test_ytdlp_collections import _video, session  # noqa: F401


@pytest.fixture
def pictures(tmp_path, monkeypatch):
    from backend.services import collection_pictures, thumbnails

    root = tmp_path / "thumbnails"
    monkeypatch.setattr(thumbnails, "thumbnail_root", lambda: root)
    monkeypatch.setattr(collection_pictures, "thumbnail_root", lambda: root)
    return root


def _png(tmp_path) -> bytes:
    path = tmp_path / "picture.png"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x48", "-frames:v", "1", "-y", str(path)],
        check=True,
    )
    return path.read_bytes()


def _custom_collection(session, source):
    from backend.api.endpoints.collections.seasons.service import AddedLink
    from backend.db.core import run_write_transaction
    from backend.services.collections import add_links_only_collection
    from backend.types.collection_types import CollectionType

    slug = run_write_transaction(lambda s: add_links_only_collection(s, title="My Mix", collection_type=CollectionType.SERIES).slug)
    # The Site gives neither link a picture of its own, such as a YouTube playlist that just started.
    added = [
        AddedLink(ref, f"https://seasons.example/playlist?list={ref}", title, None, "seasons")
        for ref, title in (("PLmix", "The Mix"), ("PLmore", "More"))
    ]
    _update(session, slug, added=added)
    return slug


def test_links_without_a_picture_take_their_first_videos(links_source, session):
    from backend.db.models import Collection

    source = links_source
    source.items = {"PLmix": ("x", "y"), "PLmore": ("z",)}
    source.outside = {slug: _video(slug, 2024, month) for month, slug in enumerate(("x", "y", "z"), start=1)}
    slug = _custom_collection(session, source)
    collection = session.scalar(select(Collection).where(Collection.slug == slug))
    assert collection.link_image_path is None

    _index(session, collection, source)
    session.expire_all()
    collection = session.scalar(select(Collection).where(Collection.slug == slug))
    assert {link.title: link.image_path for link in collection.lists} == {
        "The Mix": "https://i.ytimg.com/vi/x/hq.jpg", "More": "https://i.ytimg.com/vi/z/hq.jpg",
    }
    # The collection shows its default link's, its first.
    assert collection.link_image_path == "https://i.ytimg.com/vi/x/hq.jpg"


def _client():
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient

    from backend.api.endpoints.collections import router
    from backend.services.errors import ServiceError

    app = FastAPI()
    # As the app answers a refusal: under the field it names.
    app.add_exception_handler(
        ServiceError,
        lambda _request, error: JSONResponse({"detail": [{"loc": ["body", error.field], "msg": str(error)}]}, status_code=422),
    )
    app.include_router(router.router, prefix="/api/v1")
    return TestClient(app)


def test_the_user_gives_a_custom_collection_a_picture(links_source, session, pictures, tmp_path):
    from backend.services.collection_pictures import own_picture_name
    from backend.db.models import Collection
    from backend.services.collection_assets import collection_asset_sources

    slug = _custom_collection(session, links_source)
    with _client() as client:
        response = client.put(
            f"/api/v1/collections/{slug}/picture", content=_png(tmp_path),
            headers={"Content-Type": "application/octet-stream"},
        )
        assert response.status_code == 200, response.text
        first = response.json()["thumbnailSquarePath"]
        assert first.startswith("thumbnails/collection-") and first.endswith(".jpg")
        assert (pictures / first.removeprefix("thumbnails/")).read_bytes()[:2] == b"\xff\xd8"

        # A new picture takes the old one's place, under a new name, so no app keeps showing the old one.
        second = client.put(
            f"/api/v1/collections/{slug}/picture", content=_png(tmp_path),
            headers={"Content-Type": "application/octet-stream"},
        ).json()["thumbnailSquarePath"]
        assert second != first and not (pictures / first.removeprefix("thumbnails/")).exists()

        session.expire_all()
        collection = session.scalar(select(Collection).where(Collection.slug == slug))
        # Feeds serve it, and media servers get it as the show's poster.
        assert own_picture_name(collection) == second.removeprefix("thumbnails/")
        assert {source.kind: source.url for source in collection_asset_sources(collection)}["poster"] == second
        session.rollback()

        # Without it, the collection shows its link's picture again.
        response = client.delete(f"/api/v1/collections/{slug}/picture")
        assert response.status_code == 200, response.text
        assert response.json()["thumbnailSquarePath"] is None
        assert not list(pictures.iterdir())


def test_only_a_picture_is_taken(links_source, session, pictures):
    slug = _custom_collection(session, links_source)
    with _client() as client:
        response = client.put(
            f"/api/v1/collections/{slug}/picture", content=b"not a picture",
            headers={"Content-Type": "application/octet-stream"},
        )
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["body", "picture"]
    assert not pictures.exists() or not list(pictures.iterdir())


def test_a_collection_with_a_link_shows_its_sites_picture(session, pictures, tmp_path):
    from test_ytdlp_collections import _collection

    _collection(session)
    with _client() as client:
        response = client.put(
            "/api/v1/collections/PL1/picture", content=_png(tmp_path),
            headers={"Content-Type": "application/octet-stream"},
        )
    assert response.status_code == 422, response.text


def test_a_feed_serves_the_picture_to_podcast_apps(links_source, session, pictures, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.endpoints.feeds.router import router as feeds_router
    from backend.db.models import Collection, RssStreamProfile

    slug = _custom_collection(session, links_source)
    session.add(RssStreamProfile(
        collection=session.scalar(select(Collection).where(Collection.slug == slug)), enable_profile=True, token="token",
        use_downloads=True, use_source_stream=False, preferred_format="format_1080p", prefer_exact_match=False,
        ep_id_type_list=["ep"], feed_url="https://vodloft.test/feeds/rss/token/mix.xml", video_output_mode="audio_hls",
        stream_live_episodes=False, live_episode_handoff_ids=[], max_items=0,
    ))
    session.commit()
    with _client() as client:
        picture = client.put(
            f"/api/v1/collections/{slug}/picture", content=_png(tmp_path),
            headers={"Content-Type": "application/octet-stream"},
        ).json()["thumbnailSquarePath"]

    app = FastAPI()
    app.include_router(feeds_router)
    with TestClient(app) as client:
        # Without signing in, as a podcast app asks.
        response = client.get(f"/feeds/rss/token/{picture}")
        assert response.status_code == 200 and response.content[:2] == b"\xff\xd8"
        # Only the collection's own picture, not any other picture VODLoft keeps.
        (pictures / "an-episode.jpg").write_bytes(b"\xff\xd8")
        assert client.get("/feeds/rss/token/thumbnails/an-episode.jpg").status_code == 404


def test_an_iptv_channel_shows_the_picture_as_its_logo(links_source, session, pictures, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.endpoints.iptv.router import router as iptv_router
    from backend.api.endpoints.iptv.service import render_playlist
    from backend.db.models import Collection
    from backend.db.models.stream_profile import IptvStreamProfile

    slug = _custom_collection(session, links_source)
    profile = IptvStreamProfile(
        collection=session.scalar(select(Collection).where(Collection.slug == slug)), enable_profile=True,
        token="channel", use_downloads=False, use_source_stream=True, preferred_format="format_1080p",
        prefer_exact_match=False, ep_id_type_list=["ep"], stream_live_episodes=False, channel_number=1,
    )
    session.add(profile)
    session.commit()
    with _client() as client:
        picture = client.put(
            f"/api/v1/collections/{slug}/picture", content=_png(tmp_path),
            headers={"Content-Type": "application/octet-stream"},
        ).json()["thumbnailSquarePath"]

    session.expire_all()
    playlist = render_playlist([session.get(IptvStreamProfile, profile.id)], base_url="https://vodloft.test", guide_url="g")
    assert f'tvg-logo="https://vodloft.test/iptv/channel/{picture}"' in playlist
    session.rollback()

    app = FastAPI()
    app.include_router(iptv_router)
    with TestClient(app) as client:
        response = client.get(f"/iptv/channel/{picture}")
        assert response.status_code == 200 and response.content[:2] == b"\xff\xd8"
        (pictures / "an-episode.jpg").write_bytes(b"\xff\xd8")
        assert client.get("/iptv/channel/thumbnails/an-episode.jpg").status_code == 404
