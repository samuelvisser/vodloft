from __future__ import annotations

from typing import Annotated

from pydantic import Field

from backend.api.models.base import ResponseBase
from backend.api.models.pagination import CursorPageRead
from backend.api.models.collection_local_media_profile import CollectionLocalMediaProfileAPIRead
from backend.api.models.video_local_media_profile import VideoLocalMediaProfileAPIRead
from backend.services.disk_space import DiskSpaceLevel


LocalMediaProfileAPIRead = Annotated[
    CollectionLocalMediaProfileAPIRead | VideoLocalMediaProfileAPIRead,
    Field(discriminator="type"),
]


class LocalMediaProfileStatisticsAPIRead(ResponseBase):
    managed_media_count: int
    downloaded_media_count: int
    storage_size_bytes: int
    download_profile_count: int


class DownloadDiskAPIRead(ResponseBase):
    """One disk the download folder writes to."""

    path: str
    total_bytes: int
    free_bytes: int
    vodloft_bytes: int
    other_bytes: int
    network: bool
    writable: bool
    profile_names: list[str]


class DiskForecastAPIRead(ResponseBase):
    """When one download disk will be full at the rate VODLoft's library on it grows, if that can be told, and how
    full it is."""

    path: str
    days_until_full: int | None
    level: DiskSpaceLevel


class LocalMediaProfilesStorageAPIRead(ResponseBase):
    """The disk space the downloads of every Local Media Profile take together, and the room left on each disk."""

    storage_size_bytes: int
    disks: list[DownloadDiskAPIRead]


class LocalMediaProfileViewAPIRead(ResponseBase):
    profile: LocalMediaProfileAPIRead
    statistics: LocalMediaProfileStatisticsAPIRead


class LocalMediaProfileViewPageRead(CursorPageRead[LocalMediaProfileViewAPIRead]):
    """One page of the Local Media Profiles table, and how many profiles its filters leave."""

    total: int
