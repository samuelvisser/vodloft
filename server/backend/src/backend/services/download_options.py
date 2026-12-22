from __future__ import annotations

from backend.types.local_media_profile_types import (
    LocalMediaProfileFilenameMode,
    LocalMediaProfileMetadataMode,
    LocalMediaProfileStorageMode,
    LocalMediaProfileThumbnailMode,
)
from config import get_settings
from config.settings.submodels import DownloadMode, FileChanges, FilenameRestrictionMode, MetadataMode, ThumbnailMode


def file_changes() -> FileChanges:
    """What VODLoft may do to a file once it is downloaded."""
    return FileChanges(get_settings().download_settings.file_changes)


def modifies_files() -> bool:
    """Whether VODLoft may move a downloaded file to another folder and rewrite it (tags, NFO, artwork, chapters).
    When it may not, a change of folder or metadata only applies to new downloads."""
    return file_changes() is FileChanges.MODIFY_FILES


def deletes_files() -> bool:
    """Whether VODLoft may delete a downloaded file, replace it with a better version and rename it within its folder.
    In Download only it does none of these: it only adds files and changes its own database."""
    return file_changes() is not FileChanges.DOWNLOAD_ONLY


def effective_download_mode(local_media_profile) -> DownloadMode:
    """Resolve a Local Media Profile override against the current system default.

    Where VODLoft may not modify files, a download is always made in the temporary folder, so its file is only ever
    written once in the download folder: yt-dlp and ffmpeg change a file in its folder while they make it."""
    if not modifies_files():
        return DownloadMode.TEMPORARY
    system_mode = DownloadMode(get_settings().download_settings.download_mode)
    profile_mode = LocalMediaProfileStorageMode(
        getattr(
            local_media_profile,
            "download_mode",
            LocalMediaProfileStorageMode.SYSTEM.value,
        )
    )
    if profile_mode is LocalMediaProfileStorageMode.SYSTEM:
        return system_mode
    return DownloadMode(profile_mode.value)


def effective_metadata_mode(local_media_profile) -> MetadataMode:
    """Resolve a Local Media Profile metadata override against the system default."""
    system_mode = MetadataMode(get_settings().download_settings.metadata_mode)
    profile_mode = LocalMediaProfileMetadataMode(
        getattr(
            local_media_profile,
            "metadata_mode",
            LocalMediaProfileMetadataMode.SYSTEM.value,
        )
    )
    if profile_mode is LocalMediaProfileMetadataMode.SYSTEM:
        return system_mode
    return MetadataMode(profile_mode.value)


def effective_thumbnail_mode(local_media_profile) -> ThumbnailMode:
    """Resolve a Local Media Profile thumbnail override against the system default."""
    system_mode = ThumbnailMode(get_settings().download_settings.thumbnail_mode)
    profile_mode = LocalMediaProfileThumbnailMode(
        getattr(
            local_media_profile,
            "thumbnail_mode",
            LocalMediaProfileThumbnailMode.SYSTEM.value,
        )
    )
    if profile_mode is LocalMediaProfileThumbnailMode.SYSTEM:
        return system_mode
    return ThumbnailMode(profile_mode.value)


def effective_filename_mode(local_media_profile) -> FilenameRestrictionMode:
    """Resolve a Local Media Profile filename mode against the system default."""
    return filename_mode_of(LocalMediaProfileFilenameMode(
        getattr(
            local_media_profile,
            "filename_restriction_mode",
            LocalMediaProfileFilenameMode.SYSTEM.value,
        )
    ))


def filename_mode_of(profile_mode: LocalMediaProfileFilenameMode) -> FilenameRestrictionMode:
    """A profile's filename mode, such as one a form is about to save, against the system default."""
    if profile_mode is LocalMediaProfileFilenameMode.SYSTEM:
        return FilenameRestrictionMode(get_settings().download_settings.filename_restriction_mode)
    return FilenameRestrictionMode(profile_mode.value)
