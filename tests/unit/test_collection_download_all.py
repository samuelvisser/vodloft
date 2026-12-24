from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from conftest import available_artifact
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


@pytest.fixture
def library(monkeypatch):
    import backend.db.models  # noqa: F401
    import task_manager.scheduler.db  # noqa: F401
    from backend.db import Base
    from backend.db.models import Episode, LocalMediaProfile, Season, Collection
    from backend.types.media_types import MediaType
    from backend.types.collection_types import EpisodeIdentifier

    # No downloads execute during these unit tests; queued operations remain inspectable.
    monkeypatch.setattr(
        "task_manager.tasks.media_download_operations.dispatch_queued_media_download_operations",
        lambda _session: 0,
    )
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        def add_collection(slug: str, collection_type: str):
            collection = Collection(
                source_key="dailywire",
                uuid=f"{slug}-uuid",
                slug=slug,
                title=slug,
                description="",
                sharing_url=f"https://example.test/{slug}",
                membership_level="FREE",
                type=collection_type,
                episode_identifier=(
                    EpisodeIdentifier.SEASONAL.value
                    if collection_type == "series"
                    else EpisodeIdentifier.NUMBERED.value
                ),
                author_name="Host",
                author_slug="host",
            )
            session.add(collection)
            session.flush()
            return collection

        def add_season(collection, index: int):
            season = Season(
                collection=collection,
                index=index,
                slug=f"season-{index}",
                name=f"Season {index}",
            )
            session.add(season)
            session.flush()
            return season

        def add_episode(collection, season, index: int, identifier: str, status: str = "published_final", published_at=None):
            episode = Episode(
                source_key="dailywire",
                uuid=f"{collection.slug}-{index}-uuid",
                type=MediaType.EPISODE.value,
                collection=collection,
                season=season,
                index=index,
                episode_identifier=identifier,
                slug=f"{collection.slug}-episode-{index}",
                title=f"Episode {index}",
                description="",
                duration=60,
                publish_status=status,
                sharing_url=f"https://example.test/{collection.slug}/{index}",
                published_date=published_at if published_at is not None else datetime(2026, 9, 1, tzinfo=timezone.utc),
            )
            session.add(episode)
            session.flush()
            return episode

        def add_profile(name: str, scope: str = "podcast-and-series"):
            profile = LocalMediaProfile(
                slug=name,
                name=name,
                output_template=f"/downloads/{{{{ collection }}}}/{name}/{{{{ episode }}}}.ext",
                preferred_format="format_audio_only",
                collection_scope=scope,
            )
            session.add(profile)
            session.flush()
            return profile

        yield session, add_collection, add_season, add_episode, add_profile
    engine.dispose()


def _dependencies(session, operation_id):
    from task_manager.scheduler.db import TaskOperationDependency

    return list(session.scalars(
        select(TaskOperationDependency)
        .where(TaskOperationDependency.parent_operation_id == operation_id)
        .order_by(TaskOperationDependency.id)
    ))


def _request(profile_id: int, *, seasons=(), types=(), days=0, count=0, starting_from=None):
    from backend.api.models.collection import CollectionDownloadAllAPIRequest

    return CollectionDownloadAllAPIRequest(
        local_media_profile_id=profile_id,
        season_ids=list(seasons),
        episode_types=list(types),
        download_days_in_past=days,
        download_episode_count=count,
        download_starting_from=starting_from,
    )


def test_podcast_download_all_uses_episode_types_and_skips_downloaded_files(library):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.media_types import MediaType
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.types import OperationSource

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    normal = add_episode(collection, season, 1, "ep.1")
    extra = add_episode(collection, season, 2, "ep-extra.other.1.1")
    add_episode(collection, season, 3, "aux.1")
    add_episode(collection, season, 4, "ep.4", status="scheduled")
    profile = add_profile("audio")
    already_downloaded = EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=normal.id,
        local_media_profile_id=profile.id,
        **available_artifact(),
        file_path="/downloads/podcast/existing.mp3",
    )
    session.add(already_downloaded)
    session.flush()

    result = request_collection_download_all(
        session, collection.slug, _request(profile.id, types=["ep", "ep-extra"]),
    )

    parent = session.get(TaskOperation, result["operation_id"])
    dependencies = _dependencies(session, result["operation_id"])
    assert result["queued"] is True
    assert result["episodes_queued"] == 1
    assert parent.kind == "collection.download_all"
    assert parent.context["local_media_profile_id"] == profile.id
    assert len(dependencies) == 1
    child = dependencies[0].child_operation
    assert child.kind == "media.download"
    assert child.source == OperationSource.SYSTEM.value
    assert child.context["is_redownload"] is False
    assert child.context["prepare_existing_artifact"] is False
    download = session.get(EpisodeMediaDownload, child.resource_id)
    assert download.media_item_id == extra.id
    assert download.local_media_profile_id == profile.id
    assert already_downloaded.artifact_status == "available"


def test_series_download_all_selects_seasons_independently_of_current_page(library):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from backend.db.models.media_download import EpisodeMediaDownload

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("series", "series")
    first = add_season(collection, 1)
    second = add_season(collection, 2)
    add_episode(collection, first, 1, "ep.S01E01")
    add_episode(collection, second, 2, "ep.S02E01")
    selected_episode = add_episode(collection, second, 3, "ep-extra.other.S02E01.1")
    profile = add_profile("video", "series")

    result = request_collection_download_all(
        session, collection.slug, _request(profile.id, seasons=[second.id], types=["ep-extra"]),
    )
    dependencies = _dependencies(session, result["operation_id"])

    assert result["episodes_queued"] == 1
    assert len(dependencies) == 1
    download = session.get(EpisodeMediaDownload, dependencies[0].child_operation.resource_id)
    assert download.media_item_id == selected_episode.id


def test_download_all_does_not_restart_existing_active_download(library):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from task_manager.scheduler.types import OperationDependencyCancelPolicy

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    add_episode(collection, season, 1, "ep.1")
    profile = add_profile("audio")

    first = request_collection_download_all(session, collection.slug, _request(profile.id, types=["ep"]))
    second = request_collection_download_all(session, collection.slug, _request(profile.id, types=["ep"]))
    first_dependency = _dependencies(session, first["operation_id"])[0]
    second_dependency = _dependencies(session, second["operation_id"])[0]

    assert second["episodes_queued"] == 1
    assert first_dependency.child_operation_id == second_dependency.child_operation_id
    assert second_dependency.cancel_policy == OperationDependencyCancelPolicy.DETACH.value


def test_download_all_retries_missing_artifact_without_replacing_other_profiles(library):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.media_types import MediaType

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    episode = add_episode(collection, season, 1, "ep.1")
    selected_profile = add_profile("selected")
    unrelated_profile = add_profile("unrelated")
    missing = EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=episode.id,
        local_media_profile_id=selected_profile.id,
        artifact_status="missing",
        file_path="/downloads/podcast/missing.mp3",
    )
    unaffected = EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=episode.id,
        local_media_profile_id=unrelated_profile.id,
        **available_artifact(),
        file_path="/downloads/podcast/unrelated.mp3",
    )
    session.add_all([missing, unaffected])
    session.flush()

    result = request_collection_download_all(
        session, collection.slug, _request(selected_profile.id, types=["ep"]),
    )

    dependencies = _dependencies(session, result["operation_id"])
    assert result["episodes_queued"] == 1
    assert dependencies[0].child_operation.resource_id == missing.id
    assert dependencies[0].child_operation.context["is_redownload"] is True
    assert dependencies[0].child_operation.context["prepare_existing_artifact"] is True
    assert missing.artifact_status == "missing"
    assert unaffected.artifact_status == "available"


def test_download_all_is_noop_when_selected_episodes_are_downloaded(library):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.media_types import MediaType

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    episode = add_episode(collection, season, 1, "ep.1")
    profile = add_profile("audio")
    session.add(EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=episode.id,
        local_media_profile_id=profile.id,
        **available_artifact(),
        file_path="/downloads/podcast/ep1.mp3",
    ))
    session.flush()

    result = request_collection_download_all(session, collection.slug, _request(profile.id, types=["ep"]))
    assert result["queued"] is False
    assert result["episodes_queued"] == 0
    assert _dependencies(session, result["operation_id"]) == []


def test_download_all_requires_one_profile_and_rejects_invalid_filters(library):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from backend.api.models.collection import CollectionDownloadAllAPIRequest

    session, add_collection, add_season, add_episode, add_profile = library
    podcast = add_collection("podcast", "podcast")
    season = add_season(podcast, 1)
    add_episode(podcast, season, 1, "ep.1")
    series = add_collection("series", "series")
    series_season = add_season(series, 1)
    add_episode(series, series_season, 1, "ep.S01E01")
    incompatible_profile = add_profile("podcast-only", "podcast")
    profile = add_profile("any")

    for data in ({"episodeTypes": ["ep"]}, {"localMediaProfileId": None, "episodeTypes": ["ep"]}):
        with pytest.raises(ValidationError):
            CollectionDownloadAllAPIRequest.model_validate(data)

    # Episode types are the Source's tag keys, so only their shape is checked here.
    with pytest.raises(ValidationError):
        _request(profile.id, types=["Not a tag"])

    requests = (
        (podcast.slug, _request(profile.id)),
        (podcast.slug, _request(profile.id, seasons=[season.id], types=["ep"])),
        (series.slug, _request(profile.id)),
        (series.slug, _request(profile.id, seasons=[series_season.id])),
        (series.slug, _request(profile.id, seasons=[season.id], types=["ep"])),
        (series.slug, _request(profile.id, seasons=[series_season.id], types=["ep"], days=5)),
        (series.slug, _request(incompatible_profile.id, seasons=[series_season.id], types=["ep"])),
    )
    for slug, body in requests:
        with pytest.raises(HTTPException) as exc:
            request_collection_download_all(session, slug, body)
        assert exc.value.status_code == 422


def test_podcast_download_all_latest_count_applies_before_skipping_downloaded(library):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.media_types import MediaType

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    first = add_episode(collection, season, 1, "ep.1", published_at=datetime(2026, 9, 1, tzinfo=timezone.utc))
    middle = add_episode(collection, season, 2, "ep.2", published_at=datetime(2026, 9, 2, tzinfo=timezone.utc))
    newest = add_episode(collection, season, 3, "ep.3", published_at=datetime(2026, 9, 3, tzinfo=timezone.utc))
    profile = add_profile("audio")
    session.add(EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=newest.id,
        local_media_profile_id=profile.id,
        **available_artifact(),
        file_path="/downloads/podcast/newest.mp3",
    ))
    session.flush()

    result = request_collection_download_all(
        session, collection.slug, _request(profile.id, types=["ep"], count=2),
    )
    dependencies = _dependencies(session, result["operation_id"])
    assert result["episodes_queued"] == 1
    download = session.get(EpisodeMediaDownload, dependencies[0].child_operation.resource_id)
    assert download.media_item_id == middle.id
    assert download.media_item_id != first.id


def test_podcast_download_all_rolling_days_and_fixed_start_date(library):
    from datetime import date

    from backend.api.endpoints.collections.service import request_collection_download_all
    from backend.db.models.media_download import EpisodeMediaDownload

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    old = add_episode(
        collection, season, 1, "ep.1",
        published_at=datetime.now(timezone.utc) - timedelta(days=30),
    )
    recent = add_episode(
        collection, season, 2, "ep.2",
        published_at=datetime.now(timezone.utc) - timedelta(days=2),
    )
    profile = add_profile("recent")

    result = request_collection_download_all(
        session, collection.slug, _request(profile.id, types=["ep"], days=7),
    )
    dependencies = _dependencies(session, result["operation_id"])
    assert result["episodes_queued"] == 1
    assert session.get(EpisodeMediaDownload, dependencies[0].child_operation.resource_id).media_item_id == recent.id

    # Local-midnight comparison uses VODLoft's configured timezone, like Download Profiles.
    profile2 = add_profile("fixed-start")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=10)).date()
    result = request_collection_download_all(
        session, collection.slug, _request(profile2.id, types=["ep"], starting_from=date.fromisoformat(cutoff.isoformat())),
    )
    dependencies = _dependencies(session, result["operation_id"])
    assert result["episodes_queued"] == 1
    assert session.get(EpisodeMediaDownload, dependencies[0].child_operation.resource_id).media_item_id == recent.id
    assert old.id != recent.id


def test_collection_download_all_countdown_wait_transitions_to_post_publication_delay(library, monkeypatch):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from task_manager.scheduler.operations import operation_admission_wait_state
    from task_manager.scheduler.types import OperationStatus
    from task_manager.tasks import media_download_operations

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    episode = add_episode(collection, season, 1, "ep.1", status="published_preliminary")
    profile = add_profile("audio")
    monkeypatch.setattr(
        media_download_operations,
        "episode_download_delay_ready_at",
        lambda _episode: datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    monkeypatch.setattr(
        media_download_operations,
        "_schedule_delayed_media_download_dispatch",
        lambda *_args, **_kwargs: None,
    )

    result = request_collection_download_all(session, collection.slug, _request(profile.id, types=["ep"]))
    child = _dependencies(session, result["operation_id"])[0].child_operation
    assert child.status == OperationStatus.WAITING.value
    assert operation_admission_wait_state(child)["reason"] == "publication_countdown"
    assert not child.targets[0].run_links
    # Countdown-enabled Download Profiles are not allowed to override this wait.
    media_download_operations.set_media_download_operation_not_before(
        session, child.resource_id, None,
    )
    assert operation_admission_wait_state(child)["reason"] == "publication_countdown"

    # The normal pending-episode monitor updates this status; the queue then
    # recalculates the safety deadline using the existing episode timing helper.
    episode.publish_status = "published_final"
    session.flush()
    media_download_operations._refresh_waiting_media_download_operations(session, None)
    assert child.status == OperationStatus.WAITING.value
    wait = operation_admission_wait_state(child)
    assert wait["reason"] == "publication_delay"
    assert wait["until"] > datetime.now(timezone.utc).timestamp()
    assert not child.targets[0].run_links


def test_collection_download_all_countdown_without_safety_delay_becomes_queued(library, monkeypatch):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from task_manager.scheduler.operations import operation_admission_wait_state
    from task_manager.scheduler.types import OperationStatus
    from task_manager.tasks import media_download_operations

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("series", "series")
    season = add_season(collection, 1)
    episode = add_episode(collection, season, 1, "ep.S01E01", status="published_preliminary")
    profile = add_profile("series", "series")
    monkeypatch.setattr(media_download_operations, "episode_download_delay_ready_at", lambda _episode: None)

    result = request_collection_download_all(
        session, collection.slug, _request(profile.id, seasons=[season.id], types=["ep"]),
    )
    child = _dependencies(session, result["operation_id"])[0].child_operation
    assert child.status == OperationStatus.WAITING.value
    episode.publish_status = "published_final"
    session.flush()
    media_download_operations._refresh_waiting_media_download_operations(session, None)
    assert child.status == OperationStatus.QUEUED.value
    assert operation_admission_wait_state(child) is None


def test_collection_download_all_final_episodes_respect_safety_delay(library, monkeypatch):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from task_manager.scheduler.operations import operation_admission_wait_state
    from task_manager.scheduler.types import OperationStatus
    from task_manager.tasks import media_download_operations

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("series", "series")
    season = add_season(collection, 1)
    add_episode(collection, season, 1, "ep.S01E01")
    profile = add_profile("series", "series")
    monkeypatch.setattr(
        media_download_operations,
        "episode_download_delay_ready_at",
        lambda _episode: datetime.now(timezone.utc) + timedelta(minutes=15),
    )

    result = request_collection_download_all(
        session, collection.slug, _request(profile.id, seasons=[season.id], types=["ep"]),
    )
    child = _dependencies(session, result["operation_id"])[0].child_operation
    assert child.status == OperationStatus.WAITING.value
    assert operation_admission_wait_state(child)["reason"] == "publication_delay"
    assert not child.targets[0].run_links


def test_collection_download_all_rejects_conflicting_podcast_limits(library):
    from datetime import date

    session, _add_collection, _add_season, _add_episode, add_profile = library
    profile = add_profile("audio")

    with pytest.raises(ValidationError):
        _request(profile.id, types=["ep"], days=10, count=5)
    with pytest.raises(ValidationError):
        _request(profile.id, types=["ep"], count=5, starting_from=date(2026, 9, 1))
    with pytest.raises(ValidationError):
        _request(profile.id, types=["ep"], days=-1)


def test_bulk_final_download_does_not_trigger_redundant_countdown_replacement(library):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.media_types import MediaType
    from task_manager.tasks.media_download_operations import queue_episode_redownload_if_ready

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    episode = add_episode(collection, season, 1, "ep.1")
    profile = add_profile("audio")
    download = EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=episode.id,
        local_media_profile_id=profile.id,
        **available_artifact(),
        file_path="/downloads/podcast/final.mp3",
        downloaded_publish_status="published_final",
        redownload_when_final=True,
    )
    session.add(download)
    session.flush()

    assert queue_episode_redownload_if_ready(session, download.id) is False
    assert download.redownload_when_final is False


def test_bulk_download_does_not_rearm_countdown_after_explicit_download_now(library):
    from backend.api.endpoints.collections.service import request_collection_download_all
    from backend.db.models.media_download import EpisodeMediaDownload
    from task_manager.scheduler.operations import operation_admission_wait_state
    from task_manager.scheduler.types import OperationSource, OperationStatus
    from task_manager.tasks.media_download_operations import create_media_download_operation

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    add_episode(collection, season, 1, "ep.1", status="published_preliminary")
    profile = add_profile("audio")
    first = request_collection_download_all(session, collection.slug, _request(profile.id, types=["ep"]))
    first_child = _dependencies(session, first["operation_id"])[0].child_operation
    download = session.get(EpisodeMediaDownload, first_child.resource_id)
    assert first_child.status == OperationStatus.WAITING.value

    explicit = create_media_download_operation(session, download, source=OperationSource.UI.value)
    assert explicit.id == first_child.id
    assert explicit.context["publication_delay_bypassed"] is True
    assert operation_admission_wait_state(explicit) is None

    another = request_collection_download_all(session, collection.slug, _request(profile.id, types=["ep"]))
    child = _dependencies(session, another["operation_id"])[0].child_operation
    assert child.id == explicit.id
    assert child.status == OperationStatus.QUEUED.value
    assert operation_admission_wait_state(child) is None


def test_download_all_skips_media_that_cannot_be_downloaded(library, monkeypatch):
    from backend.api.endpoints.collections import service
    from backend.db.models.media_download import EpisodeMediaDownload
    from task_manager.scheduler.db import TaskOperation

    session, add_collection, add_season, add_episode, add_profile = library
    collection = add_collection("podcast", "podcast")
    season = add_season(collection, 1)
    wanted = add_episode(collection, season, 1, "ep.1")
    add_episode(collection, season, 2, "ep.2").drm_protected = True
    add_episode(collection, season, 3, "ep.3").removed_from_source = True
    members_only = add_episode(collection, season, 4, "ep.4")
    members_only.access, members_only.access_refused_at = "members", datetime.now(timezone.utc)
    profile = add_profile("audio")
    session.flush()

    result = service.request_collection_download_all(session, collection.slug, _request(profile.id, types=["ep"]))

    assert result["episodes_queued"] == 1
    child = _dependencies(session, result["operation_id"])[0].child_operation
    assert session.get(EpisodeMediaDownload, child.resource_id).media_item_id == wanted.id
    assert session.get(TaskOperation, result["operation_id"]).kind == "collection.download_all"
