from __future__ import annotations

from profile_filters import filter_rows, line

from conftest import available_artifact, use_database
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session


def _session() -> tuple[Session, object]:
    import backend.db.models  # noqa: F401
    import task_manager.scheduler.db  # noqa: F401
    from backend.db import Base

    engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    use_database(engine)
    return Session(engine), engine


def _library(session: Session, tmp_path: Path):
    from backend.db.models import (
        Episode,
        LocalMediaProfile,
        DownloadProfile,
        Season,
        Collection,
    )
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import EpIdType, MediaDownloadArtifactStatus
    from backend.types.media_types import MediaType
    from backend.types.collection_types import EpisodeIdentifier, CollectionType

    collection = Collection(
        source_key="dailywire",
        uuid="collection-uuid",
        slug="test-collection",
        title="Test Show",
        description=None,
        sharing_url="https://example.test/collection",
        membership_level="FREE",
        type=CollectionType.PODCAST.value,
        episode_identifier=EpisodeIdentifier.NUMBERED.value,
        author_name="Host",
        author_slug="host",
    )
    season = Season(collection=collection, index=1, slug="season-1", name="Season 1")
    episode = Episode(
        source_key="dailywire",
        uuid="episode-uuid",
        type=MediaType.EPISODE.value,
        collection=collection,
        season=season,
        index=1,
        episode_identifier="ep.1",
        slug="episode-1",
        title="Episode 1",
        description=None,
        duration=60,
        publish_status="published_final",
        sharing_url="https://example.test/episode-1",
        published_date=datetime(2026, 9, 1, 12, 0, 0, tzinfo=timezone.utc),
    )
    audio_profile = LocalMediaProfile(
        slug="audio",
        name="Audio",
        output_template="/downloads/{{ collection }}/{{ episode }}.ext",
        preferred_format="format_audio_only",
    )
    video_profile = LocalMediaProfile(
        slug="video",
        name="Video",
        output_template="/downloads/{{ collection }}/video/{{ episode }}.ext",
        preferred_format="format_1080p",
    )
    unused_profile = LocalMediaProfile(
        slug="unused",
        name="Unused",
        output_template="/downloads/{{ collection }}/unused/{{ episode }}.ext",
        preferred_format="format_720p",
    )
    session.add_all([collection, season, episode, audio_profile, video_profile, unused_profile])
    session.flush()

    def add_download_profile(local_media_profile):
        profile = DownloadProfile(
            collection_id=collection.id,
            local_media_profile_id=local_media_profile.id,
            enable_profile=True,
            filters=filter_rows(line("only", "types", episode_types=[EpIdType.EP.value])),
            download_with_countdown=False,
            redownload_final=False,
            delete_older_episodes=False,
        )
        session.add(profile)
        session.flush()
        return profile

    audio_download_profile = add_download_profile(audio_profile)
    video_download_profile = add_download_profile(video_profile)
    unused_download_profile = add_download_profile(unused_profile)

    audio_path = tmp_path / "old" / "episode-1.m4a"
    video_path = tmp_path / "old" / "episode-1.mp4"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio")
    video_path.write_bytes(b"video")

    audio_download = EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=episode.id,
        local_media_profile_id=audio_profile.id,
        download_profile_id=audio_download_profile.id,
        **available_artifact(),
        file_path=str(audio_path),
        downloaded_bytes=5,
        format_downloaded="audio",
        downloaded_at=datetime(2026, 9, 2, 12, 0, 0, tzinfo=timezone.utc),
        downloaded_publish_status="published_final",
    )
    video_download = EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=episode.id,
        local_media_profile_id=video_profile.id,
        download_profile_id=video_download_profile.id,
        **available_artifact(),
        file_path=str(video_path),
        downloaded_bytes=5,
        format_downloaded="video",
        downloaded_at=datetime(2026, 9, 2, 12, 0, 0, tzinfo=timezone.utc),
        downloaded_publish_status="published_final",
    )
    session.add_all([audio_download, video_download])
    session.commit()
    return (
        collection,
        audio_profile,
        unused_profile,
        (audio_download_profile, video_download_profile, unused_download_profile),
        audio_download,
        video_download,
        audio_path,
        video_path,
    )


def test_collection_delete_downloads_request_disables_profiles_before_worker_dispatch(tmp_path):
    from backend.api.endpoints.collections import service
    from backend.db.models import DownloadProfile
    from task_manager.scheduler.db import TaskOperationTarget

    session, engine = _session()
    try:
        (
            collection,
            audio_profile,
            unused_profile,
            download_profiles,
            _audio_download,
            _video_download,
            _audio_path,
            _video_path,
        ) = _library(session, tmp_path)
        audio_download_profile, video_download_profile, unused_download_profile = download_profiles

        result = service.request_collection_download_delete(session, collection.slug, None)
        assert result["queued"] is True
        assert result["local_media_profiles_queued"] == 2
        assert result["download_profiles_disabled"] == 2
        UUID(str(result["operation_id"]))

        all_target = session.query(TaskOperationTarget).filter_by(
            operation_id=result["operation_id"]
        ).one()
        assert all_target.task_key == "delete_collection_downloads_worker"
        assert all_target.task_kwargs == {
            "local_media_profile_id": None,
            "download_profiles_disabled": 2,
        }

        assert session.get(DownloadProfile, audio_download_profile.id).enable_profile is False
        assert session.get(DownloadProfile, video_download_profile.id).enable_profile is False
        assert session.get(DownloadProfile, unused_download_profile.id).enable_profile is True

        # The request has not been committed in this service-level test. Roll it
        # back so the scoped case starts from the original enabled state.
        session.rollback()

        selected = service.request_collection_download_delete(
            session,
            collection.slug,
            audio_profile.id,
        )
        assert selected["local_media_profiles_queued"] == 1
        assert selected["download_profiles_disabled"] == 1
        selected_target = session.query(TaskOperationTarget).filter_by(
            operation_id=selected["operation_id"]
        ).one()
        assert selected_target.task_kwargs == {
            "local_media_profile_id": audio_profile.id,
            "download_profiles_disabled": 1,
        }
        assert session.get(DownloadProfile, audio_download_profile.id).enable_profile is False
        assert session.get(DownloadProfile, video_download_profile.id).enable_profile is True
        assert session.get(DownloadProfile, unused_download_profile.id).enable_profile is True

        session.rollback()
        with pytest.raises(HTTPException) as exc:
            service.request_collection_download_delete(
                session,
                collection.slug,
                unused_profile.id,
            )
        assert exc.value.status_code == 422
    finally:
        session.close()
        engine.dispose()


def test_delete_collection_downloads_worker_disables_only_profiles_in_selected_scope_and_leaves_deleted_rows_retryable(tmp_path):
    from backend.db.models import DownloadProfile
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from task_manager.tasks.workers.delete_collection_downloads_worker.service import (
        run_delete_collection_downloads_worker,
    )

    session, engine = _session()
    try:
        (
            collection,
            audio_profile,
            _unused_profile,
            download_profiles,
            audio_download,
            video_download,
            audio_path,
            video_path,
        ) = _library(session, tmp_path)

        # A previous per-download cancellation must not survive this collection-level
        # deletion. Re-enabling its Download Profile should be enough to arm it.
        audio_download.automatic_retry_suppressed = True
        session.commit()

        result = run_delete_collection_downloads_worker(
            session,
            collection_id=collection.id,
            local_media_profile_id=audio_profile.id,
        )

        assert result["episode_files"] == 1
        assert result["local_media_profiles"] == 1
        assert result["download_profiles_disabled"] == 1
        assert not audio_path.exists()
        assert video_path.exists()

        session.expire_all()
        deleted = session.get(EpisodeMediaDownload, audio_download.id)
        untouched = session.get(EpisodeMediaDownload, video_download.id)
        assert deleted is not None
        assert deleted.artifact_status == MediaDownloadArtifactStatus.ABSENT.value
        assert deleted.automatic_retry_suppressed is False
        assert deleted.downloaded_bytes is None
        assert deleted.format_downloaded is None
        assert deleted.downloaded_at is None
        assert deleted.downloaded_publish_status is None
        assert untouched is not None
        assert untouched.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value

        audio_download_profile, video_download_profile, unused_download_profile = download_profiles
        audio_profile_state = session.get(DownloadProfile, audio_download_profile.id)
        video_profile_state = session.get(DownloadProfile, video_download_profile.id)
        unused_profile_state = session.get(DownloadProfile, unused_download_profile.id)
        assert audio_profile_state is not None and audio_profile_state.enable_profile is False
        assert video_profile_state is not None and video_profile_state.enable_profile is True
        assert unused_profile_state is not None and unused_profile_state.enable_profile is True
    finally:
        session.close()
        engine.dispose()


def test_delete_collection_downloads_worker_all_scope_disables_only_profiles_with_deleted_downloads(tmp_path):
    from backend.db.models import DownloadProfile
    from task_manager.tasks.workers.delete_collection_downloads_worker.service import (
        run_delete_collection_downloads_worker,
    )

    session, engine = _session()
    try:
        (
            collection,
            _audio_profile,
            _unused_profile,
            download_profiles,
            _audio_download,
            _video_download,
            audio_path,
            video_path,
        ) = _library(session, tmp_path)

        result = run_delete_collection_downloads_worker(session, collection_id=collection.id)

        assert result["episode_files"] == 2
        assert result["local_media_profiles"] == 2
        assert result["download_profiles_disabled"] == 2
        assert not audio_path.exists()
        assert not video_path.exists()

        session.expire_all()
        audio_download_profile, video_download_profile, unused_download_profile = download_profiles
        audio_profile_state = session.get(DownloadProfile, audio_download_profile.id)
        video_profile_state = session.get(DownloadProfile, video_download_profile.id)
        unused_profile_state = session.get(DownloadProfile, unused_download_profile.id)
        assert audio_profile_state is not None and audio_profile_state.enable_profile is False
        assert video_profile_state is not None and video_profile_state.enable_profile is False
        assert unused_profile_state is not None and unused_profile_state.enable_profile is True
    finally:
        session.close()
        engine.dispose()


def _refuse_to_delete(monkeypatch, refused: Path) -> None:
    unlink = Path.unlink

    def guarded(path, *args, **kwargs):
        if path == refused:
            raise PermissionError(13, "Permission denied", str(path))
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", guarded)


def _refused_on_home(session) -> list[str]:
    from backend.db.models import AttentionState
    from backend.types.happenings import Happening

    return [
        path for state in session.query(AttentionState).filter_by(kind=Happening.DOWNLOADS_NOT_OURS.value)
        for path in [file["path"] for file in state.data["files"]]
    ]


def test_a_download_whose_file_cannot_be_deleted_stays_and_home_says_so(tmp_path, monkeypatch):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.services.download_actions import delete_media_download_artifact_action
    from backend.services.download_ownership import FilesRefusedError
    from task_manager.tasks.workers.delete_collection_downloads_worker.service import (
        run_delete_collection_downloads_worker,
    )

    session, engine = _session()
    try:
        collection, *_, audio_download, video_download, audio_path, video_path = _library(session, tmp_path)
        audio_id, video_id = audio_download.id, video_download.id
        _refuse_to_delete(monkeypatch, audio_path)

        result = run_delete_collection_downloads_worker(session, collection_id=collection.id)

        assert (result["episode_files"], result["files_refused"]) == (1, 1)
        assert audio_path.exists() and not video_path.exists()
        session.expire_all()
        assert session.get(EpisodeMediaDownload, audio_id).artifact_status == "available"
        assert session.get(EpisodeMediaDownload, video_id).artifact_status == "absent"
        assert _refused_on_home(session) == [str(audio_path)]

        session.rollback()
        with pytest.raises(FilesRefusedError, match="no permission to delete"):
            delete_media_download_artifact_action(audio_id)
        session.expire_all()
        assert session.get(EpisodeMediaDownload, audio_id).artifact_status == "available"
    finally:
        session.close()
        engine.dispose()


def test_an_episode_that_left_stays_while_its_file_cannot_be_deleted(tmp_path, monkeypatch):
    from backend.db.models import Episode
    from task_manager.tasks.workers.remove_left_episodes import service as worker

    session, engine = _session()
    try:
        collection, *_, audio_path, _video_path = _library(session, tmp_path)
        episode_id = session.query(Episode).one().id
        monkeypatch.setattr(worker, "leaving_outside", lambda s, _collection: s.query(Episode).all())
        monkeypatch.setattr(worker, "held_back", lambda _episode: False)
        _refuse_to_delete(monkeypatch, audio_path)

        assert worker.run_remove_left_episodes(session, collection_id=collection.id) == 0
        session.expire_all()
        assert session.get(Episode, episode_id) is not None
        assert audio_path.exists() and _refused_on_home(session) == [str(audio_path)]
    finally:
        session.close()
        engine.dispose()


def test_a_collection_is_not_deleted_with_files_vodloft_may_not_delete(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from backend.api.endpoints.collections import router
    from backend.db.models import Collection
    from backend.services import download_ownership

    session, engine = _session()
    try:
        collection, *_, audio_path, video_path = _library(session, tmp_path)
        slug = collection.slug
        session.rollback()
        monkeypatch.setattr(download_ownership, "can_change", lambda path: path != audio_path)
        with pytest.raises(download_ownership.FilesRefusedError) as exc:
            router.collection_delete(slug, delete_files=True, access=SimpleNamespace(delete_files=True))
        assert str(audio_path) in str(exc.value)
        assert session.query(Collection).count() == 1
        assert audio_path.exists() and video_path.exists()
    finally:
        session.close()
        engine.dispose()


def test_delete_collection_downloads_worker_is_not_automatically_retried():
    from task_manager.tasks.workers.delete_collection_downloads_worker import (
        delete_collection_downloads_worker,
    )

    assert delete_collection_downloads_worker._task_meta.default_max_retries == 0


def test_bulk_delete_latest_download_limit_freezes_exact_download_ids(tmp_path, monkeypatch):
    from datetime import timedelta, timezone

    from backend.api.endpoints.collections import service
    monkeypatch.setattr(service, "queue_operation_target_dispatch", lambda *_args, **_kwargs: None)
    from backend.db.models import DownloadProfile, Episode, Season
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from backend.types.media_types import MediaType
    from task_manager.scheduler.db import TaskOperationTarget
    from task_manager.tasks.workers.delete_collection_downloads_worker.service import (
        run_delete_collection_downloads_worker,
    )

    session, engine = _session()
    try:
        (
            collection,
            audio_profile,
            _unused_profile,
            _profiles,
            original_audio,
            original_video,
            audio_path,
            video_path,
        ) = _library(session, tmp_path)
        original_episode = session.get(Episode, original_audio.media_item_id)
        original_episode.published_date = datetime.now(timezone.utc) - timedelta(days=90)
        season = session.query(Season).filter_by(collection_id=collection.id).one()

        def episode(index, days_ago, name, *, with_download=True):
            media = Episode(
                source_key="dailywire",
                uuid=f"retention-{index}",
                type=MediaType.EPISODE.value,
                collection=collection,
                season=season,
                index=index,
                episode_identifier=f"ep.{index}",
                slug=f"retention-{index}",
                title=f"Retention {index}",
                description=None,
                duration=60,
                publish_status="published_final",
                sharing_url=f"https://example.test/retention-{index}",
                published_date=datetime.now(timezone.utc) - timedelta(days=days_ago),
            )
            session.add(media)
            session.flush()
            if not with_download:
                return media, None, None
            path = tmp_path / name
            path.write_bytes(b"downloaded")
            download = EpisodeMediaDownload(
                type=MediaType.EPISODE.value,
                media_item_id=media.id,
                local_media_profile_id=audio_profile.id,
                download_profile_id=original_audio.download_profile_id,
                **available_artifact(path),
                file_path=str(path),
                downloaded_bytes=10,
            )
            session.add(download)
            session.flush()
            return media, download, path

        _, middle_download, middle_path = episode(2, 30, "middle.m4a")
        _, recent_download, recent_path = episode(3, 2, "recent.m4a")
        # An episode with no download must not consume a retention slot.
        episode(4, 0, "newest", with_download=False)

        result = service.request_collection_download_delete(
            session,
            collection.slug,
            None,
            delete_older_than="latest_downloads",
            delete_older_than_latest_downloads=2,
        )
        target = session.query(TaskOperationTarget).filter_by(
            operation_id=result["operation_id"],
        ).one()
        selected_ids = target.task_kwargs["selected_media_download_ids"]
        assert set(selected_ids) == {
            original_audio.id,
            original_video.id,
        }
        assert middle_download.id not in selected_ids
        assert recent_download.id not in selected_ids
        # A partial delete leaves Download Profiles on: the user may want the
        # deleted episodes downloaded again.
        assert result["download_profiles_disabled"] == 0
        assert all(profile.enable_profile for profile in session.query(DownloadProfile))

        # A newly indexed older download must not expand a queued delete's scope.
        _, later_download, later_path = episode(5, 120, "later-added.m4a")
        session.commit()
        work = run_delete_collection_downloads_worker(
            session,
            collection_id=collection.id,
            selected_media_download_ids=selected_ids,
            download_profiles_disabled=result["download_profiles_disabled"],
        )
        assert work["episode_files"] == 2
        assert work["download_profiles_disabled"] == 0
        assert all(profile.enable_profile for profile in session.query(DownloadProfile))
        assert not audio_path.exists()
        assert not video_path.exists()
        assert middle_path.exists()
        assert recent_path.exists()
        assert later_path.exists()
        session.expire_all()
        assert session.get(EpisodeMediaDownload, recent_download.id).artifact_status == "available"
        assert session.get(EpisodeMediaDownload, later_download.id).artifact_status == "available"
    finally:
        session.close()
        engine.dispose()



def test_latest_five_downloads_are_kept_despite_ten_newer_undownloaded_episodes(tmp_path, monkeypatch):
    from datetime import timedelta, timezone

    from backend.api.endpoints.collections import service
    from backend.db.models import DownloadProfile, Episode, Season
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from backend.types.media_types import MediaType
    from task_manager.scheduler.db import TaskOperationTarget

    monkeypatch.setattr(service, "queue_operation_target_dispatch", lambda *_args, **_kwargs: None)
    session, engine = _session()
    try:
        (
            collection,
            audio_profile,
            _unused_profile,
            profiles,
            original_audio,
            original_video,
            audio_path,
            video_path,
        ) = _library(session, tmp_path)
        original = session.get(Episode, original_audio.media_item_id)
        original.published_date = datetime.now(timezone.utc) - timedelta(days=90)
        season = session.query(Season).filter_by(collection_id=collection.id).one()
        other_downloads = []
        # Only three of the next thirteen episodes have actual files. The
        # ten others include a MISSING record and an ABSENT (never downloaded)
        # record, neither of which may consume a retention slot.
        for index in range(2, 15):
            episode = Episode(
                source_key="dailywire",
                uuid=f"latest-download-{index}",
                type=MediaType.EPISODE.value,
                collection=collection,
                season=season,
                index=index,
                episode_identifier=f"ep.{index}",
                slug=f"latest-download-{index}",
                title=f"Episode {index}",
                description="",
                duration=60,
                publish_status="published_final",
                sharing_url=f"https://example.test/latest-download-{index}",
                published_date=datetime.now(timezone.utc) - timedelta(days=30-index),
            )
            session.add(episode)
            session.flush()
            if index not in (2, 5, 8, 13, 14):
                continue
            path = tmp_path / f"latest-{index}.m4a"
            if index not in (13, 14):
                path.write_bytes(b"media")
            download = EpisodeMediaDownload(
                type=MediaType.EPISODE.value,
                media_item_id=episode.id,
                local_media_profile_id=audio_profile.id,
                **(
                    {"artifact_status": MediaDownloadArtifactStatus.ABSENT.value} if index == 14
                    else {"artifact_status": MediaDownloadArtifactStatus.MISSING.value} if index == 13
                    else available_artifact(path)
                ),
                file_path=str(path),
            )
            session.add(download)
            session.flush()
            if index not in (13, 14):
                other_downloads.append((download, path))

        result = service.request_collection_download_delete(
            session,
            collection.slug,
            None,
            delete_older_than="latest_downloads",
            delete_older_than_latest_downloads=5,
        )
        target = session.query(TaskOperationTarget).filter_by(
            operation_id=result["operation_id"],
        ).one()
        assert target.task_kwargs["selected_media_download_ids"] == []
        assert result["download_profiles_disabled"] == 0
        assert all(session.get(DownloadProfile, p.id).enable_profile for p in profiles)
        assert audio_path.exists() and video_path.exists()
        assert all(path.exists() for _, path in other_downloads)
    finally:
        session.close()
        engine.dispose()


def test_latest_download_limit_is_scoped_to_selected_local_media_profile(tmp_path, monkeypatch):
    from datetime import timedelta, timezone

    from backend.api.endpoints.collections import service
    from backend.db.models import Episode, Season
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from backend.types.media_types import MediaType
    from task_manager.scheduler.db import TaskOperationTarget

    monkeypatch.setattr(service, "queue_operation_target_dispatch", lambda *_args, **_kwargs: None)
    session, engine = _session()
    try:
        (
            collection,
            audio_profile,
            _unused_profile,
            _profiles,
            original_audio,
            original_video,
            _audio_path,
            _video_path,
        ) = _library(session, tmp_path)
        original = session.get(Episode, original_audio.media_item_id)
        original.published_date = datetime.now(timezone.utc) - timedelta(days=60)
        season = session.query(Season).filter_by(collection_id=collection.id).one()
        recent = Episode(
            source_key="dailywire",
            uuid="latest-download-recent",
            type=MediaType.EPISODE.value,
            collection=collection,
            season=season,
            index=2,
            episode_identifier="ep.2",
            slug="latest-download-recent",
            title="Recent",
            description="",
            duration=60,
            publish_status="published_final",
            sharing_url="https://example.test/latest-download-recent",
            published_date=datetime.now(timezone.utc) - timedelta(days=2),
        )
        session.add(recent)
        session.flush()
        recent_download = EpisodeMediaDownload(
            type=MediaType.EPISODE.value,
            media_item_id=recent.id,
            local_media_profile_id=audio_profile.id,
            **available_artifact(),
            file_path=str(tmp_path / "recent.m4a"),
        )
        session.add(recent_download)
        session.flush()

        result = service.request_collection_download_delete(
            session,
            collection.slug,
            audio_profile.id,
            delete_older_than="latest_downloads",
            delete_older_than_latest_downloads=1,
        )
        target = session.query(TaskOperationTarget).filter_by(
            operation_id=result["operation_id"],
        ).one()
        assert target.task_kwargs["selected_media_download_ids"] == [original_audio.id]
        assert original_video.id not in target.task_kwargs["selected_media_download_ids"]
        assert recent_download.id not in target.task_kwargs["selected_media_download_ids"]
    finally:
        session.close()
        engine.dispose()


def test_bulk_delete_days_uses_publication_time_and_no_match_keeps_profiles(tmp_path, monkeypatch):
    from datetime import timedelta, timezone

    from backend.api.endpoints.collections import service
    monkeypatch.setattr(service, "queue_operation_target_dispatch", lambda *_args, **_kwargs: None)
    from backend.db.models import DownloadProfile, Episode
    from task_manager.scheduler.db import TaskOperationTarget
    from task_manager.tasks.workers.delete_collection_downloads_worker.service import (
        run_delete_collection_downloads_worker,
    )

    session, engine = _session()
    try:
        (
            collection,
            audio_profile,
            _unused_profile,
            profiles,
            original_audio,
            _original_video,
            audio_path,
            video_path,
        ) = _library(session, tmp_path)
        # This episode was downloaded earlier, but its publication is recent.
        episode = session.get(Episode, original_audio.media_item_id)
        episode.published_date = datetime.now(timezone.utc) - timedelta(days=2)
        result = service.request_collection_download_delete(
            session,
            collection.slug,
            audio_profile.id,
            delete_older_than="days",
            delete_older_than_days=30,
        )
        target = session.query(TaskOperationTarget).filter_by(
            operation_id=result["operation_id"],
        ).one()
        assert target.task_kwargs["selected_media_download_ids"] == []
        assert result["download_profiles_disabled"] == 0
        assert all(session.get(DownloadProfile, p.id).enable_profile for p in profiles)
        session.commit()

        work = run_delete_collection_downloads_worker(
            session,
            collection_id=collection.id,
            local_media_profile_id=audio_profile.id,
            selected_media_download_ids=[],
        )
        assert work["episode_files"] == 0
        assert audio_path.exists()
        assert video_path.exists()
        assert all(session.get(DownloadProfile, p.id).enable_profile for p in profiles)

        older_result = service.request_collection_download_delete(
            session,
            collection.slug,
            audio_profile.id,
            delete_older_than="days",
            delete_older_than_days=1,
        )
        older_target = session.query(TaskOperationTarget).filter_by(
            operation_id=older_result["operation_id"],
        ).one()
        assert older_target.task_kwargs["selected_media_download_ids"] == [original_audio.id]
    finally:
        session.close()
        engine.dispose()


@pytest.mark.parametrize("model_name", [
    "CollectionDeleteDownloadsAPIRequest",
    "CollectionRedownloadEpisodesAPIRequest",
])
def test_bulk_delete_limit_validation(model_name):
    from pydantic import ValidationError
    from backend.api.models import collection as models

    model = getattr(models, model_name)
    assert model.model_validate({}).delete_older_than == "all"
    assert model.model_validate({
        "deleteOlderThan": "days",
        "deleteOlderThanDays": 30,
    }).delete_older_than_days == 30
    assert model.model_validate({
        "deleteOlderThan": "latest_downloads",
        "deleteOlderThanLatestDownloads": 10,
    }).delete_older_than_latest_downloads == 10
    for invalid in (
        {"deleteOlderThan": "days"},
        {"deleteOlderThan": "days", "deleteOlderThanDays": 0},
        {"deleteOlderThan": "latest_downloads"},
        {"deleteOlderThan": "latest_downloads", "deleteOlderThanLatestDownloads": -1},
        {"deleteOlderThan": "all", "deleteOlderThanDays": 10},
        {"deleteOlderThan": "days", "deleteOlderThanDays": 10, "deleteOlderThanLatestDownloads": 5},
        {"deleteOlderThan": "latest_downloads", "deleteOlderThanLatestDownloads": 5, "deleteOlderThanDays": 10},
        {"deleteOlderThan": "invalid"},
    ):
        with pytest.raises(ValidationError):
            model.model_validate(invalid)
