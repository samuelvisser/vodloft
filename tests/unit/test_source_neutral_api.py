"""Generic endpoints work for any Source, and only send a Source's own fields
when that Source has the Feature they belong to."""
from __future__ import annotations

import json

from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.errors import source_request_error_handler
from backend.services.source_requests import SourceRequestError
from sources import ANY_DOMAIN, LinkKind, ResolvedLink, SearchNotice, SearchResults, Site, Source, registry
from conftest import use_database


class StubSource(Source):
    """A Source with no Features, as a second service would start out."""

    id = "stub"
    name = "Stub Video"
    domains = ("stub.example",)
    sites = (Site("stub", "Stub", domains),)
    features = frozenset()

    def resolve(self, url, plan=None):
        if "/watch/" not in url:
            return None
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        return ResolvedLink(kind=LinkKind.MOVIE, slug=slug, url=url, title=f"Stub {slug}")

    def episode_media(self, *, slug, members_only, interactive=False):
        raise NotImplementedError

    def movie_playback(self, **_kwargs):
        raise NotImplementedError


class CatchAllSource(StubSource):
    id = "catch_all"
    name = "Anything"
    domains = (ANY_DOMAIN,)
    sites = ()

    def resolve(self, url, plan=None):
        return ResolvedLink(kind=LinkKind.COLLECTION, slug="anything", url=url, title="Anything")


@pytest.fixture
def stub_sources(monkeypatch):
    # Only the stubs claim every domain, so no real catch-all Source answers first.
    sources = {key: source for key, source in registry._sources.items() if ANY_DOMAIN not in source.domains}
    monkeypatch.setattr(registry, "_sources", sources)
    catch_all = registry.register(CatchAllSource())
    stub = registry.register(StubSource())
    return stub, catch_all


@pytest.fixture
def session():
    from backend.db.core import Base
    import backend.db.models  # noqa: F401  (registers every table)

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    use_database(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()
    engine.dispose()


@pytest.fixture
def client(stub_sources, session, monkeypatch):
    from backend.api.endpoints.sources import router as source_router_module

    @contextmanager
    def db_session():
        yield session

    monkeypatch.setattr(source_router_module, "db_session", db_session)
    app = FastAPI()
    app.include_router(source_router_module.router, prefix="/api/v1")
    app.add_exception_handler(SourceRequestError, source_request_error_handler)
    with TestClient(app) as test_client:
        yield test_client


def _collection(source_key: str):
    from backend.db.models import Collection
    from backend.types.collection_types import EpisodeIdentifier, CollectionType

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return Collection(
        id=1, uuid="collection-uuid", slug="a-collection", title="A Collection", sharing_url="https://example.test/a-collection",
        membership_level="ALL_ACCESS", type=CollectionType.PODCAST.value,
        episode_identifier=EpisodeIdentifier.NUMBERED.value, author_name="Host", author_slug="host",
        source_key=source_key, ytdlp_options="", cookies_mode="automatic", split_chapters=False, show_seasons=False, check_frequency="default",
        episode_order="newest_first",
        created_at=now, updated_at=now,
    )


def test_sources_that_claim_every_domain_come_last(stub_sources):
    stub, catch_all = stub_sources
    assert registry.sources_for("https://www.stub.example/watch/x") == [stub, catch_all]
    assert registry.sources_for("https://elsewhere.example/") == [catch_all]


def test_daily_wire_links_are_parsed_by_path():
    from sources.dailywire.links import parse_link

    assert parse_link("https://www.dailywire.com/show/the-ben-shapiro-show") == (LinkKind.COLLECTION, "the-ben-shapiro-show")
    assert parse_link("https://www.dailywire.com/videos/run-hide-fight/") == (LinkKind.MOVIE, "run-hide-fight")
    assert parse_link("https://www.dailywire.com/episode/ep-1?x=1") == (LinkKind.EPISODE, "ep-1")
    assert parse_link("https://www.dailywire.com/hosts/jordan-b-peterson") == (LinkKind.CREATOR, "jordan-b-peterson")
    assert parse_link("https://www.dailywire.com/") is None
    assert parse_link("https://www.dailywire.com/about/team") is None


def test_a_daily_wire_host_link_is_recognised(monkeypatch):
    from types import SimpleNamespace

    from sources.dailywire import links

    show = SimpleNamespace(slug="the-jordan-b-peterson-podcast", author_slug="jordan-b-peterson",
                           author_name="Jordan B Peterson", author_headshot_path="https://img/jbp.jpg")
    catalog = SimpleNamespace(collections=[show], movies=[])
    monkeypatch.setattr(links, "_access_token", lambda: None)
    monkeypatch.setattr(links.MiddlewareClient, "get_catalog", lambda self: catalog)

    found = links.resolve_link("https://www.dailywire.com/hosts/jordan-b-peterson")
    assert (found.kind, found.slug, found.title) == (LinkKind.CREATOR, "jordan-b-peterson", "Jordan B Peterson")
    assert links.resolve_link("https://www.dailywire.com/hosts/nobody") is None


def _resolve(client, body):
    """The last line /resolve sends: the link it found, or what went wrong."""
    response = client.post("/api/v1/sources/resolve", json=body)
    assert response.status_code == 200, response.text
    return json.loads(response.text.strip().splitlines()[-1])


def _resolved(client, body):
    answer = _resolve(client, body)
    assert "link" in answer, answer
    return answer["link"]


def test_resolve_stops_at_the_first_source_that_recognises_the_link(client):
    lines = [json.loads(line) for line in client.post("/api/v1/sources/resolve", json={"url": "stub.example/watch/clip-1"}).text.splitlines()]
    # The Site it asks comes first, then the plan of the lookup, as it goes, then the link.
    assert lines[0] == {"site": "Stub"}
    assert lines[1]["plan"]["stages"][0]["label"] == "Finding the service the link comes from"
    assert lines[-2]["plan"]["stages"][-1]["id"] == "check_library"
    body = lines[-1]["link"]
    # A Source that names no kinds itself gets VODLoft's own name for each.
    assert body["source"].pop("kindNames")["movie"] == {"singular": "movie", "plural": "movies", "a": "a movie"}
    assert body["source"] == {"id": "stub", "name": "Stub Video", "domains": ["stub.example"], "features": [], "sitesLabel": None, "sites": [{"key": "stub", "name": "Stub", "added": False}], "searchSites": [], "siteKeys": ["stub"], "releaseDate": "start",
        "downloadOptions": {"videoHeights": [360, 480, 720, 1080, 1440, 2160, 4320], "audioOnly": True, "hlsBundle": False, "hlsHeights": [], "subtitles": False, "qualityChoices": False, "infoFile": False},
    }
    assert body["kind"] == "movie"
    assert body["slug"] == "clip-1"
    assert body["preview"]["title"] == "Stub clip-1"

    # The stub does not recognise this path, so the catch-all Source answers.
    fallback = _resolved(client, {"url": "https://stub.example/about"})
    assert fallback["source"]["id"] == "catch_all"


def test_resolve_explains_an_unrecognised_link(client, monkeypatch):
    monkeypatch.setattr(registry, "_sources", {"stub": StubSource()})
    response = client.post("/api/v1/sources/resolve", json={"url": "https://nothing.example/x"})
    assert response.status_code == 422
    assert "No Source recognises" in response.json()["detail"]


def test_a_link_looked_up_with_one_source_names_that_source(client, monkeypatch):
    monkeypatch.setattr(registry, "_sources", {"stub": StubSource()})
    answer = _resolve(client, {"url": "https://stub.example/about", "sourceKey": "stub"})
    assert answer == {"error": "Stub Video does not recognise this link"}


def test_resolve_reports_a_failing_source(client, monkeypatch):
    def broken(url, plan=None):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(registry.get_source("stub"), "resolve", broken)
    answer = _resolve(client, {"url": "https://stub.example/watch/x"})
    assert "Stub Video could not look up this link" in answer["error"]


def test_resolve_finds_the_collection_of_a_known_episode(client, session, monkeypatch):
    from backend.db.models import Episode, Season
    from backend.utils.helpers import generate_uuid

    collection = _collection("stub")
    season = Season(collection=collection, index=1, slug="season-1", name="One")
    episode = Episode(
        uuid=generate_uuid(), type="episode", collection=collection, season=season, index=1, episode_identifier="ep.1",
        slug="ep-1", title="Episode 1", duration=1.0, publish_status="published_final",
        sharing_url="https://stub.example/episode/ep-1", source_key="stub",
    )
    session.add_all([collection, season, episode])
    session.commit()

    monkeypatch.setattr(
        registry.get_source("stub"), "resolve",
        lambda url, plan=None: ResolvedLink(kind=LinkKind.EPISODE, slug="ep-1", url=url, title="Episode 1"),
    )
    body = _resolved(client, {"url": "https://stub.example/episode/ep-1"})
    assert body["kind"] == "episode"
    assert body["collectionSlug"] == "a-collection"
    assert body["collectionUrl"] == "https://example.test/a-collection"


def test_source_list_names_each_source_and_its_features(client):
    sources = {source["id"]: source for source in client.get("/api/v1/sources").json()}
    assert sources["stub"]["features"] == []
    assert "membership_levels" in sources["dailywire"]["features"]
    assert sources["dailywire"]["domains"] == ["dailywire.com"]


def test_collection_responses_have_the_same_shape_for_every_source(stub_sources):
    from backend.api.models.collection import CollectionAPIRead

    stub_collection = CollectionAPIRead.model_validate(_collection("stub")).model_dump(by_alias=True)
    dw_show = CollectionAPIRead.model_validate(_collection("dailywire")).model_dump(by_alias=True)

    assert stub_collection.keys() == dw_show.keys()
    assert stub_collection["sourceKey"] == "stub"
    assert stub_collection["sourceFeatures"] == []
    assert "live_episodes" in dw_show["sourceFeatures"]


def test_movie_and_episode_responses_send_every_field(stub_sources):
    from backend.api.models.episode import EpisodeAPIRead
    from backend.api.models.movie import MovieAPIRead

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    movie = MovieAPIRead.model_validate({
        "id": 1, "uuid": "u", "slug": "m", "title": "M", "extended_title": None, "description": None,
        "duration": 1.0, "background_image_path": None, "thumbnail_landscape_path": None,
        "thumbnail_portrait_path": None, "thumbnail_square_path": None, "sharing_url": None,
        "author_name": None, "author_slug": None, "logo_image_path": None, "mature_rating": None,
        "has_video": True, "is_downloadable": True, "status": None, "published_at": None,
        "background": None, "byline": None, "language": None, "origin_country": None, "images": {},
        "available_for": ["ALL_ACCESS"], "cast_and_crew": [], "directed_by": [], "genres": [], "hosts": [],
        "production_companies": [], "starring": [], "written_by": [], "release_date": None,
        "release_date_source": None, "release_date_source_id": None, "release_date_lookup_status": "pending",
        "release_date_lookup_attempted_at": None, "release_date_lookup_error": None,
        "movie_extras": [], "created_at": now, "updated_at": now, "source_key": "stub",
    }).model_dump(by_alias=True)
    assert movie["availableFor"] == ["ALL_ACCESS"]
    assert movie["movieExtras"] == []
    assert movie["officialTrailer"] is None and movie["officialTrailerId"] is None
    assert movie["sourceFeatures"] == []

    episode = EpisodeAPIRead.model_validate({
        "id": 1, "collection_id": 1, "season_id": 1, "index": 1, "publish_status": "published_final",
        "went_live_date": now, "published_date": now, "scheduled_date": None, "sharing_url": "https://x",
        "download_delay_passed": True, "download_delay_ready_at": None, "title": "E", "description": None,
        "duration": 1.0, "uuid": "u", "slug": "e", "background_image_path": None,
        "thumbnail_landscape_path": None, "thumbnail_portrait_path": None, "thumbnail_square_path": None,
        "episode_identifier": "ep.1", "site_number": None, "episode_type": None,
        "episode_extra_type": None, "episode_number": None, "episode_sub_number": None, "episode_label": "1",
        "created_at": now, "updated_at": now, "source_key": "stub",
    }).model_dump(by_alias=True)
    assert episode["wentLiveDate"] == now
    assert episode["sourceKey"] == "stub"


def test_api_routes_serialise_a_collection_from_any_source(stub_sources):
    from backend.api.models.collection import CollectionAPIRead

    app = FastAPI()

    @app.get("/collection", response_model=CollectionAPIRead)
    def collection():
        return CollectionAPIRead.model_validate(_collection("stub"))

    with TestClient(app) as test_client:
        body = test_client.get("/collection").json()
    assert body["membershipLevel"] == "ALL_ACCESS"
    assert body["sourceKey"] == "stub"


def test_a_preferred_source_is_asked_first(client, stub_sources):
    stub, catch_all = stub_sources
    assert registry.sources_for("https://www.stub.example/watch/x", {"stub": "catch_all"}) == [catch_all, stub]
    assert registry.sources_for("https://elsewhere.example/", {"stub": "catch_all"}) == [catch_all]

    body = _resolved(client, {"url": "https://stub.example/watch/clip-1"})
    assert body["source"]["id"] == "stub"
    assert [candidate["id"] for candidate in body["candidates"]] == ["stub", "catch_all"]

    picked = _resolved(client, {"url": "https://stub.example/watch/clip-1", "sourceKey": "catch_all"})
    assert picked["source"]["id"] == "catch_all"
    assert client.post("/api/v1/sources/resolve", json={"url": "https://stub.example/x", "sourceKey": "nope"}).status_code == 422


def test_the_preferred_source_per_site_is_saved(client):
    # Only a Site added to VODLoft is listed.
    assert "stub" not in {row["key"] for row in client.get("/api/v1/sources/sites").json()}
    assert client.post("/api/v1/sources/sites", json={"url": "https://stub.example/"}).status_code == 200
    sites = {row["key"]: row for row in client.get("/api/v1/sources/sites").json()}
    assert sites["stub"] == {
        "key": "stub", "name": "Stub", "domains": ["stub.example"], "sourceKeys": ["stub", "catch_all"],
        "defaultSourceKey": "stub", "preferredSourceKey": None,
    }

    saved = client.put("/api/v1/sources/sites/stub", json={"preferredSourceKey": "catch_all"}).json()
    assert saved["preferredSourceKey"] == "catch_all"
    body = _resolved(client, {"url": "https://stub.example/watch/clip-1"})
    assert body["source"]["id"] == "catch_all"

    assert client.put("/api/v1/sources/sites/stub", json={"preferredSourceKey": "nope"}).status_code == 422
    assert client.put("/api/v1/sources/sites/other", json={"preferredSourceKey": "stub"}).status_code == 422
    reset = client.put("/api/v1/sources/sites/stub", json={"preferredSourceKey": None}).json()
    assert reset["preferredSourceKey"] is None
    assert _resolved(client, {"url": "https://stub.example/watch/clip-1"})["source"]["id"] == "stub"


def test_a_source_with_search_is_searched_by_name(client, monkeypatch):
    from sources import Feature

    stub = registry.get_source("stub")
    assert client.get("/api/v1/sources/stub/search", params={"site": "stub", "q": "clip"}).status_code == 404

    monkeypatch.setattr(type(stub), "features", frozenset({Feature.SEARCH}))
    monkeypatch.setattr(type(stub), "search_sites", (Site("stub", "Stub Site", searchable=True),))
    assert client.get("/api/v1/sources/stub/search", params={"site": "other", "q": "clip"}).status_code == 404
    monkeypatch.setattr(stub, "search", lambda site, query: SearchResults([
        ResolvedLink(kind=LinkKind.COLLECTION, slug="clips", url="https://stub.example/collection/clips", title=f"{query} collection",
                     kind_label="Channel", facts=("3 videos",)),
    ], SearchNotice(badge="Search via stub", text="Answered by the stub")), raising=False)
    body = client.get("/api/v1/sources/stub/search", params={"site": "stub", "q": "clip"}).json()
    assert body == {
        "results": [{
            "kind": "collection", "slug": "clips", "url": "https://stub.example/collection/clips", "title": "clip collection",
            "description": None, "imageUrl": None, "authorName": None, "collectionSlug": None, "collectionUrl": None,
            "kindLabel": "Channel", "facts": ["3 videos"], "access": None, "accessLabel": None,
        }],
        "notice": {
            "badge": "Search via stub", "text": "Answered by the stub", "tone": "neutral",
            "linkLabel": None, "linkPath": None,
        },
    }


def test_a_quick_first_look_comes_before_the_link(client, monkeypatch):
    import threading
    import time

    from sources.contract import LinkPreview

    stub = registry.get_source("stub")
    previewed = threading.Event()

    def preview(url):
        previewed.set()
        return LinkPreview(
            title="Quick title", image_url="https://img/quick.jpg", author_name="Maker",
            kind=LinkKind.MOVIE, slug="clip-1", url="https://stub.example/watch/clip-1",
        )

    def resolve(url, plan=None):
        # The full lookup takes longer than the first look.
        previewed.wait(5)
        time.sleep(0.3)
        return ResolvedLink(kind=LinkKind.MOVIE, slug="clip-1", url=url, title="Full title")

    monkeypatch.setattr(stub, "preview", preview)
    monkeypatch.setattr(stub, "resolve", resolve)
    lines = [json.loads(line) for line in client.post("/api/v1/sources/resolve", json={"url": "https://stub.example/watch/clip-1"}).text.splitlines()]
    first_look = next(line["preview"] for line in lines if "preview" in line)
    # What the link is, so Add media can go on with it before the full lookup is done.
    assert first_look.pop("source")["id"] == "stub"
    assert first_look == {
        "title": "Quick title", "description": None, "imageUrl": "https://img/quick.jpg", "authorName": "Maker",
        "kind": "movie", "slug": "clip-1", "url": "https://stub.example/watch/clip-1",
    }
    assert next(index for index, line in enumerate(lines) if "preview" in line) < len(lines) - 1
    assert lines[-1]["link"]["preview"]["title"] == "Full title"


def test_a_link_only_signed_in_users_may_see_says_where_to_sign_in(client, session, monkeypatch, site_cookies_directory):
    from backend.db.models import Site as SiteRecord
    from sources import cookies

    def refused(url, plan=None):
        raise RuntimeError("ERROR: [Stub] x: Account authentication is required. Use --cookies-from-browser or --cookies")

    stub = registry.get_source("stub")
    monkeypatch.setattr(stub, "resolve", refused)
    monkeypatch.setattr(stub, "needs_cookies", lambda error: "--cookies" in error)
    answer = _resolve(client, {"url": "https://stub.example/watch/x"})
    assert answer == {
        "error": "Stub only shows this link to someone who is signed in, and VODLoft is not signed in on Stub.",
        "signIn": {"siteKey": "stub", "siteName": "Stub"},
    }
    # The Site is added, so its sign-in shows under Settings › Sites, where the message links to.
    assert session.get(SiteRecord, "stub") is not None

    # With a sign-in the Site turned down, the message says the sign-in may have run out.
    cookies.store_site_cookies("stub", ["stub.example\tTRUE\t/\tTRUE\t0\tsession\tabc"])
    answer = _resolve(client, {"url": "https://stub.example/watch/x"})
    assert answer["error"] == "Stub did not accept VODLoft's sign-in for this link. The sign-in may have run out."
    assert answer["signIn"] == {"siteKey": "stub", "siteName": "Stub"}

    # Any other failure stays as it was, without a Site to sign in on.
    monkeypatch.setattr(stub, "needs_cookies", lambda error: False)
    answer = _resolve(client, {"url": "https://stub.example/watch/x"})
    assert "Stub Video could not look up this link" in answer["error"]
    assert "signIn" not in answer


def test_a_refused_sign_in_is_named_for_any_yt_dlp_site():
    from sources.ytdlp.source import YtDlpSource

    source = YtDlpSource.__new__(YtDlpSource)
    # yt-dlp's own way of asking for a sign-in, which Reddit, Instagram and the rest share.
    assert source.needs_cookies(
        "ERROR: [Reddit] 1yvlc8x: Account authentication is required. Use --cookies-from-browser or --cookies for the"
        " authentication. See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp  for how to"
        " manually pass cookies"
    )
    assert source.needs_cookies(
        "ERROR: [Nebula] x: This video is only available for registered users. Use --username and --password, "
        "--netrc-cmd, or --netrc (nebula) to provide account credentials"
    )
    assert not source.needs_cookies("ERROR: [Reddit] x: Your IP address is unable to access the Reddit API")
