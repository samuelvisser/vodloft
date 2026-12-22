"""How long VODLoft looks a published item up again, so changes made after publication reach it.

Each Site follows its own schedule from ``siteSettings`` in config.yml, its preset or the
system schedule (``backend.services.site_settings``); or none when it is off. A schedule
is a list of offsets after publication; once the last one has passed and the item
was looked up, its metadata is final. The metadata refresh sweep follows every
item of a Source with ``Feature.METADATA_REFRESH``, which looks them up through the
Source. A Source that lists its episodes (``Feature.EPISODE_LISTS``) and has no metadata
refresh keeps them up to date with its daily catalogue refresh instead.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.datetime_types import utc_datetime
from backend.db.models.media_download import MediaDownloadBase
from backend.services.errors import ServiceError
from backend.services.site_settings import site_setting
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from config.settings.site_settings import SiteSetting
from config.settings.submodels import SITE_REFRESH_OFF, parse_metadata_refresh_intervals
from sources import Feature, UnknownSourceError, get_source


def site_metadata_refresh(site_key: Optional[str]) -> str:
    """The Site's schedule, such as ``30m,2h,24h``, or ``off``."""
    return site_setting(site_key, SiteSetting.METADATA_REFRESH)


def site_refresh_offsets(site_key: Optional[str]) -> tuple[int, ...]:
    """The Site's schedule in seconds after publication; none when it is off. An item without a Site follows the system schedule."""
    schedule = site_metadata_refresh(site_key)
    return () if schedule == SITE_REFRESH_OFF else parse_metadata_refresh_intervals(schedule)


def refresh_deadline(publication_time: Optional[datetime], offsets: tuple[int, ...]) -> Optional[datetime]:
    if publication_time is None or not offsets:
        return None
    return utc_datetime(publication_time) + timedelta(seconds=offsets[-1])


def refresh_watch_expired(
    publication_time: Optional[datetime], offsets: tuple[int, ...], *, now: Optional[datetime] = None,
) -> bool:
    """Whether the last refresh of the schedule is due; always so without a publication time or a schedule."""
    deadline = refresh_deadline(publication_time, offsets)
    if deadline is None:
        return True
    return utc_datetime(now or datetime.now(timezone.utc)) >= deadline


def sweeps_metadata(source_key: str) -> bool:
    """Whether the metadata refresh sweep looks this Source's items up again in batches, through the Source."""
    try:
        return get_source(source_key).has(Feature.METADATA_REFRESH)
    except UnknownSourceError:
        return False


def refreshes_metadata(source_key: str) -> bool:
    """Whether VODLoft looks this Source's items up again after they are published."""
    return sweeps_metadata(source_key)


def new_item_metadata_is_final(
    *, source_key: str, site_key: Optional[str], published_at: Optional[datetime],
) -> bool:
    """Whether a new item of a swept Source is done from the start, such as an old video added from a back catalogue."""
    if not sweeps_metadata(source_key):
        return True
    return refresh_watch_expired(published_at, site_refresh_offsets(site_key))


def metadata_refresh_kwargs(write_files: bool, local_media_profile_id: Optional[int]) -> dict[str, object]:
    """What one episode's Refresh info task is asked to do with its downloaded files."""
    if not write_files:
        return {}
    return {"write_files": True, "local_media_profile_id": local_media_profile_id}


def check_files_to_write(s: Session, media_item_ids: Sequence[int], local_media_profile_id: Optional[int]) -> None:
    """Refuse a Local Media Profile that has no downloaded files of these media items to write into. Reading only."""
    if local_media_profile_id is None:
        return
    has_files = s.scalar(
        select(MediaDownloadBase.id).where(
            MediaDownloadBase.media_item_id.in_(media_item_ids),
            MediaDownloadBase.local_media_profile_id == local_media_profile_id,
            MediaDownloadBase.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
        ).limit(1)
    )
    if has_files is None:
        raise ServiceError("This Local Media Profile has no downloaded files here", field="localMediaProfileId")
