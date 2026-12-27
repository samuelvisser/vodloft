"""The chapters a downloaded file holds, worked out again from the video's chapters as its Site publishes them.

A Site can give a video chapters after VODLoft downloaded it, such as the chapters YouTube makes for a stream some
time after it ended, or the creator can change them. The file then gets the new chapters without being downloaded
again. What the download cut out of the video, SponsorBlock segments and chapters cut by their title, moves every
later chapter earlier by its length, as yt-dlp does when it cuts. The SponsorBlock segments the download marked as
chapters of their own stay where they are in the file.
"""
from __future__ import annotations

from collections.abc import Sequence

from .models import Chapter

SPLIT_SECONDS = 1.0
"""A piece of a chapter shorter than this, left over beside a cut or a SponsorBlock chapter, is dropped, as yt-dlp
drops it."""
_MATCH_SECONDS = 0.5


def merged_ranges(ranges: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """The stretches, in order, with the ones that overlap or touch joined."""
    merged: list[tuple[float, float]] = []
    for start, end in sorted((start, end) for start, end in ranges if end > start):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def file_time(seconds: float, cuts: Sequence[tuple[float, float]]) -> float:
    """Where a moment of the video as published is in the file, after the ``cuts`` (merged, in order)."""
    removed = sum(max(0.0, min(end, seconds) - start) for start, end in cuts if start < seconds)
    return seconds - removed


def cut_length(cuts: Sequence[tuple[float, float]]) -> float:
    return sum(end - start for start, end in cuts)


def chapters_in_file(
        site_chapters: Sequence[Chapter],
        *,
        cuts: Sequence[tuple[float, float]] = (),
        marks: Sequence[Chapter] = (),
        duration: float,
        lead_title: str | None = None,
) -> tuple[Chapter, ...]:
    """The chapters a file of ``duration`` seconds holds with the video's ``site_chapters``, in published time, when
    the ``cuts`` (published time) were taken out of it and the SponsorBlock ``marks`` (file time) are chapters of
    their own in it.

    With ``lead_title``, a file whose first chapter starts later gets a chapter of that name before it: an MP4 file
    cannot hold a chapter that does not start at its beginning, and ffmpeg would move the first one there."""
    cuts = merged_ranges(cuts)
    marked = merged_ranges([(mark.start, mark.end) for mark in marks])
    chapters: list[Chapter] = [
        Chapter(mark.title, round(mark.start, 3), round(min(mark.end, duration), 3)) for mark in marks
        if mark.start < duration
    ]
    for chapter in site_chapters:
        start = max(0.0, file_time(chapter.start, cuts))
        end = min(duration, file_time(chapter.end, cuts))
        for piece_start, piece_end in _outside(start, end, marked):
            if piece_end - piece_start >= SPLIT_SECONDS:
                chapters.append(Chapter(chapter.title, round(piece_start, 3), round(piece_end, 3)))
    chapters.sort(key=lambda chapter: (chapter.start, chapter.end))
    if lead_title is not None and chapters and chapters[0].start >= SPLIT_SECONDS:
        chapters.insert(0, Chapter(lead_title, 0.0, chapters[0].start))
    return tuple(chapters)


def marked_chapters(
        file_chapters: Sequence[Chapter], marks: Sequence[tuple[float, float]], cuts: Sequence[tuple[float, float]],
) -> tuple[Chapter, ...]:
    """The chapters of a file that are SponsorBlock segments it marked: the ones lying within the ``marks``
    (published time), which yt-dlp moved by the ``cuts`` before it wrote them."""
    cuts = merged_ranges(cuts)
    in_file = merged_ranges([(file_time(start, cuts), file_time(end, cuts)) for start, end in marks])
    return tuple(
        chapter for chapter in file_chapters
        if any(
            start - _MATCH_SECONDS <= chapter.start and chapter.end <= end + _MATCH_SECONDS for start, end in in_file
        )
    )


def same_chapters(first: Sequence[Chapter], second: Sequence[Chapter]) -> bool:
    """Whether two lists hold the same chapters, apart from rounding."""
    return len(first) == len(second) and all(
        one.title == other.title
        and abs(one.start - other.start) <= _MATCH_SECONDS and abs(one.end - other.end) <= _MATCH_SECONDS
        for one, other in zip(first, second)
    )


def _outside(start: float, end: float, ranges: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """The parts of ``start``–``end`` outside the ``ranges`` (merged, in order)."""
    pieces = []
    for range_start, range_end in ranges:
        if range_end <= start or range_start >= end:
            continue
        if range_start > start:
            pieces.append((start, range_start))
        start = max(start, range_end)
    if end > start:
        pieces.append((start, end))
    return pieces
