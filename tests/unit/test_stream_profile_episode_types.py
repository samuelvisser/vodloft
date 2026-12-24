from __future__ import annotations

from datetime import datetime, timezone

from conftest import stream_site
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.services.errors import ServiceError


def _rss_site(**values):
    from backend.api.models.stream_profile_site import RssStreamSiteSettingsIn

    return RssStreamSiteSettingsIn(**{
        "site_key": "dailywire", "use_downloads": False, "use_source_stream": True, "ep_id_type_list": ["ep"],
        **values,
    })


def test_a_create_request_needs_the_settings_of_each_site():
    from backend.api.models.rss_stream_profile import RssStreamProfileAPICreate

    with pytest.raises(ValidationError, match="sites"):
        RssStreamProfileAPICreate(collection_id=1, title="Test Show", enable_profile=True)


def test_audio_only_rss_site_settings_default_video_output_mode_to_null():
    assert _rss_site(preferred_format="format_audio_only").video_output_mode is None


def test_video_rss_site_settings_default_video_output_mode_to_audio_hls():
    from backend.types.stream_profile_types import RssVideoOutputMode

    assert _rss_site(preferred_format="format_1080p").video_output_mode is RssVideoOutputMode.AUDIO_HLS


def test_audio_only_rss_site_settings_reject_video_output_mode():
    with pytest.raises(ValidationError, match="Audio-only Stream Profiles cannot have a video output mode"):
        _rss_site(preferred_format="format_audio_only", video_output_mode="audio_hls")


def test_video_rss_site_settings_require_video_output_mode():
    with pytest.raises(ValidationError, match="Video Stream Profiles require a video output mode"):
        _rss_site(preferred_format="format_1080p", video_output_mode=None)


def test_the_video_output_mode_of_a_site_is_nullable():
    from backend.db.models import StreamProfileSite

    assert StreamProfileSite.__table__.c.video_output_mode.nullable is True


@pytest.fixture
def db_session():
    import backend.db.models  # noqa: F401
    from backend.db import Base

    engine = create_engine("sqlite+pysqlite:///:memory:")
    session = Session(engine)
    Base.metadata.create_all(engine)
    yield session
    session.close()
    engine.dispose()


def test_feed_items_respect_stream_profile_episode_types(db_session):
    from backend.services.stream_episodes import get_media_for_episode, get_stream_items
    from backend.db.models import Episode, RssStreamProfile, Season, Collection
    from backend.types.collection_types import EpisodeIdentifier, CollectionType

    collection = Collection(
        source_key="dailywire",
        uuid="collection-uuid",
        slug="collection",
        title="Collection",
        description="Description",
        sharing_url="https://www.dailywire.com/show/collection",
        membership_level="FREE",
        type=CollectionType.PODCAST.value,
        episode_identifier=EpisodeIdentifier.NUMBERED.value,
        author_name="Host",
        author_slug="host",
    )
    season = Season(collection=collection, index=1, slug="season-1", name="Season 1")
    normal = Episode(
        source_key="dailywire",
        uuid="normal-uuid",
        type="episode",
        collection=collection,
        season=season,
        index=1,
        episode_identifier="ep.1",
        slug="normal",
        title="Normal",
        description="Normal episode",
        duration=1200,
        publish_status="published_final",
        sharing_url="https://example.test/normal",
        published_date=datetime(2026, 9, 1, tzinfo=timezone.utc),
    )
    auxiliary = Episode(
        source_key="dailywire",
        uuid="aux-uuid",
        type="episode",
        collection=collection,
        season=season,
        index=2,
        episode_identifier="aux.1",
        slug="auxiliary",
        title="Auxiliary",
        description="Auxiliary episode",
        duration=600,
        publish_status="published_final",
        sharing_url="https://example.test/auxiliary",
        published_date=datetime(2026, 8, 31, tzinfo=timezone.utc),
    )
    profile = RssStreamProfile(
        collection=collection,
        enable_profile=True,
        token="token",
        sites=[stream_site(
            db_session, collection, use_downloads=False, use_source_stream=True, preferred_format="format_audio_only",
        )],
        feed_url="https://vodloft.test/feed.xml",
    )

    db_session.add_all([collection, season, normal, auxiliary, profile])
    db_session.flush()

    assert [episode.slug for episode, _ in get_stream_items(db_session, profile)] == ["normal"]

    with pytest.raises(ServiceError) as exc_info:
        get_media_for_episode(db_session, profile, auxiliary.slug)
    assert exc_info.value.status_code == 404
