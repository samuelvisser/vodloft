from __future__ import annotations

from conftest import available_artifact, use_database
from profile_filters import latest, only_seasons, only_types, published_days, with_filters
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session


def _make_collection(session, *, slug="test-collection", episode_identifier=None):
    from backend.db.models import Collection
    from backend.types.collection_types import EpisodeIdentifier, CollectionType

    collection = Collection(
        source_key="dailywire",
        uuid=f"{slug}-uuid",
        slug=slug,
        title="Test Show",
        description=None,
        sharing_url=f"https://example.test/{slug}",
        membership_level="FREE",
        type=CollectionType.PODCAST.value,
        episode_identifier=episode_identifier or EpisodeIdentifier.NUMBERED.value,
        author_name="Host",
        author_slug="host",
    )
    session.add(collection)
    session.flush()
    return collection


def _make_season(session, collection, *, index=1, slug="season-1", name="One"):
    from backend.db.models import Season

    season = Season(collection=collection, index=index, slug=slug, name=name)
    session.add(season)
    session.flush()
    return season


def _make_episode(session, collection, season, *, slug, ep_id, status, published_at, index):
    from backend.db.models import Episode
    from backend.utils.helpers import generate_uuid

    episode = Episode(
        source_key="dailywire",
        uuid=generate_uuid(),
        type="episode",
        collection=collection,
        season=season,
        index=index,
        episode_identifier=ep_id,
        slug=slug,
        title=f"Episode {slug}",
        duration=100.0,
        publish_status=status,
        sharing_url=f"https://example.test/{slug}",
        published_date=published_at,
    )
    session.add(episode)
    session.flush()
    return episode


def _make_local_media_profile(session, *, slug="audio"):
    from backend.db.models import LocalMediaProfile

    profile = LocalMediaProfile(
        slug=slug,
        name=slug,
        output_template="/downloads/{{ collection }}/{{ episode }}.ext",
        preferred_format="format_audio_only",
    )
    session.add(profile)
    session.flush()
    return profile


def _make_podcast_profile(session, collection, lmp, *filters, **overrides):
    from backend.db.models.download_profile import DownloadProfile

    defaults = dict(
        collection=collection,
        local_media_profile=lmp,
        enable_profile=True,
        download_with_countdown=False,
        redownload_final=False,
        delete_older_episodes=False,
    )
    defaults.update(overrides)
    profile = with_filters(DownloadProfile(**defaults), only_types("ep"), *filters)
    session.add(profile)
    session.flush()
    return profile


def _make_series_profile(session, collection, lmp, seasons, *filters, **overrides):
    from backend.db.models.download_profile import DownloadProfile

    defaults = dict(collection=collection, local_media_profile=lmp, enable_profile=True)
    defaults.update(overrides)
    profile = with_filters(
        DownloadProfile(**defaults), only_seasons(*(season.slug for season in seasons)), only_types("ep"), *filters,
    )
    session.add(profile)
    session.flush()
    return profile


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    import backend.db.models  # noqa: F401
    from backend.db import Base
    from config import get_settings

    engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    use_database(engine)
    session = Session(engine)
    monkeypatch.setattr(get_settings().download_settings, "download_root", tmp_path)
    # Keep existing profile tests focused on their own admission rules. Tests for
    # the global publication delay opt in explicitly below.
    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        0,
    )
    from task_manager.tasks.workers.download_profile_worker import service

    async def no_custom_index_wait(*_args, **_kwargs):
        # Custom Index readiness opens its own database session; these profiles use none.
        return None

    monkeypatch.setattr(service, "wait_for_custom_index_pair", no_custom_index_wait)
    yield session
    session.close()
    engine.dispose()


def _now():
    return datetime.now(timezone.utc)


def _completed_download(db_session, episode, lmp, profile, *, publish_status="published_final"):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from backend.types.media_types import MediaType
    from downloader.storage.identity import inspect_artifact
    from config import get_settings

    file_path = get_settings().download_settings.download_root / f"{episode.slug}-{lmp.id}.m4a"
    file_path.write_bytes(b"completed media")
    identity = inspect_artifact(file_path)
    download = EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=episode.id,
        local_media_profile_id=lmp.id,
        download_profile_id=profile.id,
        artifact_status=MediaDownloadArtifactStatus.AVAILABLE.value,
        downloaded_publish_status=publish_status,
        file_path=str(file_path),
        downloaded_bytes=identity.size_bytes,
        format_downloaded="audio",
        downloaded_at=_now(),
        artifact_stat_dev=identity.stat_dev,
        artifact_stat_ino=identity.stat_ino,
        artifact_size_bytes=identity.size_bytes,
        artifact_fingerprint=identity.fingerprint,
    )
    db_session.add(download)
    db_session.commit()
    return download


# ---------- profile scope ----------

def test_download_profile_worker_uses_dedicated_scoped_event():
    from task_manager.tasks.workers.download_profile_worker.event_adapter import DOWNLOAD_PROFILE_RUN_REQUESTED_EVENT
    from task_manager.tasks.workers.download_profile_worker import download_profile_worker

    event_names = {
        trigger.event_name
        for trigger in download_profile_worker._task_meta.triggers
        if trigger.trigger_type == "event"
    }
    assert DOWNLOAD_PROFILE_RUN_REQUESTED_EVENT in event_names
    assert "collection.indexed" not in event_names
    assert "download_profile.added" not in event_names
    assert "download_profile.updated" not in event_names
    assert "episode.published_final" not in event_names
    assert "episode.published_preliminary" not in event_names


def test_episode_trigger_creates_visible_delayed_download_operation(db_session, monkeypatch):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.episode_types import EpisodePublishStatus
    from config import get_settings
    from task_manager.scheduler.db import TaskOperation, TaskRun
    from task_manager.scheduler.operations import operation_admission_wait_state
    from task_manager.scheduler.types import OperationStatus
    from task_manager.tasks.workers.download_profile_worker import service

    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        10,
    )
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="fresh",
        ep_id="ep.1",
        status="published_final",
        published_at=_now() - timedelta(hours=1),
        index=1,
    )
    from task_manager.tasks.helpers.episodes.trusted_publication_timing import (
        track_monitor_publication_timing,
    )
    track_monitor_publication_timing(
        episode,
        old_status=EpisodePublishStatus.SOURCE_PROCESSING.value,
        new_status=EpisodePublishStatus.SOURCE_PROCESSING,
    )
    track_monitor_publication_timing(
        episode,
        old_status=EpisodePublishStatus.SOURCE_PROCESSING.value,
        new_status=EpisodePublishStatus.PUBLISHED_FINAL,
    )
    assert episode.safe_published_final is not None

    _make_podcast_profile(db_session, collection, lmp)
    # The worker ends its discovery transaction before locking each profile.
    db_session.commit()
    dispatch = Mock(return_value=0)
    monkeypatch.setattr(service, "dispatch_queued_media_download_operations", dispatch)

    asyncio.run(service.run_download_profile_worker(
        db_session,
        resource_type="episode",
        resource_id=episode.id,
    ))

    download = db_session.query(EpisodeMediaDownload).one()
    operation = db_session.query(TaskOperation).one()
    assert operation.resource_id == download.id
    assert operation.status == OperationStatus.WAITING.value
    assert operation_admission_wait_state(operation)["reason"] == "publication_delay"
    assert db_session.query(TaskRun).count() == 0
    dispatch.assert_called_once()


def test_podcast_profile_filters_by_type_status_and_countdown(db_session):
    from task_manager.tasks.workers.download_profile_worker._helpers import get_download_profile_episodes

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    now = _now()
    final_ep = _make_episode(db_session, collection, season, slug="final", ep_id="ep.1", status="published_final", published_at=now, index=1)
    countdown_ep = _make_episode(db_session, collection, season, slug="countdown", ep_id="ep.2", status="published_preliminary", published_at=now, index=2)
    _make_episode(db_session, collection, season, slug="live", ep_id="ep.3", status="live", published_at=now, index=3)
    _make_episode(db_session, collection, season, slug="trailer", ep_id="trailer.1", status="published_final", published_at=now, index=4)
    profile = _make_podcast_profile(db_session, collection, lmp)

    assert {e.slug for e in get_download_profile_episodes(db_session, profile)} == {final_ep.slug}
    profile.download_with_countdown = True
    assert {e.slug for e in get_download_profile_episodes(db_session, profile)} == {final_ep.slug, countdown_ep.slug}


def test_download_profile_selection_keeps_episodes_before_delay_deadline(db_session, monkeypatch):
    from config import get_settings
    from task_manager.tasks.workers.download_profile_worker._helpers import get_download_profile_episodes

    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        10,
    )
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    now = _now()
    aged = _make_episode(
        db_session,
        collection,
        season,
        slug="aged",
        ep_id="ep.1",
        status="published_final",
        published_at=now - timedelta(minutes=15),
        index=1,
    )
    fresh = _make_episode(
        db_session,
        collection,
        season,
        slug="fresh",
        ep_id="ep.2",
        status="published_final",
        published_at=now - timedelta(minutes=5),
        index=2,
    )
    profile = _make_podcast_profile(db_session, collection, lmp)

    assert {episode.slug for episode in get_download_profile_episodes(db_session, profile)} == {
        aged.slug,
        fresh.slug,
    }


def test_countdown_download_delay_uses_safe_live_ended(db_session, monkeypatch):
    from backend.services.episode_download_delay import episode_download_delay_ready_at
    from backend.types.episode_types import EpisodePublishStatus
    from config import get_settings
    from task_manager.tasks.helpers.episodes.trusted_publication_timing import (
        track_monitor_publication_timing,
    )

    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        10,
    )
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="countdown-after-live",
        ep_id="ep.1",
        status="published_preliminary",
        published_at=_now() - timedelta(hours=1),
        index=1,
    )
    track_monitor_publication_timing(
        episode,
        old_status=EpisodePublishStatus.LIVE.value,
        new_status=EpisodePublishStatus.LIVE,
    )
    track_monitor_publication_timing(
        episode,
        old_status=EpisodePublishStatus.LIVE.value,
        new_status=EpisodePublishStatus.PUBLISHED_PRELIMINARY,
    )

    assert episode.safe_live_ended is not None
    assert episode.safe_published_final is None
    assert episode_download_delay_ready_at(episode) == (
        episode.safe_live_ended + timedelta(minutes=10)
    )


def test_final_download_delay_uses_safe_published_final(db_session, monkeypatch):
    from backend.services.episode_download_delay import episode_download_delay_ready_at
    from backend.types.episode_types import EpisodePublishStatus
    from config import get_settings
    from task_manager.tasks.helpers.episodes.trusted_publication_timing import (
        track_monitor_publication_timing,
    )

    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        10,
    )
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="final-after-processing",
        ep_id="ep.1",
        status="published_final",
        published_at=_now() - timedelta(hours=1),
        index=1,
    )
    track_monitor_publication_timing(
        episode,
        old_status=EpisodePublishStatus.SOURCE_PROCESSING.value,
        new_status=EpisodePublishStatus.SOURCE_PROCESSING,
    )
    track_monitor_publication_timing(
        episode,
        old_status=EpisodePublishStatus.SOURCE_PROCESSING.value,
        new_status=EpisodePublishStatus.PUBLISHED_FINAL,
    )

    assert episode.safe_published_final is not None
    assert episode_download_delay_ready_at(episode) == (
        episode.safe_published_final + timedelta(minutes=10)
    )


def test_ensure_safe_delay_uses_recorded_final_when_safe_final_is_missing(db_session, monkeypatch):
    from backend.services.episode_download_delay import episode_download_delay_ready_at
    from backend.utils.episode_publication_timing import record_published_final_observation
    from config import get_settings

    settings = get_settings().download_settings
    monkeypatch.setattr(settings, "episode_download_delay_minutes", 10)
    monkeypatch.setattr(settings, "ensure_safe_delay", False)

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    now = _now()
    published_at = now - timedelta(hours=1)
    recorded_final = now - timedelta(minutes=2)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="safe-delay-recorded-final",
        ep_id="ep.1",
        status="published_final",
        published_at=published_at,
        index=1,
    )
    record_published_final_observation(
        episode,
        observed_at=recorded_final,
    )

    assert episode.safe_published_final is None
    assert episode_download_delay_ready_at(episode) == (
        published_at + timedelta(minutes=10)
    )

    monkeypatch.setattr(settings, "ensure_safe_delay", True)
    assert episode_download_delay_ready_at(episode) == (
        recorded_final + timedelta(minutes=10)
    )


def test_ensure_safe_delay_prefers_safe_final_over_recorded_final(db_session, monkeypatch):
    from backend.services.episode_download_delay import episode_download_delay_ready_at
    from backend.utils.episode_publication_timing import (
        RECORDED_PUBLISHED_FINAL_META_KEY,
        TRUSTED_PUBLISHED_FINAL_META_KEY,
        encode_recorded_published_final,
        encode_safe_published_final,
    )
    from config import get_settings

    settings = get_settings().download_settings
    monkeypatch.setattr(settings, "episode_download_delay_minutes", 10)
    monkeypatch.setattr(settings, "ensure_safe_delay", True)

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    now = _now()
    safe_final = now - timedelta(minutes=15)
    recorded_final = now - timedelta(minutes=2)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="safe-delay-safe-final-wins",
        ep_id="ep.1",
        status="published_final",
        published_at=now - timedelta(hours=1),
        index=1,
    )
    episode.set_meta(
        TRUSTED_PUBLISHED_FINAL_META_KEY,
        encode_safe_published_final(safe_final),
    )
    episode.set_meta(
        RECORDED_PUBLISHED_FINAL_META_KEY,
        encode_recorded_published_final(recorded_final),
    )

    assert episode_download_delay_ready_at(episode) == (
        safe_final + timedelta(minutes=10)
    )


def test_ensure_safe_delay_does_not_apply_when_download_delay_is_zero(db_session, monkeypatch):
    from backend.services.episode_download_delay import episode_download_delay_ready_at
    from backend.utils.episode_publication_timing import record_published_final_observation
    from config import get_settings

    settings = get_settings().download_settings
    monkeypatch.setattr(settings, "episode_download_delay_minutes", 0)
    monkeypatch.setattr(settings, "ensure_safe_delay", True)

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="safe-delay-disabled-by-zero",
        ep_id="ep.1",
        status="published_final",
        published_at=_now() - timedelta(hours=1),
        index=1,
    )
    record_published_final_observation(episode, observed_at=_now())

    assert episode_download_delay_ready_at(episode) is None


def test_final_download_delay_uses_last_known_pending_after_monitor_restart(db_session, monkeypatch):
    from backend.services.episode_download_delay import episode_download_delay_ready_at
    from backend.utils.episode_publication_timing import (
        LAST_KNOWN_PENDING_META_KEY,
        encode_last_known_pending,
    )
    from config import get_settings

    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        10,
    )
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    now = _now()
    last_known_pending = now - timedelta(minutes=2)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="final-after-restart",
        ep_id="ep.1",
        status="published_final",
        published_at=now - timedelta(hours=1),
        index=1,
    )
    episode.set_meta(
        LAST_KNOWN_PENDING_META_KEY,
        encode_last_known_pending(last_known_pending),
    )

    assert episode.safe_published_final is None
    assert episode.last_known_pending == last_known_pending
    assert episode_download_delay_ready_at(episode) == (
        last_known_pending + timedelta(minutes=10)
    )


def test_final_download_falls_back_instead_of_using_safe_live_ended(db_session, monkeypatch):
    from backend.services.episode_download_delay import episode_download_delay_ready_at
    from backend.types.episode_types import EpisodePublishStatus
    from config import get_settings
    from task_manager.tasks.helpers.episodes.trusted_publication_timing import (
        track_monitor_publication_timing,
    )

    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        10,
    )
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    published_at = _now() - timedelta(hours=1)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="final-with-only-live-end",
        ep_id="ep.1",
        status="published_final",
        published_at=published_at,
        index=1,
    )
    track_monitor_publication_timing(
        episode,
        old_status=EpisodePublishStatus.LIVE.value,
        new_status=EpisodePublishStatus.LIVE,
    )
    track_monitor_publication_timing(
        episode,
        old_status=EpisodePublishStatus.LIVE.value,
        new_status=EpisodePublishStatus.SOURCE_PROCESSING,
    )

    assert episode.safe_live_ended is not None
    assert episode.safe_published_final is None
    assert episode_download_delay_ready_at(episode) == (
        published_at + timedelta(minutes=10)
    )


def test_download_delay_falls_back_to_dailywire_timestamp_without_trusted_monitor(db_session, monkeypatch):
    from backend.services.episode_download_delay import episode_download_delay_ready_at
    from config import get_settings

    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        10,
    )
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    published_at = _now() - timedelta(hours=3)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="startup-backfill",
        ep_id="ep.1",
        status="published_final",
        published_at=published_at,
        index=1,
    )

    assert episode_download_delay_ready_at(episode) == (
        published_at + timedelta(minutes=10)
    )


def test_download_delay_does_not_backfill_outside_episode_count_scope(db_session, monkeypatch):
    from config import get_settings
    from task_manager.tasks.workers.download_profile_worker._helpers import get_download_profile_episodes

    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        10,
    )
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    now = _now()
    _make_episode(
        db_session,
        collection,
        season,
        slug="older",
        ep_id="ep.1",
        status="published_final",
        published_at=now - timedelta(minutes=20),
        index=1,
    )
    fresh = _make_episode(
        db_session,
        collection,
        season,
        slug="fresh",
        ep_id="ep.2",
        status="published_final",
        published_at=now - timedelta(minutes=5),
        index=2,
    )
    profile = _make_podcast_profile(
        db_session,
        collection,
        lmp,
        latest(1),
    )

    assert get_download_profile_episodes(db_session, profile) == [fresh]


def test_download_delay_does_not_remove_recent_artifact_from_retention_scope(db_session, monkeypatch):
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from config import get_settings
    from conftest import remove_older_episodes

    monkeypatch.setattr(
        get_settings().download_settings,
        "episode_download_delay_minutes",
        10,
    )
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="fresh",
        ep_id="ep.1",
        status="published_final",
        published_at=_now() - timedelta(minutes=5),
        index=1,
    )
    profile = _make_podcast_profile(
        db_session,
        collection,
        lmp,
        latest(1),
        delete_older_episodes=True,
    )
    existing = _completed_download(db_session, episode, lmp, profile)

    assert remove_older_episodes(db_session, profile) == 0
    assert existing.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value


def test_podcast_profile_respects_days_in_past_window(db_session):
    from task_manager.tasks.workers.download_profile_worker._helpers import get_download_profile_episodes

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    now = _now()
    recent = _make_episode(db_session, collection, season, slug="recent", ep_id="ep.1", status="published_final", published_at=now - timedelta(days=1), index=1)
    _make_episode(db_session, collection, season, slug="old", ep_id="ep.2", status="published_final", published_at=now - timedelta(days=30), index=2)
    profile = _make_podcast_profile(db_session, collection, lmp, published_days(7))

    assert [episode.slug for episode in get_download_profile_episodes(db_session, profile)] == [recent.slug]


def test_a_profile_downloads_episodes_without_a_publication_date(db_session):
    """They come after the dated ones, newest first."""
    from task_manager.tasks.workers.download_profile_worker._helpers import get_download_profile_episodes

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    _make_episode(db_session, collection, season, slug="undated-1", ep_id="ep.1", status="published_final", published_at=None, index=1)
    _make_episode(db_session, collection, season, slug="dated", ep_id="ep.2", status="published_final", published_at=_now(), index=2)
    _make_episode(db_session, collection, season, slug="undated-2", ep_id="ep.3", status="published_final", published_at=None, index=3)
    profile = _make_podcast_profile(db_session, collection, lmp)

    assert [episode.slug for episode in get_download_profile_episodes(db_session, profile)] == [
        "dated", "undated-2", "undated-1",
    ]


def test_series_profile_filters_by_seasons(db_session):
    from backend.types.collection_types import EpisodeIdentifier
    from task_manager.tasks.workers.download_profile_worker._helpers import get_download_profile_episodes

    collection = _make_collection(db_session, episode_identifier=EpisodeIdentifier.SEASONAL.value)
    season1 = _make_season(db_session, collection, index=1, slug="s1")
    season2 = _make_season(db_session, collection, index=2, slug="s2")
    lmp = _make_local_media_profile(db_session)
    now = _now()
    ep1 = _make_episode(db_session, collection, season1, slug="ep1", ep_id="ep.1", status="published_final", published_at=now, index=1)
    _make_episode(db_session, collection, season2, slug="ep2", ep_id="ep.2", status="published_final", published_at=now, index=2)
    profile = _make_series_profile(db_session, collection, lmp, [season1])

    assert {e.slug for e in get_download_profile_episodes(db_session, profile)} == {ep1.slug}


def test_seasonal_profile_also_applies_date_filters(db_session):
    from backend.types.collection_types import EpisodeIdentifier
    from task_manager.tasks.workers.download_profile_worker._helpers import get_download_profile_episodes

    collection = _make_collection(db_session, episode_identifier=EpisodeIdentifier.SEASONAL.value)
    season1 = _make_season(db_session, collection, index=1, slug="s1")
    season2 = _make_season(db_session, collection, index=2, slug="s2")
    lmp = _make_local_media_profile(db_session)
    now = _now()
    _make_episode(db_session, collection, season1, slug="old", ep_id="ep.1", status="published_final", published_at=now - timedelta(days=30), index=1)
    recent = _make_episode(db_session, collection, season1, slug="recent", ep_id="ep.2", status="published_final", published_at=now, index=2)
    _make_episode(db_session, collection, season2, slug="other-season", ep_id="ep.3", status="published_final", published_at=now, index=3)
    profile = _make_series_profile(db_session, collection, lmp, [season1], published_days(7))

    assert {e.slug for e in get_download_profile_episodes(db_session, profile)} == {recent.slug}


# ---------- persistent artifact reconciliation ----------

def test_ensure_episode_download_creates_absent_artifact(db_session):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="ep", ep_id="ep.1", status="published_final", published_at=_now(), index=1)
    profile = _make_podcast_profile(db_session, collection, lmp)

    action = ensure_episode_download(db_session, profile, episode)
    db_session.commit()

    row = db_session.get(EpisodeMediaDownload, action.media_download_id)
    assert action.needs_operation is True
    assert action.is_redownload is False
    assert row.artifact_status == MediaDownloadArtifactStatus.ABSENT.value
    assert row.download_profile_id == profile.id
    assert not hasattr(row, "download_status")
    assert not hasattr(row, "progress")


def test_ensure_episode_download_adopts_available_manual_artifact(db_session):
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="ep", ep_id="ep.1", status="published_final", published_at=_now(), index=1)
    profile = _make_podcast_profile(db_session, collection, lmp)
    manual = _completed_download(db_session, episode, lmp, profile)
    manual.download_profile_id = None
    db_session.commit()

    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download
    action = ensure_episode_download(db_session, profile, episode)

    assert action.needs_operation is False
    assert manual.download_profile_id == profile.id


def test_ensure_episode_download_respects_user_retry_suppression(db_session):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from backend.types.media_types import MediaType
    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="ep", ep_id="ep.1", status="published_final", published_at=_now(), index=1)
    profile = _make_podcast_profile(db_session, collection, lmp)
    download = EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=episode.id,
        local_media_profile_id=lmp.id,
        download_profile_id=profile.id,
        artifact_status=MediaDownloadArtifactStatus.ABSENT.value,
        automatic_retry_suppressed=True,
        file_path="/downloads/canceled.m4a",
    )
    db_session.add(download)
    db_session.commit()

    action = ensure_episode_download(db_session, profile, episode)
    assert action.needs_operation is False
    assert download.automatic_retry_suppressed is True


def test_ensure_episode_download_leaves_final_replacement_to_event_handler(db_session):
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="ep",
        ep_id="ep.1",
        status="published_final",
        published_at=_now(),
        index=1,
    )
    profile = _make_podcast_profile(
        db_session,
        collection,
        lmp,
        download_with_countdown=True,
        redownload_final=True,
    )
    existing = _completed_download(
        db_session,
        episode,
        lmp,
        profile,
        publish_status="published_preliminary",
    )
    existing.redownload_when_final = True
    db_session.commit()

    action = ensure_episode_download(db_session, profile, episode)

    assert action.needs_operation is False
    assert action.is_redownload is False
    assert existing.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value
    assert existing.downloaded_publish_status == "published_preliminary"
    assert existing.redownload_when_final is True


def test_ensure_episode_download_marks_automatic_countdown_for_final_replacement(db_session):
    from backend.db.models.media_download import EpisodeMediaDownload
    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="countdown",
        ep_id="ep.1",
        status="published_preliminary",
        published_at=_now(),
        index=1,
    )
    profile = _make_podcast_profile(
        db_session,
        collection,
        lmp,
        download_with_countdown=True,
        redownload_final=True,
    )

    action = ensure_episode_download(db_session, profile, episode)
    db_session.commit()

    row = db_session.get(EpisodeMediaDownload, action.media_download_id)
    assert action.needs_operation is True
    assert row.redownload_when_final is True


def test_ensure_episode_download_respects_profile_redownload_policy(db_session):
    from backend.db.models.media_download import EpisodeMediaDownload
    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(
        db_session,
        collection,
        season,
        slug="countdown-no-replace",
        ep_id="ep.2",
        status="published_preliminary",
        published_at=_now(),
        index=2,
    )
    profile = _make_podcast_profile(
        db_session,
        collection,
        lmp,
        download_with_countdown=True,
        redownload_final=False,
    )

    action = ensure_episode_download(db_session, profile, episode)
    db_session.commit()

    row = db_session.get(EpisodeMediaDownload, action.media_download_id)
    assert action.needs_operation is True
    assert row.redownload_when_final is False


@pytest.mark.parametrize("artifact_status", ["missing", "corrupted"])
def test_ensure_episode_download_rearms_unhealthy_artifact(db_session, artifact_status):
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="ep", ep_id="ep.1", status="published_final", published_at=_now(), index=1)
    profile = _make_podcast_profile(db_session, collection, lmp)
    existing = _completed_download(db_session, episode, lmp, profile)
    existing.artifact_status = artifact_status
    existing.artifact_error = "file watcher"
    # A healthy file on disk would be recovered as available, so remove it.
    Path(existing.file_path).unlink()
    db_session.commit()

    action = ensure_episode_download(db_session, profile, episode)

    assert action.needs_operation is True
    assert action.is_redownload is False
    assert existing.artifact_status == MediaDownloadArtifactStatus.ABSENT.value
    assert existing.artifact_error is None
    assert existing.downloaded_bytes is None


def test_a_missing_file_whose_folder_is_gone_too_is_not_downloaded_again(db_session):
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="ep", ep_id="ep.1", status="published_final", published_at=_now(), index=1)
    profile = _make_podcast_profile(db_session, collection, lmp)
    existing = _completed_download(db_session, episode, lmp, profile)
    Path(existing.file_path).unlink()
    # As when the disk with the downloads is not mounted: the show's folder is gone with the file.
    existing.file_path = str(Path(existing.file_path).parent / "The Show" / "ep.m4a")
    existing.artifact_status = MediaDownloadArtifactStatus.MISSING.value
    db_session.commit()

    action = ensure_episode_download(db_session, profile, episode)

    assert action.needs_operation is False
    assert existing.artifact_status == MediaDownloadArtifactStatus.MISSING.value
    assert existing.file_path.endswith("ep.m4a")


def test_a_download_that_keeps_failing_waits_longer_before_each_try(db_session):
    from backend.services.media_download_history import automatic_retry_at, record_media_download_history
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from backend.types.media_download_history_types import MediaDownloadHistoryAction
    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="ep", ep_id="ep.1", status="published_final", published_at=_now(), index=1)
    profile = _make_podcast_profile(db_session, collection, lmp)
    existing = _completed_download(db_session, episode, lmp, profile)
    Path(existing.file_path).unlink()
    existing.artifact_status = MediaDownloadArtifactStatus.ABSENT.value
    start = _now() - timedelta(days=3)

    def failed_try(at):
        # One try is up to three attempts.
        for seconds in range(3):
            record_media_download_history(
                db_session, existing.id, MediaDownloadHistoryAction.FAILED, occurred_at=at + timedelta(seconds=seconds),
            )
        db_session.commit()
        return at + timedelta(seconds=2)

    assert automatic_retry_at(db_session, existing.id) is None
    last = failed_try(start)
    assert automatic_retry_at(db_session, existing.id, now=last) == last + timedelta(hours=1)
    last = failed_try(last + timedelta(hours=1))
    assert automatic_retry_at(db_session, existing.id, now=last) == last + timedelta(hours=6)
    last = failed_try(last + timedelta(hours=6))
    assert automatic_retry_at(db_session, existing.id, now=last) == last + timedelta(days=1)
    assert automatic_retry_at(db_session, existing.id, now=last + timedelta(days=1)) is None

    # A Download Profile run leaves it alone while it waits.
    failed_try(_now() - timedelta(minutes=5))
    assert ensure_episode_download(db_session, profile, episode).needs_operation is False
    db_session.rollback()
    # Retry starts afresh.
    record_media_download_history(db_session, existing.id, MediaDownloadHistoryAction.RETRY_REQUESTED)
    db_session.commit()
    assert automatic_retry_at(db_session, existing.id) is None
    assert ensure_episode_download(db_session, profile, episode).needs_operation is True
    db_session.rollback()

    # A download that failed every time for a week is no longer tried by itself, and its log says why.
    existing.history.clear()
    db_session.commit()
    for days_ago in (8, 5, 2):
        failed_try(_now() - timedelta(days=days_ago))
    assert ensure_episode_download(db_session, profile, episode).needs_operation is False
    assert existing.automatic_retry_suppressed is True
    assert MediaDownloadHistoryAction.RETRIES_STOPPED.value in {row.action for row in existing.history}


# ---------- cleanup ----------

def test_cleanup_older_episodes_deletes_download_record_and_file(db_session, tmp_path):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from backend.types.media_types import MediaType
    from conftest import remove_older_episodes

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    now = _now()
    old_episode = _make_episode(db_session, collection, season, slug="old", ep_id="ep.1", status="published_final", published_at=now - timedelta(days=30), index=1)
    recent_episode = _make_episode(db_session, collection, season, slug="recent", ep_id="ep.2", status="published_final", published_at=now - timedelta(days=1), index=2)
    profile = _make_podcast_profile(db_session, collection, lmp, published_days(7), delete_older_episodes=True)

    old_file = tmp_path / "old.m4a"
    recent_file = tmp_path / "recent.m4a"
    old_file.write_bytes(b"data")
    recent_file.write_bytes(b"data")
    rows = [
        EpisodeMediaDownload(
            type=MediaType.EPISODE.value,
            media_item_id=episode.id,
            local_media_profile_id=lmp.id,
            download_profile_id=profile.id,
            **available_artifact(),
            file_path=str(path),
        )
        for episode, path in [(old_episode, old_file), (recent_episode, recent_file)]
    ]
    db_session.add_all(rows)
    db_session.commit()

    assert remove_older_episodes(db_session, profile) == 1
    assert not old_file.exists()
    assert recent_file.exists()
    remaining = {
        row.media_item_id: row
        for row in db_session.query(EpisodeMediaDownload).all()
    }
    assert set(remaining) == {recent_episode.id}
    assert remaining[recent_episode.id].artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value
    assert remaining[recent_episode.id].download_profile_id == profile.id


def test_retention_keeps_a_download_whose_file_it_cannot_delete(db_session, tmp_path, monkeypatch):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.media_types import MediaType
    from conftest import remove_older_episodes

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="old", ep_id="ep.1", status="published_final", published_at=_now() - timedelta(days=30), index=1)
    profile = _make_podcast_profile(db_session, collection, lmp, published_days(7), delete_older_episodes=True)
    old_file = tmp_path / "old.m4a"
    old_file.write_bytes(b"data")
    db_session.add(EpisodeMediaDownload(
        type=MediaType.EPISODE.value, media_item_id=episode.id, local_media_profile_id=lmp.id,
        download_profile_id=profile.id, **available_artifact(), file_path=str(old_file),
    ))
    db_session.commit()

    def refuse(path, *_args, **_kwargs):
        raise PermissionError(13, "Permission denied", str(path))

    with monkeypatch.context() as share:
        share.setattr(type(old_file), "unlink", refuse)
        assert remove_older_episodes(db_session, profile) == 0
    assert db_session.query(EpisodeMediaDownload).one().artifact_status == "available"
    assert remove_older_episodes(db_session, profile) == 1
    assert not old_file.exists() and db_session.query(EpisodeMediaDownload).count() == 0


def test_retention_that_runs_again_does_not_find_its_file_missing(db_session, tmp_path, caplog):
    """A write transaction runs again when another one was in the way. Retention must not have deleted the file
    in the first run, or the second finds the download's file gone and logs it as missing."""
    from backend.db.models.media_download import EpisodeMediaDownload, MediaDownloadHistory
    from backend.types.media_download_history_types import MediaDownloadHistoryAction
    from backend.types.media_types import MediaType
    from task_manager.tasks.workers.download_profile_worker._helpers import expired_downloads, remove_expired_downloads

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="old", ep_id="ep.1", status="published_final", published_at=_now() - timedelta(days=30), index=1)
    profile = _make_podcast_profile(db_session, collection, lmp, published_days(7), delete_older_episodes=True)
    old_file = tmp_path / "old.m4a"
    old_file.write_bytes(b"data")
    db_session.add(EpisodeMediaDownload(
        type=MediaType.EPISODE.value, media_item_id=episode.id, local_media_profile_id=lmp.id,
        download_profile_id=profile.id, **available_artifact(), file_path=str(old_file),
    ))
    db_session.commit()

    assert len(expired_downloads(db_session, profile)) == 1
    db_session.rollback()
    with caplog.at_level("WARNING"):
        expired = expired_downloads(db_session, profile)
    assert len(expired) == 1
    assert not db_session.query(MediaDownloadHistory).filter_by(
        action=MediaDownloadHistoryAction.ARTIFACT_MISSING.value,
    ).count()
    db_session.commit()
    assert remove_expired_downloads(expired) == 1

    assert "missing" not in caplog.text
    assert not old_file.exists()


# ---------- worker integration with universal operations ----------

def test_run_worker_creates_system_media_download_operation(db_session, monkeypatch):
    from task_manager.tasks.workers.download_profile_worker import service

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="ep", ep_id="ep.1", status="published_final", published_at=_now(), index=1)
    _make_podcast_profile(db_session, collection, lmp)
    db_session.commit()

    created = Mock(return_value=SimpleNamespace(id="op-1"))
    dispatched = Mock(return_value=1)
    monkeypatch.setattr(service, "create_media_download_operation", created)
    monkeypatch.setattr(service, "dispatch_queued_media_download_operations", dispatched)

    asyncio.run(service.run_download_profile_worker(db_session, resource_id=episode.id, resource_type="episode"))

    created.assert_called_once()
    _, kwargs = created.call_args
    assert kwargs["source"] == "SYSTEM"
    assert kwargs["is_redownload"] is False
    dispatched.assert_called_once()


def test_run_worker_does_not_recreate_a_deleted_download_record(db_session, monkeypatch):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.services.download_actions import delete_unavailable_media_download
    from task_manager.tasks.workers.download_profile_worker import service
    from task_manager.tasks.workers.download_profile_worker._helpers import ensure_episode_download

    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    episode = _make_episode(db_session, collection, season, slug="ep", ep_id="ep.1", status="published_final", published_at=_now(), index=1)
    profile = _make_podcast_profile(db_session, collection, lmp)
    db_session.flush()
    action = ensure_episode_download(db_session, profile, episode)
    db_session.get(EpisodeMediaDownload, action.media_download_id).file_path = "/definitely/not/present/ep.m4a"
    db_session.commit()

    delete_unavailable_media_download(db_session, action.media_download_id)
    db_session.commit()

    created = Mock(return_value=SimpleNamespace(id="op-1"))
    monkeypatch.setattr(service, "create_media_download_operation", created)
    monkeypatch.setattr(service, "dispatch_queued_media_download_operations", Mock(return_value=0))

    asyncio.run(service.run_download_profile_worker(db_session, resource_id=episode.id, resource_type="episode"))

    created.assert_not_called()
    assert db_session.query(EpisodeMediaDownload).filter_by(media_item_id=episode.id).count() == 0


def test_run_worker_no_enabled_profiles_still_reconciles_manual_download_waits(db_session, monkeypatch):
    from task_manager.tasks.workers.download_profile_worker import service

    created = Mock()
    dispatched = Mock()
    monkeypatch.setattr(service, "create_media_download_operation", created)
    monkeypatch.setattr(service, "dispatch_queued_media_download_operations", dispatched)

    asyncio.run(service.run_download_profile_worker(db_session, resource_id=0, resource_type="download_profile"))

    created.assert_not_called()
    dispatched.assert_called_once()


def _large_show(db_session, count):
    collection = _make_collection(db_session)
    season = _make_season(db_session, collection)
    lmp = _make_local_media_profile(db_session)
    now = _now()
    for index in range(1, count + 1):
        _make_episode(
            db_session, collection, season, slug=f"e{index}", ep_id=f"ep.{index}", status="published_final",
            published_at=now - timedelta(hours=index), index=index,
        )
    profile = _make_podcast_profile(db_session, collection, lmp)
    db_session.commit()
    return profile


def test_a_large_show_is_reconciled_in_short_write_transactions(db_session, monkeypatch):
    """One write transaction per batch of episodes, so other writes are never held up for long."""
    from backend.db import core
    from task_manager.scheduler.db import TaskOperation
    from task_manager.tasks.workers.download_profile_worker import service

    _large_show(db_session, 120)
    monkeypatch.setattr(service, "dispatch_queued_media_download_operations", Mock(return_value=0))
    transactions = []
    real = core.run_write_transaction

    def counting(work, **kwargs):
        transactions.append(work)
        return real(work, **kwargs)

    monkeypatch.setattr(service, "run_write_transaction", counting)
    result = asyncio.run(service.run_download_profile_worker(db_session))

    assert db_session.query(TaskOperation).count() == 120
    assert result.data["prepared"] == 120
    # Three batches of at most 50 episodes, the cleanup and the final dispatch.
    assert len(transactions) == 5


def _downloaded_show(db_session, count):
    from backend.db.models import Episode

    profile = _large_show(db_session, count)
    episodes = db_session.query(Episode).order_by(Episode.id).all()
    downloads = [_completed_download(db_session, episode, profile.local_media_profile, profile) for episode in episodes]
    return profile, episodes, downloads


def _reconciled_episodes(db_session, monkeypatch):
    """Run the worker; the episode ids it reconciled one by one."""
    from task_manager.tasks.workers.download_profile_worker import service

    monkeypatch.setattr(service, "dispatch_queued_media_download_operations", Mock(return_value=0))
    real = service._reconcile_episodes
    reconciled = []

    def recording(s, profile_id, version, episode_ids):
        reconciled.extend(episode_ids)
        return real(s, profile_id, version, episode_ids)

    monkeypatch.setattr(service, "_reconcile_episodes", recording)
    asyncio.run(service.run_download_profile_worker(db_session))
    return reconciled


def test_a_pass_over_downloaded_episodes_reconciles_none_of_them(db_session, monkeypatch):
    """Most passes find every file where it belongs, and then they must cost next to nothing."""
    from task_manager.scheduler.db import TaskOperation

    _downloaded_show(db_session, 60)

    assert _reconciled_episodes(db_session, monkeypatch) == []
    assert db_session.query(TaskOperation).count() == 0


def test_a_pass_still_downloads_an_episode_whose_file_is_gone(db_session, monkeypatch):
    from pathlib import Path
    from task_manager.scheduler.db import TaskOperation

    _profile, episodes, downloads = _downloaded_show(db_session, 3)
    Path(downloads[1].file_path).unlink()

    assert _reconciled_episodes(db_session, monkeypatch) == [episodes[1].id]
    operation = db_session.query(TaskOperation).one()
    assert operation.resource_id == downloads[1].id


def test_a_pass_leaves_out_an_episode_whose_download_a_person_deleted(db_session, monkeypatch):
    from backend.db.models import Episode
    from sqlalchemy import event

    profile = _large_show(db_session, 4)
    episodes = db_session.query(Episode).order_by(Episode.id).all()
    episodes[1].set_download_dismissed(profile.local_media_profile_id, True)
    # Dismissed for another Local Media Profile only.
    episodes[2].set_download_dismissed(profile.local_media_profile_id + 1, True)
    db_session.commit()
    expected = sorted(episode.id for episode in episodes if episode is not episodes[1])
    metadata_reads = []
    event.listen(
        db_session.get_bind(), "before_cursor_execute",
        lambda _conn, _cursor, statement, *_args: metadata_reads.append(statement) if "FROM metadata" in statement else None,
    )

    reconciled = _reconciled_episodes(db_session, monkeypatch)

    assert sorted(reconciled) == expected
    # The read before the write transactions asks about all of them at once, not episode by episode.
    assert len(metadata_reads) < len(expected)


def test_a_run_for_one_episode_reads_the_collection_only_when_a_count_weighs_the_others(db_session, monkeypatch):
    """Each new or published episode asks about itself; on a large Collection, many such runs at once
    each reading every episode kept the server busy."""
    from backend.db.models import Episode
    from backend.services import episode_filters
    from task_manager.tasks.workers.download_profile_worker._helpers import get_download_profile_episodes

    profile = _large_show(db_session, 6)
    newest, oldest = (
        db_session.query(Episode).order_by(Episode.published_date.desc()).first(),
        db_session.query(Episode).order_by(Episode.published_date).first(),
    )
    reads = []
    real = episode_filters.collection_episodes
    monkeypatch.setattr(episode_filters, "collection_episodes", lambda s, collection_id: reads.append(collection_id) or real(s, collection_id))

    assert get_download_profile_episodes(db_session, profile, only_episode=oldest) == [oldest]
    assert reads == []

    with_filters(profile, only_types("ep"), published_days(30), latest(2))
    assert get_download_profile_episodes(db_session, profile, only_episode=newest) == [newest]
    assert get_download_profile_episodes(db_session, profile, only_episode=oldest) == []
    assert len(reads) == 2


def test_an_episode_with_a_queued_download_is_not_passed_over(db_session):
    from backend.db.core import run_write_transaction
    from backend.db.models.media_download import EpisodeMediaDownload
    from task_manager.tasks.media_download_operations import create_media_download_operation
    from task_manager.tasks.workers.download_profile_worker._helpers import episodes_with_nothing_to_do

    profile, episodes, downloads = _downloaded_show(db_session, 3)
    queued = downloads[0].id
    run_write_transaction(
        lambda w: create_media_download_operation(w, w.get(EpisodeMediaDownload, queued), source="USER", is_redownload=True)
    )
    db_session.rollback()

    assert episodes_with_nothing_to_do(db_session, profile, episodes) == {episodes[1].id, episodes[2].id}


def test_an_early_download_that_is_not_marked_for_its_final_version_is_not_passed_over(db_session):
    from task_manager.tasks.workers.download_profile_worker._helpers import episodes_with_nothing_to_do

    profile, episodes, downloads = _downloaded_show(db_session, 2)
    profile.download_with_countdown = True
    profile.redownload_final = True
    episodes[0].publish_status = "published_preliminary"
    db_session.commit()

    assert episodes_with_nothing_to_do(db_session, profile, episodes) == {episodes[1].id}

    downloads[0].redownload_when_final = True
    db_session.commit()

    assert episodes_with_nothing_to_do(db_session, profile, episodes) == {episodes[0].id, episodes[1].id}


def test_a_profile_disabled_during_a_run_stops_at_the_next_batch(db_session, monkeypatch):
    from backend.db.models.download_profile import DownloadProfile
    from task_manager.scheduler.db import TaskOperation
    from task_manager.tasks.workers.download_profile_worker import service

    profile = _large_show(db_session, 120)
    monkeypatch.setattr(service, "dispatch_queued_media_download_operations", Mock(return_value=0))
    real = service._reconcile_episodes
    batches = []

    def disable_after_first_batch(s, profile_id, version, episode_ids):
        made = real(s, profile_id, version, episode_ids)
        batches.append(made)
        if len(batches) == 1:
            s.get(DownloadProfile, profile_id).enable_profile = False
        return made

    monkeypatch.setattr(service, "_reconcile_episodes", disable_after_first_batch)
    asyncio.run(service.run_download_profile_worker(db_session, resource_type="download_profile", resource_id=profile.id))

    assert batches == [50, None]
    assert db_session.query(TaskOperation).count() == 50
