"""An episode's type set by hand: the identifier it gets, why a type is refused, and that numbering keeps it."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from conftest import use_database
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

START = datetime(2026, 3, 1, 20, 0, tzinfo=timezone.utc)


@pytest.fixture
def session(tmp_path, monkeypatch):
    import backend.db.models  # noqa: F401
    from backend.db import Base
    from config import get_settings

    engine = create_engine(
        "sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    use_database(engine)
    monkeypatch.setattr(get_settings().download_settings, "download_root", tmp_path)
    s = Session(engine)
    yield s
    s.close()
    engine.dispose()


def _show(s, identification):
    from backend.db.models import Collection, Season

    collection = Collection(
        source_key="dailywire", uuid="dw-show", slug="show", title="Show", description="",
        sharing_url="https://www.dailywire.com/show/show", membership_level="FREE", type="series",
        episode_identifier=identification, author_name="Host", author_slug="host",
    )
    s.add(collection)
    s.flush()
    s.add(Season(collection=collection, index=1, slug="show-s3", name="Three", season_number=3))
    s.flush()
    return collection


def _episode(s, collection, index, identifier, *, number=None):
    from backend.db.models import Episode

    episode = Episode(
        source_key=collection.source_key, uuid=f"ep-{index}", type="episode", collection=collection,
        season=collection.seasons[0], index=index, episode_identifier=identifier, slug=f"ep-{index}",
        title=f"Episode {index}", description="", duration=600.0, publish_status="published_final",
        sharing_url=f"https://example.test/{index}", published_date=START + timedelta(days=index),
        site_number=number,
    )
    s.add(episode)
    s.flush()
    return episode


def _identifiers(s, collection) -> dict[str, str]:
    from backend.db.models import Episode

    return {episode.slug: episode.episode_identifier for episode in s.query(Episode).filter_by(collection_id=collection.id)}


def _renumber(s, collection, identification):
    from backend.services.episode_identification import number_episodes, save_numbers
    from backend.services.season_state import load_state
    from backend.types.collection_types import EpisodeIdentifier

    state = load_state(s, collection)
    save_numbers(s, state, number_episodes(state, EpisodeIdentifier(identification)))


def _seasonal_show(s):
    collection = _show(s, "seasonal")
    _episode(s, collection, 1, "ep.S03E100", number="100")
    _episode(s, collection, 2, "ep-extra.other.S03E100.1", number="100.01")
    return collection


def test_an_extra_becomes_auxiliary_and_numbering_again_keeps_it(session):
    from backend.services.episode_types import change_episode_type, episode_types

    collection = _seasonal_show(session)
    assert [choice.key for choice in episode_types(session, "ep-2").choices] == ["ep", "ep-extra", "trailer", "aux"]

    change_episode_type(session, "ep-2", "aux")
    assert _identifiers(session, collection) == {"ep-1": "ep.S03E100", "ep-2": "aux.1"}

    types = episode_types(session, "ep-2")
    assert (types.tag, types.site_tag, types.chosen) == ("aux", "ep-extra", True)

    # Numbering the show again, also another way, keeps the type set by hand.
    _renumber(session, collection, "numbered")
    assert _identifiers(session, collection) == {"ep-1": "ep.100", "ep-2": "aux.1"}

    # The Site's type again follows the Site.
    change_episode_type(session, "ep-2", "ep-extra")
    assert _identifiers(session, collection) == {"ep-1": "ep.100", "ep-2": "ep-extra.other.100.1"}
    assert episode_types(session, "ep-2").chosen is False


def test_an_extra_becomes_a_normal_episode_where_the_show_is_numbered_by_date(session):
    from backend.services.episode_types import change_episode_type

    collection = _show(session, "date_based")
    _episode(session, collection, 1, "ep.2026-03-02T20:00:00.000000", number="100")
    _episode(session, collection, 2, "aux.1", number=None)
    change_episode_type(session, "ep-2", "ep")
    assert _identifiers(session, collection)["ep-2"].startswith("ep.2026-03-03")

    # Numbering the show again keeps it a normal episode.
    _renumber(session, collection, "date_based")
    assert _identifiers(session, collection)["ep-2"].startswith("ep.2026-03-03")


@pytest.mark.parametrize("identification", ["numbered", "seasonal"])
def test_a_normal_episode_without_its_own_number_is_refused_by_season_too(session, identification):
    from backend.services.episode_types import preview_episode_type

    collection = _show(session, identification)
    first = "ep.100" if identification == "numbered" else "ep.S03E100"
    extra = "ep-extra.other.100.1" if identification == "numbered" else "ep-extra.other.S03E100.1"
    _episode(session, collection, 1, first, number="100")
    _episode(session, collection, 2, extra, number="100.01")

    refusal = preview_episode_type(session, "ep-2", "ep").refusal
    assert refusal is not None and "It can be an auxiliary episode instead." in refusal


def test_a_normal_episode_is_refused_where_the_daily_wire_numbers_the_episodes(session):
    from backend.services.episode_types import change_episode_type, preview_episode_type
    from backend.services.errors import ServiceError

    collection = _show(session, "numbered")
    _episode(session, collection, 1, "ep.100", number="100")
    _episode(session, collection, 2, "ep-extra.other.100.1", number="100.01")

    preview = preview_episode_type(session, "ep-2", "ep")
    assert preview.refusal is not None
    assert "gives this one no number of its own" in preview.refusal
    assert "It can be an auxiliary episode instead." in preview.refusal
    with pytest.raises(ServiceError):
        change_episode_type(session, "ep-2", "ep")
    assert _identifiers(session, collection)["ep-2"] == "ep-extra.other.100.1"


def test_an_episode_extra_is_only_offered_where_the_site_numbers_it_as_one(session):
    from backend.services.episode_types import episode_types, preview_episode_type
    from backend.services.errors import ServiceError

    collection = _seasonal_show(session)
    assert "ep-extra" not in [choice.key for choice in episode_types(session, "ep-1").choices]
    with pytest.raises(ServiceError):
        preview_episode_type(session, "ep-1", "ep-extra")


def test_the_preview_shows_the_new_number(session):
    from backend.services.episode_types import preview_episode_type

    _seasonal_show(session)
    preview = preview_episode_type(session, "ep-2", "aux")
    assert preview.refusal is None and preview.busy is None
    assert [(change.before, change.after) for change in preview.effects.renumbered] == [
        ("S03E100.1 extra", "Auxiliary 1"),
    ]


def test_a_chosen_type_wins_over_a_new_number_from_the_site(session):
    from backend.db.models import Episode
    from backend.services.episode_numbering import Numbering
    from backend.services.episode_types import change_episode_type
    from task_manager.tasks.helpers.episodes.identifier_reconciliation import reconcile_episode_identifier

    collection = _seasonal_show(session)

    change_episode_type(session, "ep-2", "aux")
    episode = session.query(Episode).filter_by(slug="ep-2").one()
    numbering = Numbering(published=START, number=100, extra=2)
    reconcile_episode_identifier(session, episode, numbering)
    assert _identifiers(session, collection)["ep-2"] == "aux.1"
