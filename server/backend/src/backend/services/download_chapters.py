"""The chapters downloaded files should hold, by the chapters their video has in VODLoft now.

A Site can give a video chapters after VODLoft downloaded it, such as the chapters YouTube makes for a stream some
time after it ended, or the creator can change them. Each video keeps the chapters its Site has
(``site_chapters``), whether or not a Local Media Profile writes them into its files, and the chapters set by hand in
VODLoft (``custom_chapters``), which it has instead of its Site's (``chapters_in_use``). Each download remembers the
video's chapters its media was written with. When the two differ, the file gets the new chapters without being
downloaded again, when its files are brought up to date (``backend.services.metadata_rewrite``).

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

from backend.db.models import Episode, Video
from backend.db.models.media_download import MediaDownloadBase
from backend.services.site_settings import local_media_profile_site_choices
from backend.services.sites import episode_site, video_site
from downloader.chapters import chapters_in_file, cut_length, marked_chapters, merged_ranges, same_chapters
from downloader.models import Chapter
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
class ChapterUpdate:
    """What a download's media needs for the chapters its video has in VODLoft now."""

    video_chapters: list[dict]
    """The video's chapters, which the download remembers its media has now."""
    chapters: tuple[Chapter, ...] | None
    """The chapters to write into the media; None when it has them already."""


def chapter_update(download: MediaDownloadBase, chapters: list[dict] | None = None) -> ChapterUpdate | None:
    """The new chapters a download's media needs, when its video's chapters in VODLoft, or ``chapters`` when given,
    such as chapters about to be set by hand, are not the ones its media was written with and its Local Media Profile
    keeps chapters. None when there is nothing to do, or nothing VODLoft can do: it does not know the chapters yet, or
    they would not line up with the file."""
    media = download.media
    by_hand = chapters is not None or media.custom_chapters is not None
    video_chapters = chapters if chapters is not None else media.chapters_in_use
    if download.chapters is None or video_chapters is None:
        # VODLoft does not know yet what the media holds.
        return None
    if download.video_chapters is not None and same_site_chapters(download.video_chapters, video_chapters):
        return None
    if isinstance(media, Episode):
        if media.part_of is not None:
            # A part of a split video is only its stretch of the video.
            return None
        site = episode_site(media)
    elif isinstance(media, Video):
        site = video_site(media)
    else:
        return None
    if not local_media_profile_site_choices(download.local_media_profile, site)["keep_chapters"]:
        return None
    path = Path(download.file_path)
    suffix = path.suffix.lower()
    if suffix not in _SINGLE_FILES and suffix != _HLS:
        return None
    now = _chapters(video_chapters)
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
    if same_chapters(wanted, _chapters(download.chapters)) or (
            download.video_chapters is None and not now and not by_hand):
        # The media already has them, or VODLoft cannot tell what it was written with and the Site has none to add:
        # it only remembers what the video has. Chapters all removed by hand are removed from the file too.
        return ChapterUpdate(video_chapters=list(video_chapters), chapters=None)
    return ChapterUpdate(video_chapters=list(video_chapters), chapters=wanted)


def _chapters(stored: Sequence[dict] | None) -> tuple[Chapter, ...]:
    return tuple(Chapter(chapter["title"], chapter["start"], chapter["end"]) for chapter in stored or ())
