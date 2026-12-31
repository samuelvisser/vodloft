"""Quick downloads of a whole collection, such as a channel or a playlist: its videos, one ZIP file.

The worker lists the collection at its Source, takes the first videos its Site lists (the newest of a channel, the
first of a playlist) up to the chosen number, and downloads each one as a quick download of its own into the
collection's folder. Each finished file goes into the ZIP at once and is deleted, so the folder never holds much more
than the ZIP and one video. A video that cannot be downloaded is left out, and the ZIP says nothing of it: the
operation's result and the history say what was left out and why.
"""
from __future__ import annotations

import logging
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from backend.services.example_episodes import newest_episodes
from backend.services.quick_downloads import (
    AudioOption, CODEC_NAMES, CodecOption, MP3_BITRATES, QUALITY_STEPS, QuickDownloadRequest, QuickOptions, QuickRules,
    VideoOption, quick_file_name, quick_title,
)
from backend.services.source_options import ytdlp_call_options
from sources import EpisodePublishStatus, Feature, LinkKind, Names, Source, VideoDetails, site_for

logger = logging.getLogger(__name__)

EXAMPLES = 5
"""How many of the collection's newest videos the Quick download page shows as examples."""
_DOWNLOADABLE = frozenset({EpisodePublishStatus.PUBLISHED_FINAL, EpisodePublishStatus.PUBLISHED_PRELIMINARY})


@dataclass(frozen=True)
class QuickCollection:
    """What the Quick download page says about a collection's link before it is downloaded."""

    media_names: Names
    """What the collection's Site calls one of its videos, such as a video or a track."""
    in_list_order: bool
    """One list, such as a playlist: a number of its videos is the first ones in its order, not the newest."""
    max_items: int | None
    """The most videos of one collection the rules in Settings allow."""
    examples: tuple[VideoDetails, ...] = ()
    """A few of its newest videos, to show what it holds."""


def media_names(source: Source, url: str) -> Names:
    return site_for(url, source.id).media_names


def quick_collection(source: Source, url: str, *, in_list_order: bool, rules: QuickRules) -> QuickCollection:
    """The collection behind a link, with a few of its newest videos when its Source has them at hand."""
    try:
        examples = tuple(newest_episodes(source.id, url)[:EXAMPLES])
    except Exception:  # noqa: BLE001 - examples are a nicety; the download lists the collection itself.
        logger.info("No examples of %s for its quick download", url, exc_info=True)
        examples = ()
    return QuickCollection(
        media_names=media_names(source, url), in_list_order=in_list_order, max_items=rules.max_collection_items,
        examples=examples,
    )


def collection_options(source: Source) -> QuickOptions:
    """What a collection can be downloaded as: every quality step, and with format choices every container and codec.

    Its videos are only looked up once it downloads, so nothing has a size, and a video without the chosen quality
    takes the closest lower one, as a single quick download does.
    """
    if source.has(Feature.FORMAT_CHOICES):
        codecs = tuple(CodecOption(codec) for codec in CODEC_NAMES)
        return QuickOptions(
            format_choices=True, containers=("mp4", "mkv"),
            videos=tuple(VideoOption(quality, codecs=codecs) for quality in (None, *QUALITY_STEPS)),
            audio=(AudioOption("m4a"), *(AudioOption("mp3", bitrate) for bitrate in MP3_BITRATES)),
            quality_choices=True,
        )
    return QuickOptions(
        format_choices=False, containers=("mp4",), videos=tuple(VideoOption(quality) for quality in (None, *QUALITY_STEPS)),
        audio=(AudioOption("m4a"),), quality_choices=True,
    )


@dataclass(frozen=True)
class LeftOut:
    """A video of the collection that is not in the ZIP, and why."""

    title: str
    reason: str


def _left_out_reason(source: Source, details: VideoDetails) -> str | None:
    """Why a listed video cannot be downloaded at all, before anything is asked of it, or None."""
    if details.publish_status not in _DOWNLOADABLE:
        return "Not published yet, or live right now"
    if details.drm_protected:
        return "Protected by DRM"
    if details.access_refused or (details.access is not None and source.has_access(details.access) is False):
        return f"{source.name} only gives it with an access VODLoft does not have"
    return None


def item_request(request: QuickDownloadRequest, source: Source, details: VideoDetails) -> QuickDownloadRequest:
    """One of the collection's videos as a quick download of its own, into the collection's folder."""
    return replace(
        request,
        kind=LinkKind.VIDEO if source.has(Feature.VIDEOS) else LinkKind.EPISODE,
        slug=details.slug, url=details.url,
        title=quick_title(source.id, details.url, details.title, details.description), description=details.description,
        image_url=details.image_url, author_name=details.author_name or request.author_name,
        limit=None, in_list_order=False,
    )


def list_items(
    request: QuickDownloadRequest, source: Source, *, listed: Callable[[int, int], None] | None = None,
) -> tuple[list[VideoDetails], list[LeftOut]]:
    """The collection's videos to download, in the order its Site lists them, and those left out on the way.

    Listing stops once it has ``request.limit`` videos that can be downloaded, so a Source that looks videos up as it
    lists them looks up no more than it needs. ``listed`` hears how many are taken so far, and of how many at most.
    """
    taken: list[VideoDetails] = []
    left_out: list[LeftOut] = []
    with ytdlp_call_options(source):
        found: Iterator[VideoDetails] = source.list_episodes(request.url, known=frozenset())
        try:
            for details in found:
                reason = _left_out_reason(source, details)
                if reason is not None:
                    left_out.append(LeftOut(details.title, reason))
                    continue
                taken.append(details)
                if listed is not None:
                    listed(len(taken), request.limit or 0)
                if request.limit is not None and len(taken) >= request.limit:
                    break
        finally:
            close = getattr(found, "close", None)
            if close is not None:
                close()
    return taken, left_out


def zip_file_name(title: str) -> str:
    return quick_file_name(title, "zip")


class QuickZip:
    """The ZIP a collection's videos go into, one at a time, as they finish.

    Videos are already compressed, so the ZIP only stores them. Each file keeps its own name, made from its video's
    title; in a list it starts with its place in the list, so the files sort in the list's order.
    """

    def __init__(self, path: Path, *, numbered: bool, count: int) -> None:
        self.path = path
        self.numbered = numbered
        self._width = max(2, len(str(count)))
        self._names: set[str] = set()
        self.files = 0

    @property
    def size_bytes(self) -> int:
        return self.path.stat().st_size if self.path.exists() else 0

    def name_for(self, position: int, file: Path) -> str:
        """The file's name in the ZIP: its own, numbered in a list, and never one the ZIP already has."""
        name = f"{position:0{self._width}d} - {file.name}" if self.numbered else file.name
        stem, dot, extension = name.rpartition(".")
        candidate, copy = name, 2
        while candidate.casefold() in self._names:
            candidate = f"{stem} ({copy}){dot}{extension}"
            copy += 1
        return candidate

    def add(self, position: int, file: Path) -> str:
        """Put a finished file into the ZIP, then delete it."""
        name = self.name_for(position, file)
        with zipfile.ZipFile(self.path, "a", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            archive.write(file, arcname=name)
        self._names.add(name.casefold())
        self.files += 1
        file.unlink(missing_ok=True)
        return name


def count_words(count: int, names: Names) -> str:
    return f"{count} {names.singular if count == 1 else names.plural}"


def left_out_message(left_out: list[LeftOut], names: Names) -> str | None:
    """What the history and the result say about the videos left out, or None when there are none."""
    if not left_out:
        return None
    shown = "; ".join(f"{item.title}: {item.reason}" for item in left_out[:3])
    more = f"; and {len(left_out) - 3} more" if len(left_out) > 3 else ""
    return f"Left out {count_words(len(left_out), names)}: {shown}{more}"
