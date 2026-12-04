"""Let Apple's players play every HLS download of a YouTube video.

The playlist of an HLS download made from separate video and audio tracks gave each resolution the
average bitrate of its video as its ``BANDWIDTH``. HLS asks for the bitrate of the busiest part, and a
video whose start takes several times its average, such as one that ends in a long still picture, then
failed to play in Apple's players while its sound played. New downloads measure their parts; the
playlists of downloads made before that say less than their parts take are rewritten with what they take.

Revision ID: afa7547028ce
Revises: e09abbc783eb
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from sqlalchemy import select

from backend.db.core import get_session, run_write_transaction
from backend.db.models.media_download.MediaDownloadBase import MediaDownloadBase
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from downloader.hls import parse_attribute_list
from downloader.hls_bundle import Bitrates, hls_asset_root, playlist_bitrates
from downloader.storage.identity import inspect_artifact


revision = "afa7547028ce"
down_revision = "e09abbc783eb"
title = "Let Apple's players play every HLS download of a YouTube video"

logger = logging.getLogger(__name__)

_TITLE = "Repairing HLS playlists"
_BATCH = 50
_BANDWIDTH_RE = re.compile(r"(?<=[:,])BANDWIDTH=\d+")
_AVERAGE_BANDWIDTH_RE = re.compile(r",AVERAGE-BANDWIDTH=\d+")


def _bundles() -> list[tuple[int, str]]:
    """Every available HLS download, with its playlist."""
    session = get_session()
    try:
        return [tuple(row) for row in session.execute(
            select(MediaDownloadBase.id, MediaDownloadBase.file_path)
            .where(
                MediaDownloadBase.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
                MediaDownloadBase.file_path.like("%.m3u8"),
            )
            .order_by(MediaDownloadBase.id)
        )]
    finally:
        session.close()


def _measured(root: Path, uri: str) -> Bitrates:
    """What the parts of one of the bundle's playlists take."""
    playlist = (root / uri.removeprefix("hls/")).resolve()
    if not uri.startswith("hls/") or not playlist.is_relative_to(root.resolve()):
        raise ValueError(f"{uri} is not a playlist of the bundle")
    return playlist_bitrates(playlist)


def _declaring_busiest_parts(text: str, root: Path) -> str:
    """The master playlist with each resolution declaring the bitrate of its busiest part, with its
    audio, where it declared less."""
    lines = text.split("\n")
    audio: dict[str, list[Bitrates]] = {}
    for line in lines:
        if line.startswith("#EXT-X-MEDIA:"):
            attributes = parse_attribute_list(line.split(":", 1)[1].strip())
            if attributes.get("TYPE") == "AUDIO" and attributes.get("URI"):
                audio.setdefault(attributes.get("GROUP-ID", ""), []).append(_measured(root, attributes["URI"]))

    for index, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF:"):
            continue
        uri = next((later.strip() for later in lines[index + 1:] if later.strip() and not later.startswith("#")), None)
        if uri is None:
            continue
        attributes = parse_attribute_list(line.split(":", 1)[1].strip())
        video = _measured(root, uri)
        group = audio.get(attributes.get("AUDIO", ""), [])
        peak = video.peak + max((track.peak for track in group), default=0)
        average = video.average + max((track.average for track in group), default=0)
        if int(attributes.get("BANDWIDTH", 0) or 0) >= peak:
            continue
        rewritten = _AVERAGE_BANDWIDTH_RE.sub("", line)
        lines[index] = _BANDWIDTH_RE.sub(f"BANDWIDTH={peak or 1},AVERAGE-BANDWIDTH={average or 1}", rewritten, count=1)
    return "\n".join(lines)


def _repair(master_path: str) -> bool:
    """Declare what the playlist's parts take where it said less. Whether it changed."""
    try:
        with Path(master_path).open("r+", encoding="utf-8", newline="") as file:
            text = file.read()
            repaired = _declaring_busiest_parts(text, hls_asset_root(master_path))
            if repaired == text:
                return False
            # Written over in place, so the download keeps its file.
            file.seek(0)
            file.write(repaired)
            file.truncate()
    except (OSError, UnicodeError, ValueError) as exc:
        logger.warning("Could not repair the HLS playlist %s: %s", master_path, exc)
        return False
    return True


def _repair_all(bundles: list[tuple[int, str]]) -> dict[int, object]:
    """Repair each playlist, and read the identity of the ones that changed."""
    identities = {}
    for download_id, master in bundles:
        if master and _repair(master):
            try:
                identities[download_id] = inspect_artifact(master)
            except (OSError, ValueError):
                continue
    return identities


def _remember(identities: dict[int, object]) -> None:
    """Store the new size and fingerprint of rewritten playlists, so they are still known as the downloads."""
    def work(session):
        for download in session.scalars(select(MediaDownloadBase).where(MediaDownloadBase.id.in_(identities))):
            identity = identities[download.id]
            download.artifact_stat_dev = identity.stat_dev
            download.artifact_stat_ino = identity.stat_ino
            download.artifact_size_bytes = identity.size_bytes
            download.artifact_fingerprint = identity.fingerprint

    run_write_transaction(work)


async def migrate(context) -> None:
    bundles = _bundles()
    if not bundles:
        return
    total = len(bundles)
    context.update_progress(0, total, _TITLE)
    repaired = 0
    for start in range(0, total, _BATCH):
        context.raise_if_canceled()
        identities = await asyncio.to_thread(_repair_all, bundles[start:start + _BATCH])
        if identities:
            _remember(identities)
            repaired += len(identities)
        context.update_progress(min(start + _BATCH, total), total, _TITLE)
    if repaired:
        logger.info("Declared the busiest parts of %s HLS playlists for Apple's players", repaired)
