"""Read the chapters of the downloads VODLoft already has.

Each download now remembers the chapters its file holds, so feeds can hand them to podcast apps. Downloads made before
had none recorded; they are read from their files. An HLS download keeps its chapters only from now on: its parts
never held them.

Revision ID: 6d4ed5beb1a9
Revises: 301332a4f474
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from backend.db.core import get_session, run_write_transaction
from backend.db.models.media_download import MediaDownloadBase
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from config import get_settings
from downloader import media_chapters


revision = "6d4ed5beb1a9"
down_revision = "301332a4f474"
title = "Read the chapters of downloads"

_TITLE = "Reading the chapters of downloads"
_BATCH = 50


def _downloads() -> list[tuple[int, str]]:
    """Every available download of a single file whose chapters are not known, with its file."""
    session = get_session()
    try:
        return [
            (download_id, path) for download_id, path in session.execute(
                select(MediaDownloadBase.id, MediaDownloadBase.file_path)
                .where(
                    MediaDownloadBase.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
                    MediaDownloadBase.chapters.is_(None),
                    MediaDownloadBase.file_path.is_not(None),
                )
                .order_by(MediaDownloadBase.id)
            ).tuples()
            if not path.lower().endswith(".m3u8")
        ]
    finally:
        session.close()


def _apply(found: dict[int, list[dict]]) -> None:
    def work(session):
        for download in session.scalars(select(MediaDownloadBase).where(MediaDownloadBase.id.in_(found))):
            download.chapters = found[download.id]

    run_write_transaction(work)


def _chapters(files: list[tuple[int, str]], ffmpeg_path: str) -> dict[int, list[dict]]:
    found = {}
    for download_id, path in files:
        chapters = media_chapters(path, ffmpeg_path=ffmpeg_path)
        if chapters is not None:
            found[download_id] = [chapter._asdict() for chapter in chapters]
    return found


async def migrate(context) -> None:
    downloads = _downloads()
    if not downloads:
        return
    ffmpeg_path = get_settings().download_settings.ffmpeg_path
    total = len(downloads)
    context.update_progress(0, total, _TITLE)
    for start in range(0, total, _BATCH):
        context.raise_if_canceled()
        found = await asyncio.to_thread(_chapters, downloads[start:start + _BATCH], ffmpeg_path)
        if found:
            _apply(found)
        context.update_progress(min(start + _BATCH, total), total, _TITLE)
