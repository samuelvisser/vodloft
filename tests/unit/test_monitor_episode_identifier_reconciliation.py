from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import Mock

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session

from conftest import use_database


def test_a_pending_check_takes_the_daily_wires_number_while_the_episode_stays_live(monkeypatch):
    import backend.db.models  # noqa: F401
    from backend.db import Base
    from backend.db.models import Episode, Season, Collection
    from backend.types.episode_types import EpisodePublishStatus
    from backend.types.collection_types import EpisodeIdentifier, CollectionType
    from backend.utils.helpers import generate_uuid
    from sources.dailywire.api.records import DwEpisodeDetailRecord
    from task_manager.tasks.helpers.episodes import events as episode_events
    from sources.dailywire import source
    from task_manager.tasks.workers.monitor_pending_episode import pending_checks

    engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    use_database(engine)
    session = Session(engine)

    collection = Collection(
        source_key="dailywire",
        uuid="collection-uuid",
        slug="the-ben-shapiro-show",
        title="The Ben Shapiro Show",
        description=None,
        sharing_url="https://www.dailywire.com/show/the-ben-shapiro-show",
        membership_level="FREE",
        type=CollectionType.PODCAST.value,
        episode_identifier=EpisodeIdentifier.NUMBERED.value,
        author_name="Ben Shapiro",
        author_slug="ben-shapiro",
    )
    season = Season(collection=collection, index=1, slug="2026", name="2026", season_type="normal", season_number=1)
    session.add_all([collection, season])
    session.flush()

    old_identifier = "ep-extra.other.2500.1"
    episode = Episode(
        source_key="dailywire",
        uuid=generate_uuid(),
        type="episode",
        collection=collection,
        season=season,
        index=2500,
        episode_identifier=old_identifier,
        slug="the-ben-shapiro-show-2500",
        source_slug="the-ben-shapiro-show-2500",
        title="BREAKING: Judge Threatens Mistrial",
        duration=3600,
        publish_status=EpisodePublishStatus.LIVE.value,
        metadata_is_final=False,
        sharing_url="https://example.test/episode",
        published_date=datetime.now(timezone.utc),
    )
    session.add(episode)
    session.commit()

    published_at = datetime.now(timezone.utc)
    detail = DwEpisodeDetailRecord(
        dw_id="remote-2500",
        slug=episode.slug,
        title=episode.title,
        description=None,
        duration=3600,
        episode_number="2500.00",
        display_episode_number="2500",
        background_image_path=None,
        sharing_url=episode.sharing_url,
        publish_status="LIVE",
        is_downloadable=False,
        available_for=[],
        thumbnail_landscape_path=None,
        thumbnail_portrait_path=None,
        thumbnail_square_path=None,
        published_date=published_at,
        scheduled_date=None,
        audio_url="https://example.test/audio.mp3",
        video_url="https://example.test/video.m3u8",
        delivery_mode="VOD",
        progress=0,
        next_episode_url=None,
        playback_status=None,
    )

    class FakeClient:
        def __init__(self, *, access_token=None):
            pass

        def get_episode_details(self, slug, *, require_member_exclusive):
            assert slug == episode.slug
            assert require_member_exclusive is False
            return detail

    monkeypatch.setattr(source, "MiddlewareClient", FakeClient)
    monkeypatch.setattr(episode_events, "queue_event", Mock())
    monkeypatch.setattr(pending_checks, "_last_checked", {})

    result = pending_checks.run_pending_checks(session)

    assert (result.checked, result.failed, result.published) == (1, 0, 0)
    session.expire_all()
    stored = session.get(Episode, episode.id)
    assert stored is not None
    assert stored.episode_identifier == "ep.2500"
    assert stored.source_number == "2500.00"

    session.close()
    engine.dispose()
