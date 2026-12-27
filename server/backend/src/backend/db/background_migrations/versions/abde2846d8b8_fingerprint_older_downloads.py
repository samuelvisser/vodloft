"""Fingerprint the downloads that have none yet.

A download's file is known again by its fingerprint, a hash of samples of the file, after a restart, a move or a
remount of the disk. Downloads from before VODLoft kept fingerprints had only the disk's own numbers for the file,
which a network share may change, so VODLoft also compared those. Each such download now gets its fingerprint from
its file, and only fingerprints are compared. Reading the files is why this is not part of the database migration.

Revision ID: abde2846d8b8
Revises: 089e4be60b28
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from backend.db.core import get_session, run_write_transaction
from backend.db.models.media_download import MediaDownloadBase
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from downloader.storage.identity import ArtifactIdentity, inspect_artifact

logger = logging.getLogger(__name__)

revision = "abde2846d8b8"
down_revision = "089e4be60b28"
title = "Fingerprint older downloads"

_TITLE = "Fingerprinting older downloads"
_BATCH = 50


def _downloads() -> list[tuple[int, str]]:
    """Every available download without a fingerprint, with its file."""
    session = get_session()
    try:
        return list(session.execute(
            select(MediaDownloadBase.id, MediaDownloadBase.file_path)
            .where(
                MediaDownloadBase.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
                MediaDownloadBase.artifact_fingerprint.is_(None),
            )
            .order_by(MediaDownloadBase.id)
        ).tuples())
    finally:
        session.close()


def _identities(files: list[tuple[int, str]]) -> dict[int, ArtifactIdentity]:
    found = {}
    for download_id, path in files:
        try:
            found[download_id] = inspect_artifact(path)
        except (OSError, ValueError) as exc:
            # The file watcher marks a file that is gone as missing; it gets a fingerprint when it is found again.
            logger.info("Not fingerprinting download %s: %s", download_id, exc)
    return found


def _apply(identities: dict[int, ArtifactIdentity]) -> None:
    def work(session):
        for download in session.scalars(select(MediaDownloadBase).where(MediaDownloadBase.id.in_(identities))):
            identity = identities[download.id]
            download.artifact_stat_dev, download.artifact_stat_ino = identity.stat_dev, identity.stat_ino
            download.artifact_size_bytes, download.artifact_fingerprint = identity.size_bytes, identity.fingerprint

    run_write_transaction(work)


async def migrate(context) -> None:
    downloads = _downloads()
    if not downloads:
        return
    total = len(downloads)
    context.update_progress(0, total, _TITLE)
    for start in range(0, total, _BATCH):
        context.raise_if_canceled()
        identities = await asyncio.to_thread(_identities, downloads[start:start + _BATCH])
        if identities:
            _apply(identities)
        context.update_progress(min(start + _BATCH, total), total, _TITLE)
