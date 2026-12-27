"""Stream profiles of several collections, of every collection or of a Site, and their episode filters."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import stream_site
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

NOW = datetime(2026, 11, 16, 20, 0, tzinfo=timezone.utc)


@pytest.fixture
def db_session():
    import backend.db.models  # noqa: F401
    from backend.db import Base
    from backend.db.models import Site

    engine = create_engine("sqlite+pysqlite:///:memory:")
    session = Session(engine)
    Base.metadata.create_all(engine)
    session.add_all([Site(key="dailywire", name="The Daily Wire"), Site(key="youtube", name="YouTube")])
    session.flush()
    yield session
    session.close()
    engine.dispose()


def _collection(session, slug, *, site="dailywire"):
    from backend.db.models import Collection, Season

    if site == "youtube":
        values = {"source_key": "ytdlp", "site_key": "youtube", "sharing_url": f"https://www.youtube.com/@{slug}"}
    else:
        values = {"source_key": "dailywire", "site_key": "dailywire", "sharing_url": f"https://www.dailywire.com/{slug}"}
    collection = Collection(
        uuid=f"{slug}-uuid", slug=slug, title=f"The {slug.title()}", description="About", membership_level="FREE",
        type="podcast", episode_identifier="numbered", author_name="Host", author_slug="host", **values,
    )
    session.add(collection)
    session.add(Season(collection=collection, index=1, slug=f"{slug}-season", name="Season 1", season_number=1))
    session.flush()
    return collection


def _episode(session, collection, number, *, at, title=None, minutes=30.0):
    from backend.db.models import Episode

    episode = Episode(
        source_key=collection.source_key, site_key=collection.site_key, uuid=f"{collection.slug}-{number}",
        type="episode", collection=collection, season=collection.seasons[0], index=number,
        episode_identifier=f"ep.{number}", slug=f"{collection.slug}-{number}", title=title or f"Episode {number}",
        description="What happens", duration=minutes * 60, publish_status="published_final",
        sharing_url=f"{collection.sharing_url}/{number}", published_date=at,
    )
    session.add(episode)
    session.flush()
    return episode


def _profile(session, model, scope, collections=(), *, site_key=None, filters=(), **values):
    from backend.db.models import RssStreamProfile
    from backend.services.sites import collection_sites

    if model is RssStreamProfile:
        values.setdefault("feed_url", "https://vodloft.test/feed.xml")
    sites = {site.key: site for collection in collections for site in collection_sites(collection)}
    profile = model(
        scope=scope, enable_profile=True, token=values.pop("token", f"{scope}-token"), site_key=site_key,
        collection=collections[0] if scope == "collection" else None,
        chosen_collections=list(collections) if scope == "collections" else [],
        sites=[
            stream_site(session, None, site=site, use_downloads=False, use_source_stream=True)
            for site in sites.values()
        ],
        filters=list(filters),
        **values,
    )
    session.add(profile)
    session.flush()
    return profile


def _line(position, **values):
    from backend.db.models import StreamProfileFilter

    return StreamProfileFilter(position=position, **values)


def test_each_scope_covers_its_collections(db_session):
    from backend.db.models import RssStreamProfile
    from backend.services.stream_profile_scope import profile_collections

    first, second = _collection(db_session, "first"), _collection(db_session, "second")
    video = _collection(db_session, "video", site="youtube")

    one = _profile(db_session, RssStreamProfile, "collection", [second], token="one")
    chosen = _profile(db_session, RssStreamProfile, "collections", [video, first], token="chosen")
    every = _profile(db_session, RssStreamProfile, "all", token="every")
    site = _profile(db_session, RssStreamProfile, "site", site_key="youtube", token="site")
    _episode(db_session, video, 1, at=NOW)

    assert profile_collections(one) == [second]
    assert profile_collections(chosen) == [first, video]
    assert profile_collections(every) == [first, second, video]
    assert profile_collections(site) == [video]
    # A collection added later is part of every collection at once.
    later = _collection(db_session, "later")
    assert profile_collections(every)[-1] == later


def test_every_collection_of_a_users_profile_is_only_what_they_may_use(db_session):
    from backend.db.models import RssStreamProfile
    from backend.db.models.user import User, UserSiteAccess
    from backend.services.stream_profile_scope import profile_collections

    first = _collection(db_session, "first")
    _collection(db_session, "video", site="youtube")
    viewer = User(
        username="viewer", password_hash="x", all_sites=False, other_sites=False,
        site_access=[UserSiteAccess(site_key="dailywire", allowed=True)],
    )
    db_session.add(viewer)
    db_session.flush()

    profile = _profile(db_session, RssStreamProfile, "all", owner_user_id=viewer.id)

    assert profile_collections(profile) == [first]


def test_a_feed_of_several_collections_holds_the_newest_episodes_of_all_of_them(db_session):
    from backend.db.models import RssStreamProfile
    from backend.services.stream_episodes import get_stream_items

    first, second = _collection(db_session, "first"), _collection(db_session, "second")
    _episode(db_session, first, 1, at=NOW - timedelta(days=3))
    _episode(db_session, second, 1, at=NOW - timedelta(days=2))
    _episode(db_session, first, 2, at=NOW - timedelta(days=1))
    _episode(db_session, _collection(db_session, "other"), 1, at=NOW)

    profile = _profile(db_session, RssStreamProfile, "collections", [first, second], title="Both")

    assert [episode.slug for episode, _ in get_stream_items(db_session, profile)] == [
        "first-2", "second-1", "first-1",
    ]


def test_a_combined_feed_is_named_by_the_profile(db_session):
    from backend.api.endpoints.feeds.service import render_rss_feed
    from backend.db.models import RssStreamProfile

    first, second = _collection(db_session, "first"), _collection(db_session, "second")
    profile = _profile(db_session, RssStreamProfile, "collections", [first, second], title="All my shows")

    class _Request:
        base_url = "https://vodloft.test/"
        headers: dict = {}
        url = "https://vodloft.test/feeds/rss/collections-token/feed.xml"

    assert "<title>All my shows</title>" in render_rss_feed(db_session, _Request(), profile).decode()


def test_a_site_profile_offers_only_that_sites_episodes(db_session):
    from backend.db.models import RssStreamProfile
    from backend.services.stream_episodes import get_stream_items

    show = _collection(db_session, "show")
    video = _collection(db_session, "video", site="youtube")
    _episode(db_session, show, 1, at=NOW - timedelta(days=1))
    _episode(db_session, video, 1, at=NOW)

    profile = _profile(db_session, RssStreamProfile, "site", [video], site_key="youtube", title="YouTube")

    assert [episode.slug for episode, _ in get_stream_items(db_session, profile)] == ["video-1"]


def test_an_iptv_profile_of_several_collections_has_a_channel_for_each(db_session):
    from backend.db.models import IptvStreamProfile
    from backend.services.iptv import channel_name, next_channel_number, profile_channels

    first, second = _collection(db_session, "first"), _collection(db_session, "second")
    profile = _profile(
        db_session, IptvStreamProfile, "collections", [first, second], title="My shows", channel_number=7,
    )

    channels = profile_channels(profile)

    assert [(channel.number, channel_name(channel)) for channel in channels] == [(7, "The First"), (8, "The Second")]
    assert len({channel.id for channel in channels}) == 2
    assert [channel.path for channel in channels] == [
        "/iptv/collections-token/channels/first", "/iptv/collections-token/channels/second",
    ]
    assert next_channel_number(db_session, None) == 9


def test_a_webdav_profile_of_several_collections_has_a_show_for_each(db_session):
    from backend.db.models import WebdavStreamProfile
    from backend.services.webdav import shows_for_token

    first, second = _collection(db_session, "first"), _collection(db_session, "second")
    _profile(db_session, WebdavStreamProfile, "all", title="Everything", token="share")

    assert [show.collection for show in shows_for_token(db_session, "share")] == [first, second]


def test_filters_skip_what_they_match_and_keep_the_latest_of_what_is_left(db_session):
    from backend.db.models import RssStreamProfile
    from backend.services.stream_episodes import get_stream_items
    from backend.services.stream_filters import filters_offer_episode

    show = _collection(db_session, "show")
    episodes = [
        _episode(db_session, show, number, at=NOW - timedelta(days=10 - number), title=title)
        for number, title in enumerate(["Intro", "Trailer: next week", "Big news", "Trailer: soon", "Recap"], 1)
    ]
    filters = [
        _line(0, action="skip", field="title", pattern="Trailer"),
        _line(1, action="only", field="published", count=2),
    ]
    profile = _profile(db_session, RssStreamProfile, "collection", [show], filters=filters)

    assert [episode.title for episode, _ in get_stream_items(db_session, profile)] == ["Recap", "Big news"]
    # An app asking for one episode it saw before is judged by every line but "the latest".
    assert filters_offer_episode(profile.filters, episodes[0])
    assert not filters_offer_episode(profile.filters, episodes[1])


def test_only_a_profile_of_one_collection_filters_on_seasons():
    from pydantic import ValidationError

    from backend.api.models.rss_stream_profile import RssStreamProfileAPIUpdate

    line = {"action": "skip", "field": "seasons", "seasonSlugs": ["show-season"]}
    body = {"title": "Shows", "enableProfile": True, "feedUrl": "https://x.test/f.xml", "sites": [], "filters": [line]}

    RssStreamProfileAPIUpdate.model_validate({**body, "scope": "collection", "collectionIds": [1]})
    with pytest.raises(ValidationError, match="one collection can filter on its seasons"):
        RssStreamProfileAPIUpdate.model_validate({**body, "scope": "collections", "collectionIds": [1, 2]})
