from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from conftest import add_sites
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture
def db_session():
    import backend.db.models  # noqa: F401
    from backend.db import Base

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = Session(engine)
    yield session
    session.close()
    engine.dispose()


def _make_collection(session: Session, *, slug: str, collection_type: str):
    from backend.db.models import Collection
    from backend.types.collection_types import EpisodeIdentifier

    collection = Collection(
        source_key="dailywire",
        uuid=f"{slug}-uuid",
        slug=slug,
        title=slug.replace("-", " ").title(),
        description=None,
        sharing_url=f"https://example.test/{slug}",
        membership_level="FREE",
        type=collection_type,
        episode_identifier=EpisodeIdentifier.NUMBERED.value,
        author_name="Host",
        author_slug="host",
    )
    session.add(collection)
    session.flush()
    return collection


def _add_episode(
    session: Session,
    collection,
    *,
    index: int,
    title: str | None = None,
    season_name: str = "Season 1",
):
    from backend.db.models import Episode, Season
    from backend.utils.helpers import generate_uuid

    season = next((item for item in collection.seasons if item.name == season_name), None)
    if season is None:
        season = Season(
            collection=collection,
            index=len(collection.seasons) + 1,
            slug=f"season-{len(collection.seasons) + 1}",
            name=season_name,
        )
        session.add(season)
        session.flush()

    episode = Episode(
        source_key="dailywire",
        uuid=generate_uuid(),
        type="episode",
        collection=collection,
        season=season,
        index=index,
        episode_identifier=f"ep.{index}",
        slug=f"{collection.slug}-episode-{index}",
        title=title or f"Episode {index}",
        duration=100.0,
        publish_status="published_final",
        sharing_url=f"https://example.test/{collection.slug}/{index}",
        site_key=collection.site_key,
        published_date=datetime(2026, 9, 1, 12, 0, 0, tzinfo=timezone.utc) + timedelta(days=index),
    )
    session.add(episode)
    session.flush()
    return episode


def test_collection_sources_page_through_every_episode_in_scope(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.types.local_media_profile_types import (
        LocalMediaProfileType,
        CollectionLocalMediaProfileScope,
    )
    from backend.types.collection_types import CollectionType

    podcast = _make_collection(db_session, slug="alpha-podcast", collection_type=CollectionType.PODCAST.value)
    series = _make_collection(db_session, slug="beta-series", collection_type=CollectionType.SERIES.value)
    for index in range(1, 5):
        _add_episode(db_session, podcast, index=index)
    for index in range(1, 4):
        _add_episode(db_session, series, index=index)

    first = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        CollectionLocalMediaProfileScope.PODCAST,
        cursor=None,
        limit=2,
    )
    second = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        CollectionLocalMediaProfileScope.PODCAST,
        cursor=first.next_cursor,
        limit=2,
    )

    assert first.has_more is True
    assert second.has_more is False
    assert [source.values["episode_number"] for source in first.items + second.items] == [
        "1", "2", "3", "4",
    ]
    assert {source.values["collection_title"] for source in first.items + second.items} == {
        "Alpha Podcast",
    }


def test_collection_source_search_can_match_parent_and_episode_terms(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.types.local_media_profile_types import LocalMediaProfileType
    from backend.types.collection_types import CollectionType

    collection = _make_collection(
        db_session,
        slug="biblical-series-genesis",
        collection_type=CollectionType.SERIES.value,
    )
    _add_episode(db_session, collection, index=1, title="Jacob: Wrestling with God")
    _add_episode(db_session, collection, index=2, title="Joseph and the Coat of Many Colors")

    result = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        search="Genesis Jacob",
        limit=30,
    )

    assert [source.values["episode_title"] for source in result.items] == [
        "Jacob: Wrestling with God",
    ]


def test_collection_source_search_ranks_the_strongest_phrase_match_first(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.types.local_media_profile_types import LocalMediaProfileType
    from backend.types.collection_types import CollectionType

    collection = _make_collection(
        db_session,
        slug="the-ben-shapiro-show",
        collection_type=CollectionType.PODCAST.value,
    )
    _add_episode(db_session, collection, index=1, title="Trump Gets It Right On Radical Islam")
    _add_episode(db_session, collection, index=2, title="Radical Islam's Front Group EXPOSED By Texas!")
    _add_episode(db_session, collection, index=3, title="Radical Islam INVADES The US Senate?!")
    _add_episode(db_session, collection, index=4, title="Radical Islam Is On The March")

    result = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        search="Radical Islam is on the",
    )

    assert result.items[0].values["episode_title"] == "Radical Islam Is On The March"


def test_collection_scope_excludes_other_collection_types_even_when_search_matches(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.types.local_media_profile_types import (
        LocalMediaProfileType,
        CollectionLocalMediaProfileScope,
    )
    from backend.types.collection_types import CollectionType

    podcast = _make_collection(db_session, slug="shared-podcast", collection_type=CollectionType.PODCAST.value)
    series = _make_collection(db_session, slug="shared-series", collection_type=CollectionType.SERIES.value)
    _add_episode(db_session, podcast, index=1, title="Shared title")
    _add_episode(db_session, series, index=1, title="Shared title")

    result = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        CollectionLocalMediaProfileScope.SERIES,
        search="Shared",
    )

    assert len(result.items) == 1
    assert result.items[0].values["collection_title"] == "Shared Series"


def test_movie_sources_include_movies_and_every_extra_with_server_search(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.db.models import Movie, MovieExtra
    from backend.types.local_media_profile_types import LocalMediaProfileType

    movie = Movie(
        source_key="dailywire",
        uuid="alpha-movie",
        type="movie",
        slug="alpha-movie",
        title="Alpha Movie",
        author_name="Alpha Studio",
        description=None,
        duration=6000,
        release_date=date(2024, 1, 2),
    )
    movie.movie_extras.extend([
        MovieExtra(
            source_key="dailywire",
            uuid="alpha-trailer",
            type="movie_extra",
            movie_extra_type="trailer",
            slug="alpha-trailer",
            title="Official Trailer",
            description=None,
            duration=120,
            published_date=datetime(2024, 1, 3, 12, 0, 0, tzinfo=timezone.utc),
        ),
        MovieExtra(
            source_key="dailywire",
            uuid="alpha-interview",
            type="movie_extra",
            movie_extra_type="interview",
            slug="alpha-interview",
            title="Cast Interview",
            description=None,
            duration=300,
            published_date=datetime(2024, 1, 4, 12, 0, 0, tzinfo=timezone.utc),
        ),
    ])
    db_session.add(movie)
    db_session.commit()

    all_sources = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.VIDEO,
        cursor=None,
        limit=2,
    )
    last_source = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.VIDEO,
        cursor=all_sources.next_cursor,
        limit=2,
    )
    trailer_search = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.VIDEO,
        search="Alpha Trailer",
    )

    assert all_sources.has_more is True
    assert last_source.has_more is False
    combined = all_sources.items + last_source.items
    assert [source.values["media_type"] for source in combined] == [
        "movie", "interview", "trailer",
    ]
    assert {source.values["movie_title"] for source in combined} == {"Alpha Movie"}
    assert [source.values["title"] for source in trailer_search.items] == ["Official Trailer"]


def test_movie_source_search_ranks_matching_extra_title_by_relevance(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.db.models import Movie, MovieExtra
    from backend.types.local_media_profile_types import LocalMediaProfileType

    movie = Movie(
        source_key="dailywire",
        uuid="radical-islam-movie",
        type="movie",
        slug="radical-islam-movie",
        title="The Radical Islam Documentary",
        description=None,
        duration=6000,
        release_date=date(2024, 1, 2),
    )
    movie.movie_extras.extend([
        MovieExtra(
            source_key="dailywire",
            uuid="radical-islam-commentary",
            type="movie_extra",
            movie_extra_type="commentary",
            slug="radical-islam-commentary",
            title="Trump Gets It Right On Radical Islam",
            description=None,
            duration=120,
            published_date=datetime(2024, 1, 3, 12, 0, 0, tzinfo=timezone.utc),
        ),
        MovieExtra(
            source_key="dailywire",
            uuid="radical-islam-march",
            type="movie_extra",
            movie_extra_type="commentary",
            slug="radical-islam-march",
            title="Radical Islam Is On The March",
            description=None,
            duration=300,
            published_date=datetime(2024, 1, 4, 12, 0, 0, tzinfo=timezone.utc),
        ),
    ])
    db_session.add(movie)
    db_session.commit()

    result = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.VIDEO,
        search="Radical Islam is on the",
    )

    assert [source.values["title"] for source in result.items] == [
        "Radical Islam Is On The March",
        "Trump Gets It Right On Radical Islam",
    ]


def test_video_profile_examples_hold_movies_and_videos_on_its_sites(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import get_output_template_source_page
    from backend.db.models import Movie, Video
    from backend.types.local_media_profile_types import LocalMediaProfileType

    add_sites(db_session, "youtube")
    db_session.add_all([
        Movie(source_key="dailywire", uuid="m", type="movie", slug="beta-movie", title="Beta Movie", duration=60),
        Video(
            source_key="ytdlp", uuid="v", type="video", slug="abc", title="Alpha Video", duration=60,
            sharing_url="https://www.youtube.com/watch?v=abc", site_key="youtube",
        ),
    ])
    db_session.commit()

    every_site = get_output_template_source_page(db_session, LocalMediaProfileType.VIDEO)
    assert [(item.label, item.values["media_type"]) for item in every_site.items] == [
        ("Alpha Video", "video"), ("Beta Movie", "movie"),
    ]
    # A single video leaves the movie values empty.
    assert every_site.items[0].values["movie_title"] == ""

    youtube = get_output_template_source_page(db_session, LocalMediaProfileType.VIDEO, site_keys=["youtube"])
    assert [item.label for item in youtube.items] == ["Alpha Video"]
    dailywire = get_output_template_source_page(db_session, LocalMediaProfileType.VIDEO, site_keys=["dailywire"])
    assert [item.label for item in dailywire.items] == ["Beta Movie"]


def test_empty_library_uses_fallback_but_empty_search_does_not(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.types.local_media_profile_types import LocalMediaProfileType

    fallback = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.VIDEO,
    )
    search = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.VIDEO,
        search="missing",
    )

    # A Video profile shows an example video and an example movie.
    assert [item.id for item in fallback.items] == ["example:video", "example:movie"]
    assert all(item.fallback for item in fallback.items)
    assert [item.values["media_type"] for item in fallback.items] == ["video", "movie"]
    assert search.items == []
    assert search.has_more is False



def test_random_collection_source_weights_collections_equally_before_episodes(db_session, monkeypatch):
    from backend.api.endpoints.local_media_profiles import output_template
    from backend.db.models import Episode
    from backend.types.local_media_profile_types import CollectionLocalMediaProfileScope
    from backend.types.collection_types import CollectionType

    crowded = _make_collection(
        db_session,
        slug="crowded-podcast",
        collection_type=CollectionType.PODCAST.value,
    )
    small = _make_collection(
        db_session,
        slug="small-podcast",
        collection_type=CollectionType.PODCAST.value,
    )
    for index in range(1, 11):
        _add_episode(db_session, crowded, index=index)
    _add_episode(db_session, small, index=1)

    # Make the SQL random ordering deterministic. Ordering the grouped collection rows
    # by collection id proves the first draw is over collections, not over all episode rows.
    monkeypatch.setattr(
        output_template.func,
        "random",
        lambda: Episode.collection_id.desc(),
    )
    source = output_template.get_random_collection_template_source(
        db_session,
        CollectionLocalMediaProfileScope.PODCAST,
    )

    assert source is not None
    assert source.values["collection_title"] == "Small Podcast"
    assert source.values["episode_title"] == "Episode 1"


def test_random_collection_source_respects_profile_scope(db_session):
    from backend.api.endpoints.local_media_profiles import output_template
    from backend.types.local_media_profile_types import CollectionLocalMediaProfileScope
    from backend.types.collection_types import CollectionType

    podcast = _make_collection(db_session, slug="podcast", collection_type=CollectionType.PODCAST.value)
    series = _make_collection(db_session, slug="series", collection_type=CollectionType.SERIES.value)
    _add_episode(db_session, podcast, index=1)
    _add_episode(db_session, series, index=1)

    source = output_template.get_random_collection_template_source(
        db_session,
        CollectionLocalMediaProfileScope.SERIES,
    )

    assert source is not None
    assert source.values["collection_title"] == "Series"


def test_a_saved_profile_starts_on_a_collection_that_downloads_to_it(db_session):
    from backend.api.endpoints.local_media_profiles import output_template
    from backend.db.models import CollectionLocalMediaProfile
    from backend.db.models.download_profile import DownloadProfile
    from backend.types.collection_types import CollectionType

    profile = CollectionLocalMediaProfile(
        slug="shows", name="Shows", output_template="/downloads/{{ collection }}/{{ episode }}.ext",
        preferred_format="format_1080p", collection_scope="podcast-and-series",
    )
    db_session.add(profile)
    collections = [
        _make_collection(db_session, slug=f"show-{number}", collection_type=CollectionType.SERIES.value)
        for number in range(5)
    ]
    for collection in collections:
        _add_episode(db_session, collection, index=1)
    db_session.add(DownloadProfile(
        collection=collections[3], local_media_profile=profile, enable_profile=True,
        download_with_countdown=False, redownload_final=False, delete_older_episodes=False,
    ))
    db_session.flush()

    for _ in range(5):
        source = output_template.get_random_collection_template_source(db_session, local_media_profile_id=profile.id)
        assert source.values["collection"] == "show-3"
    # A profile no collection downloads to yet starts anywhere.
    assert output_template.get_random_collection_template_source(db_session, local_media_profile_id=999) is not None


def test_a_profile_opened_from_a_collection_takes_its_example_from_that_collection(db_session):
    from backend.api.endpoints.local_media_profiles import output_template
    from backend.types.local_media_profile_types import CollectionLocalMediaProfileScope
    from backend.types.collection_types import CollectionType

    podcasts = [
        _make_collection(db_session, slug=f"podcast-{number}", collection_type=CollectionType.PODCAST.value)
        for number in range(5)
    ]
    for podcast in podcasts:
        _add_episode(db_session, podcast, index=1)
    music = _make_collection(db_session, slug="artist", collection_type=CollectionType.MUSIC.value)
    for index in range(1, 4):
        _add_episode(db_session, music, index=index)
    empty = _make_collection(db_session, slug="empty", collection_type=CollectionType.PODCAST.value)
    db_session.flush()

    # Even while the profile is still available for something the collection is not.
    for _ in range(5):
        source = output_template.get_random_collection_template_source(
            db_session, CollectionLocalMediaProfileScope.PODCAST_AND_SERIES, collection_id=music.id,
        )
        assert source.values["collection"] == "artist"
    # A collection without episodes leaves the choice to the profile.
    source = output_template.get_random_collection_template_source(
        db_session, CollectionLocalMediaProfileScope.PODCAST, collection_id=empty.id,
    )
    assert source is not None and source.values["collection"].startswith("podcast-")


def test_collection_source_anchor_opens_at_selected_episode_in_natural_order(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.types.local_media_profile_types import (
        LocalMediaProfileType,
        CollectionLocalMediaProfileScope,
    )
    from backend.types.collection_types import CollectionType

    alpha = _make_collection(db_session, slug="alpha-collection", collection_type=CollectionType.PODCAST.value)
    beta = _make_collection(db_session, slug="beta-collection", collection_type=CollectionType.PODCAST.value)
    for index in range(1, 6):
        _add_episode(db_session, alpha, index=index)
    beta_episodes = [
        _add_episode(db_session, beta, index=index)
        for index in range(1, 31)
    ]

    selected = beta_episodes[19]
    page = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        CollectionLocalMediaProfileScope.PODCAST,
        limit=5,
        anchor_source_id=f"episode:{selected.id}",
    )

    assert page.previous_cursor is not None
    assert page.next_cursor is not None
    assert [source.values["episode_number"] for source in page.items] == [
        "18", "19", "20", "21", "22",
    ]
    assert page.items[2].id == f"episode:{selected.id}"


def test_collection_source_anchor_does_not_override_search_order(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.types.local_media_profile_types import LocalMediaProfileType
    from backend.types.collection_types import CollectionType

    collection = _make_collection(db_session, slug="search-collection", collection_type=CollectionType.PODCAST.value)
    first = _add_episode(db_session, collection, index=1, title="Ordinary episode")
    _add_episode(db_session, collection, index=2, title="Unique selected result")

    page = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        search="Ordinary",
        limit=5,
        anchor_source_id=f"episode:{first.id}",
    )

    assert page.previous_cursor is None
    assert [source.values["episode_title"] for source in page.items] == ["Ordinary episode"]



def test_collection_source_cursor_survives_changes_before_boundary(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
    )
    from backend.types.local_media_profile_types import (
        LocalMediaProfileType,
        CollectionLocalMediaProfileScope,
    )
    from backend.types.collection_types import CollectionType

    collection = _make_collection(db_session, slug="cursor-collection", collection_type=CollectionType.PODCAST.value)
    episodes = [
        _add_episode(db_session, collection, index=index)
        for index in range(1, 6)
    ]
    db_session.commit()

    first = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        CollectionLocalMediaProfileScope.PODCAST,
        cursor=None,
        limit=2,
    )
    assert [source.values["episode_number"] for source in first.items] == ["1", "2"]
    assert first.next_cursor is not None

    # Remove and insert rows before the saved boundary. A cursor based on the
    # boundary's sort values must still resume at episode 3.
    db_session.delete(episodes[0])
    _add_episode(db_session, collection, index=0, title="Inserted before cursor")
    db_session.commit()

    second = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        CollectionLocalMediaProfileScope.PODCAST,
        cursor=first.next_cursor,
        limit=2,
    )
    assert [source.values["episode_number"] for source in second.items] == ["3", "4"]
    assert second.previous_cursor is not None

    previous = get_output_template_source_page(
        db_session,
        LocalMediaProfileType.COLLECTION,
        CollectionLocalMediaProfileScope.PODCAST,
        cursor=second.previous_cursor,
        limit=2,
    )
    assert [source.values["episode_number"] for source in previous.items] == ["0", "2"]


def test_collection_examples_follow_the_profiles_sites(db_session):
    from backend.api.endpoints.local_media_profiles.output_template import (
        get_output_template_source_page,
        get_random_collection_template_source,
    )
    from backend.types.local_media_profile_types import LocalMediaProfileType, CollectionLocalMediaProfileScope
    from backend.types.collection_types import CollectionType

    on_youtube = _make_collection(db_session, slug="alpha-youtube", collection_type=CollectionType.SERIES.value)
    on_dailywire = _make_collection(db_session, slug="beta-dailywire", collection_type=CollectionType.SERIES.value)
    add_sites(db_session, "youtube", "dailywire")
    on_youtube.site_key = "youtube"
    on_dailywire.site_key = "dailywire"
    for collection in (on_youtube, on_dailywire):
        for index in range(1, 4):
            _add_episode(db_session, collection, index=index)

    def titles(site_keys):
        page = get_output_template_source_page(
            db_session, LocalMediaProfileType.COLLECTION, CollectionLocalMediaProfileScope.PODCAST_AND_SERIES,
            limit=2, site_keys=site_keys,
        )
        labels = [source.label for source in page.items]
        while page.next_cursor:
            page = get_output_template_source_page(
                db_session, LocalMediaProfileType.COLLECTION, CollectionLocalMediaProfileScope.PODCAST_AND_SERIES,
                cursor=page.next_cursor, limit=2, site_keys=site_keys,
            )
            labels += [source.label for source in page.items]
        return labels

    assert len(titles(None)) == 6
    assert titles(["youtube"]) == [f"Alpha Youtube — Episode {index}" for index in range(1, 4)]
    # A profile only for Sites VODLoft does not know yet has no media to show, so it shows the made-up example.
    assert [source.fallback for source in get_output_template_source_page(
        db_session, LocalMediaProfileType.COLLECTION, site_keys=[],
    ).items] == [True]
    for _ in range(5):
        assert get_random_collection_template_source(db_session, site_keys=["dailywire"]).label.startswith("Beta Dailywire")
