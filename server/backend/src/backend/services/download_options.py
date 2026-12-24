from __future__ import annotations

from pathlib import Path

from backend.types.local_media_profile_types import (
    LocalMediaProfileFilenameMode,
    LocalMediaProfileMetadataMode,
    LocalMediaProfileStorageMode,
    LocalMediaProfileThumbnailMode,
)
from config import get_settings
from config.settings.submodels import DownloadMode, FileChanges, FilenameRestrictionMode, MetadataMode, ThumbnailMode


def file_changes() -> FileChanges:
    """What VODLoft may do to a file once it is downloaded. Ask it a question (``deletes``, ``renames``,
    ``moves``, ``rewrites``), never which mode it is."""
    return FileChanges(get_settings().download_settings.file_changes)


def may_give_path(source: str | Path, destination: str | Path) -> bool:
    """Whether VODLoft may give a downloaded file this new path now: anywhere when it moves files, only a new name
    in the same folder when it renames them, and never otherwise. What a preview shows and what saving moves both
    ask this."""
    rules = file_changes()
    return rules.moves or (rules.renames and Path(source).parent == Path(destination).parent)


class FileChangeNotAllowed(RuntimeError):
    """VODLoft was about to change a downloaded file in a way its Downloaded files setting does not allow. The code
    that decides what to do checks the setting first, so this only stops what slipped past such a check: never caught
    on purpose, it fails the work that tried it."""


def ensure_allowed(allowed: bool, action: str, path: str | Path) -> None:
    """Stop here, before a file is touched, when ``allowed`` (one of ``file_changes()``'s answers) says VODLoft may
    not ``action`` the file at ``path``. Called where files are actually deleted, moved and written into."""
    if not allowed:
        raise FileChangeNotAllowed(
            f"VODLoft's Downloaded files setting ({file_changes().value}) does not let it {action} {path}"
        )


def effective_download_mode(local_media_profile) -> DownloadMode:
    """Resolve a Local Media Profile override against the current system default.

    Where VODLoft may not write into files, a download is always made in the temporary folder
    (``DownloadSettings.system_download_mode``)."""
    if not file_changes().rewrites:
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
