"""Where a downloaded file belongs under a Local Media Profile: one renderer for renaming files, moving them to another
profile and the previews of both, so a preview shows the path the work then gives the file."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from backend.db.models import Episode, LocalMediaProfileBase, Movie, MovieExtra, Video
from backend.db.models.media_download import MediaDownloadBase
from backend.services.download_options import effective_filename_mode, filename_mode_of
from backend.services.no_ascii_names import settle_no_ascii_name
from backend.types.local_media_profile_types import LocalMediaProfileFilenameMode
from backend.utils.output_template import resolve_episode_output_path, resolve_movie_output_path, resolve_video_output_path
from config.settings.submodels import FilenameRestrictionMode


@dataclass(frozen=True)
class PathRules:
    """What decides a file's path under a profile: its output template and filename mode. A form passes its draft of
    them, to show where files would go before the profile is saved."""

    output_template: str
    filename_mode: FilenameRestrictionMode

    @classmethod
    def of(
        cls, profile: LocalMediaProfileBase, output_template: str | None = None,
        filename_mode: LocalMediaProfileFilenameMode | None = None,
    ) -> PathRules:
        """The profile's rules, or with the draft ``output_template`` and ``filename_mode`` a form is about to save."""
        return cls(
            profile.output_template if output_template is None else output_template,
            effective_filename_mode(profile) if filename_mode is None else filename_mode_of(filename_mode),
        )


def media_destination(
    session: Session, download: MediaDownloadBase, profile: LocalMediaProfileBase, source: Path,
    rules: PathRules | None = None, *, season_folders: bool = True,
) -> Path:
    """The path ``download``'s file at ``source`` gets under ``profile``, or under ``rules`` when given. Without
    ``season_folders`` it keeps its folder and only gets the new name.

    Raises ``CustomIndexNotReadyError`` when the path needs a custom index VODLoft has not worked out yet."""
    rules = rules or PathRules.of(profile)
    extension = source.suffix.removeprefix(".")
    if not extension:
        raise ValueError(f"Cannot tell the extension of {source}")
    media = download.media
    if isinstance(media, Episode):
        destination = resolve_episode_output_path(
            rules.output_template, episode=media, local_media_profile=profile, media_download=download,
            filename_mode=rules.filename_mode, extension=extension,
        )
    elif isinstance(media, Video):
        destination = resolve_video_output_path(
            rules.output_template, video=media, filename_mode=rules.filename_mode, extension=extension,
        )
    elif isinstance(media, (Movie, MovieExtra)):
        destination = resolve_movie_output_path(
            rules.output_template, movie=media if isinstance(media, Movie) else media.movie, media_item=media,
            filename_mode=rules.filename_mode, extension=extension,
        )
    else:
        raise ValueError(f"Media download {download.id} is not an episode, video, movie or movie extra")
    if not season_folders:
        destination = source.parent / destination.name
    return settle_no_ascii_name(download, destination, session=session)


__all__ = ["PathRules", "media_destination"]
