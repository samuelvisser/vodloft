"""The collection page's search: pages of only the episodes whose title has every word searched for."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

# Newest last.
TITLES = [
    "The Fall of Rome",
    "Why Protestantism Fails",
    "Is America Doomed to Repeat the Fall of Rome?",
    "Ranking the Animals I Most Want to Kill",
    "100% Rome_tour",
]


@pytest.fixture
def session():
    import backend.db.models  # noqa: F401
    from backend.db import Base
    from backend.db.models import Collection, Episode, Season
    from backend.types.collection_types import CollectionType, EpisodeIdentifier
    from backend.types.media_types import MediaType

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        collection = Collection(
            source_key="ytdlp", uuid="c", slug="show", title="Show", description="",
            sharing_url="https://www.youtube.com/@show", membership_level="FREE", type=CollectionType.PODCAST.value,
            episode_identifier=EpisodeIdentifier.NUMBERED.value, author_name="Show", author_slug="show",
        )
        season = Season(collection=collection, index=1, slug="season-1", name="Season 1")
        s.add_all([collection, season, *[
            Episode(
                source_key="ytdlp", uuid=f"ep.{day}", type=MediaType.EPISODE.value, collection=collection,
                season=season, index=day, episode_identifier=f"ep.{day}", slug=f"ep-{day}",
                title=title, description="", duration=60, publish_status="published_final",
                sharing_url=f"https://www.youtube.com/watch?v={day}",
                published_date=datetime(2026, 1, day, tzinfo=timezone.utc),
            )
            for day, title in enumerate(TITLES, start=1)
        ]])
        s.commit()
        yield s


def _slugs(page):
    return [episode.slug for episode in page.items]


def test_every_word_must_be_in_the_title(session):
    from backend.api.endpoints.episodes.service import get_episode_views_by_collection_page

    page = get_episode_views_by_collection_page(session, "show", cursor=None, limit=10, search="  rome   FALL ")
    assert _slugs(page) == ["ep-3", "ep-1"]
    assert (page.total, page.collection_total) == (2, 5)


def test_search_takes_like_wildcards_literally(session):
    from backend.api.endpoints.episodes.service import get_episode_views_by_collection_page

    assert _slugs(get_episode_views_by_collection_page(session, "show", cursor=None, limit=10, search="100%")) == ["ep-5"]
    assert _slugs(get_episode_views_by_collection_page(session, "show", cursor=None, limit=10, search="l_o")) == []


def test_search_follows_the_cursor(session):
    from backend.api.endpoints.episodes.service import get_episode_views_by_collection_page

    first = get_episode_views_by_collection_page(session, "show", cursor=None, limit=1, search="rome")
    assert _slugs(first) == ["ep-5"]
    second = get_episode_views_by_collection_page(session, "show", cursor=first.next_cursor, limit=1, search="rome")
    assert _slugs(second) == ["ep-3"]


def test_a_cursor_of_another_search_is_refused(session):
    from fastapi import HTTPException
    from backend.api.endpoints.episodes.service import get_episode_views_by_collection_page

    first = get_episode_views_by_collection_page(session, "show", cursor=None, limit=1, search="rome")
    with pytest.raises(HTTPException):
        get_episode_views_by_collection_page(session, "show", cursor=first.next_cursor, limit=1, search="fall")
