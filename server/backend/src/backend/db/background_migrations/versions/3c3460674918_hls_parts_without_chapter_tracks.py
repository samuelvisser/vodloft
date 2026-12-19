"""Let Apple's players play on through the chapters of HLS downloads.

yt-dlp writes a video's chapters into each file it downloads, such as for SponsorBlock marks, as a track of
its own. VODLoft copied that track into every part of an HLS download, where it became data that no player
uses, and the parts where a chapter starts carry a piece of it. Apple's players, and the podcast apps that
use them, stop shortly before each such part. New downloads leave the track out. In the ones already
downloaded, the track and its pieces are turned into boxes that players skip: only their four-letter names
change, so the files keep their size and every part stays where its playlist says.

Revision ID: 3c3460674918
Revises: 6d4ed5beb1a9
"""

from __future__ import annotations

import asyncio
import logging
import struct
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select

from backend.db.core import get_session
from backend.db.models.media_download.MediaDownloadBase import MediaDownloadBase
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from downloader import hls_asset_root
from downloader.hls import parse_attribute_list


revision = "3c3460674918"
down_revision = "6d4ed5beb1a9"
title = "Play HLS downloads on through their chapters in Apple's players"

logger = logging.getLogger(__name__)

_TITLE = "Repairing HLS downloads"
_PLAYED = {b"vide", b"soun"}
_HEADER_LIMIT = 1024 * 1024
"""A track's header, or a part's header before its first frame, is a few kilobytes; a larger one is not VODLoft's."""


def _bundles() -> list[str]:
    """The playlist of every available HLS download."""
    session = get_session()
    try:
        return list(session.scalars(
            select(MediaDownloadBase.file_path)
            .where(
                MediaDownloadBase.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
                MediaDownloadBase.file_path.like("%.m3u8"),
            )
            .order_by(MediaDownloadBase.id)
        ))
    finally:
        session.close()


def _boxes(data: bytes, start: int, end: int):
    """Each box from ``start`` to ``end``: its type, where it starts, where its content starts and where it ends."""
    position = start
    while position + 8 <= end:
        size, kind = struct.unpack(">I4s", data[position:position + 8])
        header = 8
        if size == 1:
            if position + 16 > end:
                return
            size = struct.unpack(">Q", data[position + 8:position + 16])[0]
            header = 16
        elif size == 0:
            size = end - position
        if size < header or position + size > end:
            return
        yield kind, position, position + header, position + size
        position += size


def _child(data: bytes, start: int, end: int, kind: bytes) -> tuple[int, int] | None:
    """The content of the first box of this type between ``start`` and ``end``."""
    return next(((content, box_end) for found, _start, content, box_end in _boxes(data, start, end) if found == kind), None)


def _tkhd_track(data: bytes, content: int) -> int:
    # Version and flags, then a creation and a modification time of 4 bytes each, or 8 in version 1.
    at = content + (20 if data[content] == 1 else 12)
    return struct.unpack(">I", data[at:at + 4])[0]


def _id_after_flags(data: bytes, content: int) -> int:
    """The track id of a box that has it right after its version and flags, as 'tfhd' and 'trex' do."""
    return struct.unpack(">I", data[content + 4:content + 8])[0]


def _unplayed_tracks(header: bytes) -> tuple[set[int], list[int]]:
    """The ids of the tracks in a header that are neither picture nor sound, and where the boxes that hold them start."""
    tracks: set[int] = set()
    skipped: list[int] = []
    moov = _child(header, 0, len(header), b"moov")
    if moov is None:
        return tracks, skipped
    for kind, box_start, content, box_end in _boxes(header, *moov):
        if kind != b"trak":
            continue
        tkhd, mdia = _child(header, content, box_end, b"tkhd"), _child(header, content, box_end, b"mdia")
        hdlr = _child(header, *mdia, b"hdlr") if mdia is not None else None
        if tkhd is None or hdlr is None or header[hdlr[0] + 8:hdlr[0] + 12] in _PLAYED:
            continue
        tracks.add(_tkhd_track(header, tkhd[0]))
        skipped.append(box_start)
    mvex = _child(header, *moov, b"mvex")
    if mvex is not None:
        skipped += [
            box_start for kind, box_start, content, _end in _boxes(header, *mvex)
            if kind == b"trex" and _id_after_flags(header, content) in tracks
        ]
    return tracks, skipped


def _playlist(playlist: Path) -> tuple[Path, tuple[int, int], list[tuple[int, int]]] | None:
    """The file of a playlist's parts, where their shared header is, and where each part is: offset and length."""
    try:
        text = playlist.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    media: Path | None = None
    header: tuple[int, int] | None = None
    parts: list[tuple[int, int]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXT-X-MAP:"):
            attributes = parse_attribute_list(line.split(":", 1)[1])
            uri, byte_range = attributes.get("URI"), attributes.get("BYTERANGE")
            if not uri or not byte_range or "@" not in byte_range:
                return None
            length, offset = byte_range.split("@", 1)
            if not length.isdigit() or not offset.isdigit() or int(length) > _HEADER_LIMIT:
                return None
            media, header = playlist.parent / uri, (int(offset), int(length))
        elif line.startswith("#EXT-X-BYTERANGE:"):
            length, _at, offset = line.split(":", 1)[1].partition("@")
            if not length.isdigit() or not offset.isdigit():
                return None
            parts.append((int(offset), int(length)))
    if media is None or header is None:
        return None
    return media, header, parts


def _read(file: BinaryIO, offset: int, length: int) -> bytes:
    file.seek(offset)
    return file.read(length)


def _skip(file: BinaryIO, offsets: list[int]) -> None:
    """Rename each box that starts at one of these offsets to 'free', which players skip."""
    for offset in offsets:
        file.seek(offset + 4)
        file.write(b"free")


def _part_pieces(file: BinaryIO, offset: int, length: int, tracks: set[int]) -> list[int]:
    """Where the pieces of these tracks in one part start: each a 'traf' box in the part's 'moof'."""
    position, end = offset, offset + length
    while position + 8 <= end:
        size, kind = struct.unpack(">I4s", _read(file, position, 8))
        if size < 8:
            return []
        if kind == b"moof":
            if size > _HEADER_LIMIT:
                return []
            moof = _read(file, position, size)
            return [
                position + box_start for found, box_start, content, box_end in _boxes(moof, 8, len(moof))
                if found == b"traf"
                and (tfhd := _child(moof, content, box_end, b"tfhd")) is not None
                and _id_after_flags(moof, tfhd[0]) in tracks
            ]
        if kind == b"mdat":
            return []
        position += size
    return []


def _repair(master_path: str) -> int:
    """Turn the tracks of the bundle's files that are neither picture nor sound, and their pieces, into skipped boxes."""
    root = hls_asset_root(master_path)
    repaired = 0
    for playlist in sorted(root.glob("*/playlist.m3u8")):
        listed = _playlist(playlist)
        if listed is None:
            continue
        media, (header_offset, header_length), parts = listed
        if not media.resolve().is_relative_to(root.resolve()):
            continue
        try:
            with media.open("r+b") as file:
                tracks, in_header = _unplayed_tracks(_read(file, header_offset, header_length))
                if not tracks:
                    continue
                # The parts first and the header last, so a repair that stops halfway is found and finished again.
                for offset, length in parts:
                    _skip(file, _part_pieces(file, offset, length, tracks))
                _skip(file, [header_offset + box for box in in_header])
                repaired += 1
        except OSError as exc:
            logger.warning("Could not repair the HLS download %s: %s", media, exc)
    return repaired


def _repair_all(masters: list[str]) -> int:
    return sum(_repair(master) for master in masters if master)


async def migrate(context) -> None:
    masters = _bundles()
    if not masters:
        return
    total = len(masters)
    context.update_progress(0, total, _TITLE)
    repaired = 0
    for start in range(0, total, 50):
        context.raise_if_canceled()
        repaired += await asyncio.to_thread(_repair_all, masters[start:start + 50])
        context.update_progress(min(start + 50, total), total, _TITLE)
    if repaired:
        logger.info("Let Apple's players play on through the chapters of %s HLS tracks", repaired)
