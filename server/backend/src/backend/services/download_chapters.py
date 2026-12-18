"""Giving downloaded files the chapters their video has at its Site now.

A Site can give a video chapters after VODLoft downloaded it, such as the chapters YouTube makes for a stream some
time after it ended, or the creator can change them. Each video keeps the chapters its Site has
(``site_chapters``), whether or not a Local Media Profile writes them into its files, and each download the Site's
chapters its media was written with. When the two differ, the file gets the new chapters without being downloaded
again: a single file is copied with them (ffmpeg's stream copy, as rewriting tags does), and an HLS bundle gets new
chapter data in its master playlist.

What the download cut out of the video, SponsorBlock segments and chapters cut by their title, moves the later
chapters earlier by its length, as it did when the video was downloaded. The SponsorBlock segments it marked as
chapters stay. A file whose length does not match the video's less what was cut is left alone, as VODLoft cannot
tell where its chapters go.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.db.core import run_write_transaction
from backend.db.models import Episode, MediaItemBase, Video
from backend.db.models.media_download import MediaDownloadBase
from backend.services.site_settings import local_media_profile_site_choices
from backend.services.sites import episode_site, video_site
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from downloader.chapters import chapters_in_file, cut_length, marked_chapters, merged_ranges, same_chapters
from downloader.ffmpeg import write_chapters
from downloader.hls_bundle import replace_hls_chapters
from downloader.models import Chapter
from downloader.storage.identity import inspect_artifact
from sources import Chapter as SiteChapter

logger = logging.getLogger(__name__)

_SINGLE_FILES = frozenset({".mp4", ".m4a", ".m4v", ".mp3", ".mkv"})
"""The files ffmpeg writes chapters into. FLAC and Opus lose them."""
_MP4 = frozenset({".mp4", ".m4a", ".m4v"})
_HLS = ".m3u8"
_LENGTH_SECONDS = 3.0
"""How far a file's length may be from the video's, less what was cut, for its chapters to still line up."""


def site_chapters(chapters: Sequence[SiteChapter]) -> list[dict]:
    """The chapters a Source gives a video, as a media item stores them."""
    return [Chapter(chapter.title, round(chapter.start, 3), round(chapter.end, 3))._asdict() for chapter in chapters]


def same_site_chapters(first: Sequence[dict], second: Sequence[dict]) -> bool:
    return same_chapters(_chapters(first), _chapters(second))


@dataclass(frozen=True)
class ChapterWrite:
    """New chapters for one download's media. Without ``chapters``, its media already has them, and only the Site's
    chapters it has are stored."""

    download_id: int
    media_path: Path
    artifact_fingerprint: str | None
    """What the file was when this was planned: a file replaced since is left to its own download."""
    site_chapters: list[dict]
    chapters: tuple[Chapter, ...] | None


def plan_chapter_writes(s: Session, *, busy: set[int] = frozenset()) -> list[ChapterWrite]:
    """The downloads whose media has other chapters than their video at its Site has now, apart from the ``busy``
    ones, which an operation is working on. Reading only."""
    downloads = s.scalars(
        select(MediaDownloadBase)
        .options(joinedload(MediaDownloadBase.media), joinedload(MediaDownloadBase.local_media_profile))
        .join(MediaItemBase, MediaItemBase.id == MediaDownloadBase.media_item_id)
        .where(
            MediaItemBase.site_chapters.is_not(None),
            MediaDownloadBase.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
            MediaDownloadBase.file_path.is_not(None),
            MediaDownloadBase.chapters.is_not(None),
        )
        .order_by(MediaDownloadBase.id)
    ).unique()
    writes = []
    for download in downloads:
        if download.id in busy or download.chapters is None or download.media.site_chapters is None:
            # VODLoft does not know yet what the media holds.
            continue
        stored = download.site_chapters
        if stored is not None and same_site_chapters(stored, download.media.site_chapters):
            continue
        write = _plan(download)
        if write is not None:
            writes.append(write)
    return writes


def _plan(download: MediaDownloadBase) -> ChapterWrite | None:
    media = download.media
    if isinstance(media, Episode):
        if media.part_of is not None:
            # A part of a split video is only its stretch of the video.
            return None
        site = episode_site(media)
    elif isinstance(media, Video):
        site = video_site(media)
    else:
        return None
    if site is None or not local_media_profile_site_choices(download.local_media_profile, site)["keep_chapters"]:
        return None
    path = Path(download.file_path)
    suffix = path.suffix.lower()
    if suffix not in _SINGLE_FILES and suffix != _HLS:
        return None
    now = _chapters(media.site_chapters)
    segments = download.sponsorblock_segments or []
    cuts = merged_ranges(
        [(segment["start"], segment["end"]) for segment in segments if segment["action"] == "cut"]
        + [(chapter["start"], chapter["end"]) for chapter in download.cut_chapters or []]
    )
    marks = marked_chapters(
        _chapters(download.chapters),
        [(segment["start"], segment["end"]) for segment in segments if segment["action"] == "chapter"],
        cuts,
    )
    duration = download.duration
    if not duration:
        return None
    if media.duration and abs(media.duration - cut_length(cuts) - duration) > _LENGTH_SECONDS:
        logger.info(
            "Not writing new chapters into %s: it is %.0f s long, while the video less what was cut is %.0f s",
            path, duration, media.duration - cut_length(cuts),
        )
        return None
    wanted = chapters_in_file(
        now, cuts=cuts, marks=marks, duration=duration, lead_title=media.title if suffix in _MP4 else None,
    )
    has = _chapters(download.chapters)
    if same_chapters(wanted, has) or (download.site_chapters is None and not now):
        # The media already has them, or VODLoft cannot tell what it was written with and the Site has none to add:
        # it only remembers what the Site has.
        chapters = None
    else:
        chapters = wanted
    return ChapterWrite(
        download_id=download.id, media_path=path, artifact_fingerprint=download.artifact_fingerprint,
        site_chapters=list(media.site_chapters), chapters=chapters,
    )


def write_download_chapters(write: ChapterWrite, *, should_cancel=None) -> None:
    """Write the new chapters into one download's media. Runs outside any transaction: it copies the whole file."""
    if write.chapters is None:
        return
    if write.media_path.suffix.lower() == _HLS:
        replace_hls_chapters(write.media_path, write.chapters)
    else:
        write_chapters(str(write.media_path), write.chapters, should_cancel=should_cancel)


def record_download_chapters(write: ChapterWrite) -> bool:
    """Remember the chapters the media has now, and what the file is now, so VODLoft still knows it as its own.
    Returns whether the download was still the one planned for."""
    identity = inspect_artifact(write.media_path) if write.chapters is not None else None

    def record(w: Session) -> bool:
        download = w.get(MediaDownloadBase, write.download_id)
        if (
            download is None or download.file_path != str(write.media_path)
            or download.artifact_fingerprint != write.artifact_fingerprint
        ):
            return False
        download.site_chapters = write.site_chapters
        if identity is not None:
            download.chapters = [chapter._asdict() for chapter in write.chapters]
            download.artifact_stat_dev, download.artifact_stat_ino = identity.stat_dev, identity.stat_ino
            download.artifact_size_bytes, download.artifact_fingerprint = identity.size_bytes, identity.fingerprint
        return True

    return run_write_transaction(record)


def _chapters(stored: Sequence[dict] | None) -> tuple[Chapter, ...]:
    return tuple(Chapter(chapter["title"], chapter["start"], chapter["end"]) for chapter in stored or ())
