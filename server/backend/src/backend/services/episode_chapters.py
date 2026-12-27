"""Chapters set by hand on an episode, in place of the chapters its Site gives its video.

The chapter editor on an episode's page shows the chapters the episode has in VODLoft (``chapters_in_use``) and the
Site's beside them, and saves the ones the user set. A video in several seasons has an episode in each; they are one
video, so they all get the same chapters. Chapters that are the Site's again follow the Site from then on.

Saving is the user's own action, so the downloaded files get the new chapters straight away, by the task that brings
files up to date (``backend.services.metadata_rewrite``), as each file's Local Media Profile asks. Where VODLoft may
not write into downloaded files, the files keep their chapters and only new downloads get them.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import Episode
from backend.services.download_chapters import chapter_update, same_site_chapters
from backend.services.download_options import file_changes
from backend.services.errors import NotFoundError, ServiceError
from backend.services.sites import episode_site
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from task_manager.scheduler.transactional import queue_task_after_commit

_UPDATE_FILES_TASK_KEY = "update_outdated_files"
MAX_CHAPTERS = 500


@dataclass(frozen=True)
class EpisodeChapters:
    """What the chapter editor shows of one episode."""

    duration: float
    chapters: list[dict]
    """The chapters the episode has in VODLoft now: the ones set by hand, or else its Site's."""
    site_chapters: list[dict] | None
    """The Site's chapters; None while VODLoft does not know them."""
    edited: bool
    """Whether the chapters are set by hand."""
    site_name: str
    editable: bool
    """A part of a video split by its chapters has no chapters of its own."""
    downloads: int
    """Downloaded files of the video that may hold its chapters."""


@dataclass(frozen=True)
class ProfileFiles:
    name: str
    """The Local Media Profile's name."""
    files: int


@dataclass(frozen=True)
class ChapterFiles:
    """What saving new chapters does to the video's downloaded files."""

    written: list[ProfileFiles] = field(default_factory=list)
    """Each Local Media Profile whose files get the new chapters, with how many."""
    unchanged: int = 0
    """Files that keep their chapters: their profile keeps none, their format holds none, they hold these already, or
    VODLoft cannot tell where the chapters go in them."""
    may_not_write: bool = False
    """VODLoft may not write into downloaded files: they all keep their chapters."""


def _episode(s: Session, episode_slug: str) -> Episode:
    episode = s.scalar(select(Episode).where(Episode.slug == episode_slug))
    if episode is None:
        raise NotFoundError("Episode")
    return episode


def _same_video(s: Session, episode: Episode) -> list[Episode]:
    """Every episode of the episode's video in its collection, itself too: one in each season it is in."""
    return list(s.scalars(
        select(Episode)
        .where(
            Episode.collection_id == episode.collection_id,
            Episode.source_slug == episode.source_slug,
            Episode.part_of.is_(None),
        )
        .order_by(Episode.id)
    ))


def _available(episodes: Sequence[Episode]):
    return [
        download for episode in episodes for download in episode.downloads
        if download.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value and download.file_path
    ]


def episode_chapters(s: Session, episode_slug: str) -> EpisodeChapters:
    """The episode's chapters, as the chapter editor shows them. Reading only."""
    episode = _episode(s, episode_slug)
    editable = episode.part_of is None
    return EpisodeChapters(
        duration=episode.duration or 0.0,
        chapters=list(episode.chapters_in_use or []),
        site_chapters=episode.site_chapters,
        edited=episode.custom_chapters is not None,
        site_name=episode_site(episode).name,
        editable=editable,
        downloads=len(_available(_same_video(s, episode))) if editable else 0,
    )


def chapters_to_store(chapters: Sequence[tuple[str, float]], duration: float) -> list[dict]:
    """The chapters, each a title and where it starts in the video, as a video stores them: in order, each ending
    where the next starts and the last where the video ends. Refuses two that start at the same moment, and one
    that starts after the video ends."""
    if len(chapters) > MAX_CHAPTERS:
        raise ServiceError(f"A video can have {MAX_CHAPTERS} chapters at most.", field="chapters")
    ordered = sorted(enumerate(chapters), key=lambda item: item[1][1])
    stored: list[dict] = []
    for position, (index, (title, start)) in enumerate(ordered):
        start = round(float(start), 3)
        if duration and start >= duration:
            raise ServiceError("It starts after the video ends.", field=("chapters", index, "start"))
        if stored and start == stored[-1]["start"]:
            raise ServiceError("Another chapter starts at the same moment.", field=("chapters", index, "start"))
        following = ordered[position + 1][1][1] if position + 1 < len(ordered) else None
        end = round(float(following), 3) if following is not None else round(max(duration, start), 3)
        stored.append({"title": title, "start": start, "end": end})
    return stored


def _wanted(episode: Episode, chapters: Sequence[tuple[str, float]] | None) -> list[dict] | None:
    """What the episode's ``custom_chapters`` become: None for the Site's chapters, also when the chapters set are
    just the Site's."""
    if chapters is None:
        return None
    stored = chapters_to_store(chapters, episode.duration or 0.0)
    if episode.site_chapters is not None and same_site_chapters(stored, episode.site_chapters):
        return None
    return stored


def preview_chapter_files(s: Session, episode_slug: str, chapters: Sequence[tuple[str, float]] | None) -> ChapterFiles:
    """What saving these chapters, or the Site's for None, does to the video's downloaded files. Reading only."""
    episode = _episode(s, episode_slug)
    if episode.part_of is not None:
        raise ServiceError("A part of a split video has no chapters of its own.", field="chapters")
    custom = _wanted(episode, chapters)
    downloads = _available(_same_video(s, episode))
    if not file_changes().rewrites:
        return ChapterFiles(unchanged=len(downloads), may_not_write=True)
    target = custom if custom is not None else episode.site_chapters
    written: Counter[str] = Counter()
    for download in downloads:
        update = chapter_update(download, target) if target is not None else None
        if update is not None and update.chapters is not None:
            written[download.local_media_profile.name] += 1
    return ChapterFiles(
        written=[ProfileFiles(name, files) for name, files in sorted(written.items())],
        unchanged=len(downloads) - sum(written.values()),
    )


def set_episode_chapters(w: Session, episode_slug: str, chapters: Sequence[tuple[str, float]] | None) -> None:
    """Give the episode, and the other episodes of its video, these chapters, or the Site's again for None, and have
    their downloaded files get them once this commits. Runs in a write transaction."""
    episode = _episode(w, episode_slug)
    if episode.part_of is not None:
        raise ServiceError("A part of a split video has no chapters of its own.", field="chapters")
    custom = _wanted(episode, chapters)
    outdated = False
    for each in _same_video(w, episode):
        before = each.chapters_in_use
        each.custom_chapters = custom
        after = each.chapters_in_use
        changed = (before is None) != (after is None) or (
            before is not None and after is not None and not same_site_chapters(before, after))
        if changed and each.downloads:
            each.files_outdated = outdated = True
    if outdated and file_changes().rewrites:
        queue_task_after_commit(w, def_key=_UPDATE_FILES_TASK_KEY, resource_type="system", resource_id=0)
