from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session


def _db_with_download(tmp_path: Path):
    from backend.db import Base
    from backend.db.models import Episode, LocalMediaProfile, Season, Collection
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from backend.types.media_types import MediaType
    from backend.types.collection_types import EpisodeIdentifier, CollectionType
    from downloader.storage.identity import inspect_artifact
    from backend.utils.helpers import generate_uuid

    database_path = tmp_path / "file-watcher-transactions.db"
    engine = create_engine(f"sqlite+pysqlite:///{database_path.as_posix()}")
    Base.metadata.create_all(engine)
    session = Session(engine)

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
    season = Season(collection=collection, index=1, slug="season-2026", name="2026")
    episode = Episode(
        source_key="dailywire",
        uuid=generate_uuid(),
        type="episode",
        collection=collection,
        season=season,
        index=1,
        episode_identifier="ep.101",
        slug="test-episode-101",
        title="Ep. 101",
        description=None,
        duration=100.0,
        publish_status="published_final",
        sharing_url="https://example.test/ep",
    )
    profile = LocalMediaProfile(
        slug="audio",
        name="Audio",
        output_template="/downloads/{{ collection }}/{{ episode }}.ext",
        preferred_format="format_audio_only",
    )
    session.add_all([collection, season, episode, profile])
    session.commit()

    file_path = tmp_path / "episode.m4a"
    file_path.write_bytes(b"hello world")
    identity = inspect_artifact(file_path)
    download = EpisodeMediaDownload(
        type=MediaType.EPISODE.value,
        media_item_id=episode.id,
        local_media_profile_id=profile.id,
        artifact_status=MediaDownloadArtifactStatus.AVAILABLE.value,
        file_path=str(file_path),
        downloaded_bytes=identity.size_bytes,
        artifact_stat_dev=identity.stat_dev,
        artifact_stat_ino=identity.stat_ino,
        artifact_size_bytes=identity.size_bytes,
        artifact_fingerprint=identity.fingerprint,
    )
    session.add(download)
    session.commit()
    download_id = download.id
    session.commit()

    return session, engine, download_id, file_path


@pytest.fixture(autouse=True)
def _enable_file_watcher(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from config import get_settings

    # The watcher only reconciles artifacts under the configured download root.
    monkeypatch.setattr(get_settings().download_settings, "download_root", tmp_path)
    monkeypatch.setattr(get_settings().file_watcher, "enabled", True)
    monkeypatch.setattr(get_settings().file_watcher, "verify_file_size", True)
    yield


def test_filesystem_checks_run_without_database_transaction(tmp_path, monkeypatch):
    from backend.db.models.media_download import MediaDownloadBase
    from task_manager.tasks.workers.file_watcher import service

    session, engine, _download_id, _file_path = _db_with_download(tmp_path)
    original_reconcile = service._reconcile
    checked = False

    def reconcile_without_transaction(download, *, verify_file_size):
        nonlocal checked
        checked = True
        assert isinstance(download, MediaDownloadBase)
        assert sa_inspect(download).detached
        assert not session.in_transaction()
        return original_reconcile(download, verify_file_size=verify_file_size)

    monkeypatch.setattr(service, "_reconcile", reconcile_without_transaction)

    asyncio.run(service.run_file_watcher(session))

    assert checked
    assert not session.in_transaction()

    session.close()
    engine.dispose()


def test_stale_filesystem_result_does_not_overwrite_newer_download(tmp_path, monkeypatch):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from downloader.storage.identity import inspect_artifact
    from task_manager.tasks.workers.file_watcher import service

    session, engine, download_id, file_path = _db_with_download(tmp_path)
    os.remove(file_path)
    original_reconcile = service._reconcile
    replacement_path = tmp_path / "replacement.m4a"

    def reconcile_while_download_changes(download, *, verify_file_size):
        reconciled = original_reconcile(download, verify_file_size=verify_file_size)
        assert reconciled["artifact_status"] == MediaDownloadArtifactStatus.MISSING.value
        assert not session.in_transaction()

        replacement_path.write_bytes(b"newer completed download")
        replacement_identity = inspect_artifact(replacement_path)
        with Session(engine) as concurrent_session:
            current = concurrent_session.get(EpisodeMediaDownload, download_id)
            assert current is not None
            current.file_path = str(replacement_path)
            current.artifact_status = MediaDownloadArtifactStatus.AVAILABLE.value
            current.artifact_error = None
            current.downloaded_bytes = replacement_identity.size_bytes
            current.artifact_stat_dev = replacement_identity.stat_dev
            current.artifact_stat_ino = replacement_identity.stat_ino
            current.artifact_size_bytes = replacement_identity.size_bytes
            current.artifact_fingerprint = replacement_identity.fingerprint
            concurrent_session.commit()

        return reconciled

    monkeypatch.setattr(service, "_reconcile", reconcile_while_download_changes)

    asyncio.run(service.run_file_watcher(session))

    with Session(engine) as verify_session:
        current = verify_session.get(EpisodeMediaDownload, download_id)
        assert current is not None
        assert current.file_path == str(replacement_path)
        assert current.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value
        assert current.artifact_error is None

    session.close()
    engine.dispose()


def test_missing_file_waits_while_files_are_being_moved(tmp_path, monkeypatch):
    from config import get_settings
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.services.download_relocation import _relocation_lock
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from backend.utils.file_locks import file_lock
    from task_manager.tasks.workers.file_watcher import service

    monkeypatch.setattr(get_settings().download_settings, "lock_root", tmp_path / "locks")
    session, engine, download_id, file_path = _db_with_download(tmp_path)
    os.remove(file_path)

    # A move holds the relocation lock until it has recorded the new places.
    with file_lock(_relocation_lock(), shared=True):
        asyncio.run(service.run_file_watcher(session))
    with Session(engine) as verify_session:
        current = verify_session.get(EpisodeMediaDownload, download_id)
        assert current.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value

    # Once no move runs, the next scan reports the file missing.
    asyncio.run(service.run_file_watcher(session))
    with Session(engine) as verify_session:
        current = verify_session.get(EpisodeMediaDownload, download_id)
        assert current.artifact_status == MediaDownloadArtifactStatus.MISSING.value

    session.close()
    engine.dispose()


def test_resolve_media_download_file_reconciles_and_persists_manual_rename(tmp_path, monkeypatch):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from task_manager.tasks.workers.file_watcher import service

    session, engine, download_id, file_path = _db_with_download(tmp_path)
    download = session.get(EpisodeMediaDownload, download_id)
    assert download is not None

    renamed = tmp_path / "manually-renamed.m4a"
    os.rename(file_path, renamed)
    download.artifact_status = MediaDownloadArtifactStatus.MISSING.value
    download.artifact_error = "File not found"
    session.commit()

    original_reconcile = service._reconcile
    checked_without_transaction = False

    def reconcile_without_transaction(current, *, verify_file_size, check_segments=True):
        nonlocal checked_without_transaction
        checked_without_transaction = True
        assert not session.in_transaction()
        return original_reconcile(current, verify_file_size=verify_file_size, check_segments=check_segments)

    monkeypatch.setattr(service, "_reconcile", reconcile_without_transaction)

    resolved = service.resolve_media_download_file(
        session,
        download,
        release_read_transaction=True,
    )

    assert checked_without_transaction
    assert resolved == renamed
    assert download.file_path == str(renamed)
    assert download.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value
    assert download.artifact_error is None
    assert not session.in_transaction()

    with Session(engine) as verify_session:
        persisted = verify_session.get(EpisodeMediaDownload, download_id)
        assert persisted is not None
        assert persisted.file_path == str(renamed)
        assert persisted.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value
        assert persisted.artifact_error is None

    session.close()
    engine.dispose()


def test_a_rename_does_not_look_at_every_segment_of_a_bundle(tmp_path, monkeypatch):
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.types.download_profile_types import MediaDownloadArtifactStatus
    from downloader import hls_asset_marker, hls_asset_root
    from downloader.storage.identity import inspect_artifact
    from task_manager.tasks.workers.file_watcher import service

    session, engine, download_id, _file_path = _db_with_download(tmp_path)
    master = tmp_path / "episode.m3u8"
    master.write_text('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nhls/360p/playlist.m3u8\n')
    root = hls_asset_root(master)
    (root / "360p").mkdir(parents=True)
    hls_asset_marker(master).write_text("owned")
    (root / "360p" / "playlist.m3u8").write_text("#EXTM3U\n#EXTINF:6.0,\nsegment-1.ts\n#EXTINF:6.0,\nsegment-2.ts\n")
    (root / "360p" / "segment-1.ts").write_bytes(b"x")
    identity = inspect_artifact(master)
    download = session.get(EpisodeMediaDownload, download_id)
    download.file_path = str(master)
    download.artifact_stat_dev, download.artifact_stat_ino = identity.stat_dev, identity.stat_ino
    download.artifact_size_bytes, download.artifact_fingerprint = identity.size_bytes, identity.fingerprint
    session.commit()
    looked = []
    monkeypatch.setattr(service, "missing_hls_bundle_files", lambda path: looked.append(path) or [root / "360p" / "segment-2.ts"])

    # A segment is gone, but moving the bundle as a whole need not know that.
    download = session.get(EpisodeMediaDownload, download_id)
    assert service.resolve_media_download_file(session, download, check_segments=False) == master
    session.commit()
    assert looked == [] and download.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value
    # The file watcher's full look finds it.
    service.resolve_media_download_file(session, download)
    session.commit()
    assert looked and download.artifact_status == MediaDownloadArtifactStatus.CORRUPTED.value
    # A bundle that has a problem is always looked at in full, so it is not called whole again without a look.
    service.resolve_media_download_file(session, download, check_segments=False)
    session.commit()
    assert len(looked) == 2 and download.artifact_status == MediaDownloadArtifactStatus.CORRUPTED.value

    session.close()
    engine.dispose()
