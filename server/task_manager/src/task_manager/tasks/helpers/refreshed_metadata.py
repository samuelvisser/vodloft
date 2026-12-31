"""Bringing an episode or video VODLoft has up to date with what its Source says about it now.

The daily catalogue refresh and the metadata refresh sweep both use it. Downloaded files keep their names, and the
publication date and tag stay, because the episode identifier follows them. What the files hold, their tags, NFO,
artwork and chapters, is brought up to date by a task of its own (``backend.services.metadata_rewrite``).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session, object_session

from backend.db.models import Episode, Video
from backend.services.media_access import lock_refused, set_access
from backend.services.download_chapters import same_site_chapters, site_chapters
from backend.services.download_metadata import thumbnail_source
from backend.services.sites import episode_site, video_site
from backend.services.thumbnails import is_own_thumbnail
from backend.services.upgrade_check import check_refreshed_changes_now
from backend.services.episode_numbering import Numbering
from downloader.metadata import NO_METADATA
from sources import VideoDetails
from task_manager.scheduler.transactional import queue_task_after_commit
from .episodes.identifier_reconciliation import reconcile_episode_identifier

_UPGRADE_CHECK_TASK_KEY = "upgrade_check"
_UPDATE_FILES_TASK_KEY = "update_outdated_files"
_IN_FILES = frozenset({"title", "description", "author_name", "thumbnail_landscape_path"})
"""What changes what VODLoft writes into downloaded files, apart from the chapters."""


@dataclass(frozen=True)
class RefreshedChange:
    """One thing a refresh changed, such as the title, with what it was and is now where that is short enough to tell."""

    what: str
    before: Any = None
    after: Any = None

    def as_data(self) -> dict[str, Any]:
        return {"what": self.what, "before": self.before, "after": self.after}


_TOLD = {"title": "title", "author_name": "author_name", "duration": "duration"}
"""The fields whose old and new values a change tells; the others only say that they changed."""
_NAMED = {"description": "description", "thumbnail_landscape_path": "picture"}


def apply_refreshed_details(
        item: Episode | Video, details: VideoDetails, *, now: datetime | None = None, update_files: bool = True,
) -> list[RefreshedChange]:
    """Take the title, description, uploader, length, picture and chapters the Source has now. Returns what
    changed, empty when nothing did. With ``update_files``, what changed goes into the item's downloaded files too, by a task of its own once
    this commits; otherwise the caller writes them, or leaves them as they are.
    An episode or single video on a Site that names its videos from their description takes the title made from it.

    A field the Source left out is kept. So is a lock: a refresh that says nothing about access does not prove
    anyone may download the item, so it only stores the access the Source says the item needs now. The item
    remembers when it was looked up, also when nothing changed.
    """
    item.metadata_refreshed_at = now or datetime.now(timezone.utc)
    title = details.title
    if (site := episode_site(item) if isinstance(item, Episode) else video_site(item)).names_from_description(title):
        # Named from its description: a refresh without one, such as a listing's, keeps the title.
        title = site.media_title(details.title, details.description) if details.description is not None else None
    changes = {
        "title": title, "description": details.description, "author_name": details.author_name,
        # A length of zero means the Source did not say.
        "duration": details.duration or None,
    }
    # A frame VODLoft took stays until the Source has a picture again; refreshes do not say which.
    if details.image_url and not is_own_thumbnail(item.thumbnail_landscape_path):
        changes |= {"thumbnail_landscape_path": details.image_url, "background_image_path": details.image_url}
    picture = thumbnail_source(item)
    changed: list[RefreshedChange] = []
    in_files = False
    for name, value in changes.items():
        if value is not None and getattr(item, name) != value:
            if name in _TOLD:
                changed.append(RefreshedChange(_TOLD[name], getattr(item, name), value))
            elif name in _NAMED:
                changed.append(RefreshedChange(_NAMED[name]))
            setattr(item, name, value)
            in_files = in_files or name in _IN_FILES
    if details.chapters is not None and not (isinstance(item, Episode) and item.part_of is not None):
        chapters = site_chapters(details.chapters)
        if item.site_chapters is None or not same_site_chapters(item.site_chapters, chapters):
            before = len(item.site_chapters) if item.site_chapters is not None else None
            item.site_chapters = chapters
            changed.append(RefreshedChange("chapters", before, len(chapters)))
            # Chapters set by hand stay in the files instead of the Site's.
            in_files = in_files or item.custom_chapters is None
    if thumbnail_source(item) != picture:
        for download in item.downloads:
            if download.artwork_source is None:
                # The artwork of a file from before VODLoft remembered it was made from the picture the item had.
                download.artwork_source = picture or NO_METADATA
    if in_files and update_files and item.downloads:
        item.files_outdated = True
        queue_task_after_commit(object_session(item), def_key=_UPDATE_FILES_TASK_KEY, resource_type="system", resource_id=0)
    if details.access is not None:
        stored = (item.access, item.creator_tier)
        set_access(item, details.access)
        if (item.access, item.creator_tier) != stored:
            changed.append(RefreshedChange("access"))
    if details.access_refused and details.access is not None and item.access_refused_at is None:
        # The Source refused it for lack of the access, as a download would be.
        lock_refused(item, details.access, now=item.metadata_refreshed_at)
        changed.append(RefreshedChange("locked"))
    return changed


def check_upgrades_after_refresh(s: Session, episode: Episode) -> None:
    """Start the upgrade check once the refresh commits, when the refreshed metadata shows that something an
    episode's downloads count as better changed. When a refresh cannot tell, the check keeps its own schedule."""
    if check_refreshed_changes_now(episode, episode_site(episode), datetime.now(timezone.utc)):
        queue_task_after_commit(s, def_key=_UPGRADE_CHECK_TASK_KEY, resource_type="system", resource_id=0)


def take_site_number(
    s: Session, episode: Episode, details: VideoDetails, *, previous_publish_status: str | None = None,
) -> bool:
    """On a Site with episode numbers of its own (``Site.show_numbers``), take the number the Source gives the episode
    now, such as the number an upcoming episode only gets once it is out, and the identifier that number calls for.
    Returns whether the Source gave a number to take."""
    if details.site_number is None or not episode_site(episode).show_numbers:
        return False
    episode.site_number = details.site_number
    reconcile_episode_identifier(
        s, episode, Numbering.of_video(details, episode.published_date), previous_publish_status=previous_publish_status,
    )
    return True
