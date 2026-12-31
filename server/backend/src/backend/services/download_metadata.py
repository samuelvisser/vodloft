from __future__ import annotations

from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Iterable

from backend.db.models.media_item import Episode
from backend.services.extra_indexes import is_extra
from backend.services.thumbnails import own_thumbnail_file
from backend.types.collection_types import EpisodeIdentifier
from backend.types.download_profile_types import EpIdType
from backend.types.local_media_profile_types import EpisodeNfo
from backend.utils.metadata_template import episode_metadata_text
from downloader.metadata import MediaServerMetadata
from sources import Feature, UnknownSourceError, get_source


def _studios(source_key: str) -> tuple[str, ...]:
    try:
        source = get_source(source_key)
    except UnknownSourceError:
        return ()
    return (source.name,) if source.has(Feature.OWN_STUDIO) else ()



def is_special(episode: Episode) -> bool:
    """Whether the episode is a special: an extra, as the Media Server output templates tell, other than a
    trailer or an episode extra, which are listed in folders of their own."""
    season = episode.season
    return (
        is_extra(season.season_type if season else None, episode.episode_identifier)
        and episode.episode_type not in (EpIdType.TRAILER, EpIdType.EP_EXTRA)
    )


def build_episode_metadata(episode: Episode, collection, profile=None) -> MediaServerMetadata:
    """``profile``, a Collection Local Media Profile, can give the episode a title and description of its own."""
    title, description = episode_metadata_text(episode, profile) if profile is not None else (None, None)
    published = episode.published_date or episode.went_live_date or episode.scheduled_date
    if getattr(profile, "episode_nfo", None) == EpisodeNfo.MUSIC_VIDEO.value:
        return _music_video_metadata(episode, collection, title, description, published)
    season_number: int | None = None
    episode_number: int | None = None
    if collection.episode_identifier != EpisodeIdentifier.DATE_BASED.value:
        season = getattr(episode, "season", None)
        raw_season = getattr(season, "season_number", None)
        if isinstance(raw_season, int):
            season_number = raw_season
        raw_episode = getattr(episode, "episode_number", None)
        if raw_episode is not None and str(raw_episode).isdigit():
            episode_number = int(raw_episode)
        if is_special(episode):
            # Specials are season 0, numbered by their extra index, as the Media Server templates name them: their own
            # number, such as a short's 7, is also a main episode's.
            season_number, episode_number = 0, episode.extra_index

    return MediaServerMetadata(
        kind="episode",
        title=title or episode.title,
        description=description or episode.description,
        unique_id=episode.source_slug,
        unique_id_type=episode.source_key,
        source_url=episode.sharing_url,
        collection_title=collection.title,
        season_number=season_number,
        episode_index=episode.index,
        episode_number=episode_number,
        aired=_as_date(published),
        duration_seconds=episode.duration,
        authors=_strings((collection.author_name,)),
        studios=_studios(episode.source_key),
        genres=_strings((collection.genre,)),
        content_rating=collection.content_rating,
        media_type="episode",
    )


def _music_video_metadata(episode: Episode, collection, title, description, published) -> MediaServerMetadata:
    """A music video by the collection's artist: no show, season or episode number, which media servers keep in a
    Music Videos library."""
    from backend.utils.music import collection_artist

    return MediaServerMetadata(
        kind="musicvideo",
        title=title or episode.title,
        description=description or episode.description,
        unique_id=episode.source_slug,
        unique_id_type=episode.source_key,
        source_url=episode.sharing_url,
        aired=_as_date(published),
        duration_seconds=episode.duration,
        authors=_strings((collection_artist(collection),)),
        studios=_studios(episode.source_key),
        genres=_strings((collection.genre,)),
        content_rating=collection.content_rating,
        media_type="musicvideo",
    )


def build_track_metadata(episode: Episode, collection, profile=None) -> MediaServerMetadata:
    """An episode kept by a Music profile: a track, tagged with its artist, album and number on the album."""
    from backend.utils.music import music_track

    title, _description = episode_metadata_text(episode, profile) if profile is not None else (None, None)
    track = music_track(episode)
    published = episode.published_date or episode.went_live_date or episode.scheduled_date
    return MediaServerMetadata(
        kind="track",
        title=title or episode.title,
        unique_id=episode.source_slug,
        unique_id_type=episode.source_key,
        source_url=episode.sharing_url,
        album=track.album,
        track_number=track.track_number,
        track_count=track.track_count,
        aired=_as_date(published),
        duration_seconds=episode.duration,
        authors=_strings((track.artist,)),
        genres=_strings((collection.genre,)),
        media_type="track",
    )


def build_show_metadata(collection) -> MediaServerMetadata:
    """What tvshow.nfo says about a Collection, so a media server shows it without looking it up."""
    return MediaServerMetadata(
        kind="tvshow",
        title=collection.title,
        description=collection.description,
        unique_id=collection.site_ref or collection.slug,
        unique_id_type=collection.source_key,
        source_url=collection.sharing_url,
        authors=_strings((collection.author_name,)),
        studios=_studios(collection.source_key),
        genres=_strings((collection.genre,)),
        content_rating=collection.content_rating,
    )


def build_season_metadata(season) -> MediaServerMetadata:
    """What season.nfo says about a season: its name and number."""
    return MediaServerMetadata(kind="season", title=season.name, season_number=season.season_number)


def build_movie_metadata(movie, media) -> MediaServerMetadata:
    is_extra = media is not movie
    release_date = _as_date(
        getattr(media, "published_date", None)
        if is_extra
        else movie.release_date or movie.published_at
    )
    genres = _named_values(movie.genres)
    directors = _named_values(movie.directed_by)
    writers = _named_values(movie.written_by)
    cast = _named_values(movie.starring) or _named_values(movie.cast_and_crew)
    studios = _named_values(movie.production_companies) or _studios(movie.source_key)

    return MediaServerMetadata(
        kind="movie_extra" if is_extra else "movie",
        title=media.title,
        description=media.description,
        unique_id=media.slug,
        unique_id_type=media.source_key,
        source_url=getattr(media, "sharing_url", None) or movie.sharing_url,
        release_date=release_date,
        duration_seconds=media.duration,
        authors=_strings((movie.author_name,)),
        genres=genres,
        directors=directors,
        writers=writers,
        cast=cast,
        studios=studios,
        language=movie.language,
        country=movie.origin_country,
        content_rating=movie.mature_rating,
        parent_movie_title=movie.title if is_extra else None,
        media_type=getattr(media, "movie_extra_type", None) if is_extra else "movie",
    )


def build_video_metadata(video, *, source_name: str) -> MediaServerMetadata:
    return MediaServerMetadata(
        kind="video",
        title=video.title,
        description=video.description,
        unique_id=video.slug,
        unique_id_type=video.source_key,
        source_url=video.sharing_url,
        release_date=_as_date(video.published_at),
        duration_seconds=video.duration,
        authors=_strings((video.author_name,)),
        studios=_strings((video.author_name, source_name)),
        media_type="video",
    )


def publish_time(media) -> datetime | None:
    """When an episode, movie, extra or video was published, as precisely as VODLoft knows it."""
    for name in ("published_date", "went_live_date", "release_date", "published_at"):
        value = getattr(media, name, None)
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            # Only the day is known: midday stays on that day in every time zone a player may show.
            return datetime.combine(value, time(12), tzinfo=timezone.utc)
    return None


def _as_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def _strings(values: Iterable[object] | object | None) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, str):
        values = (values,)
    elif not isinstance(values, Iterable):
        values = (values,)
    result = []
    for value in values:
        if isinstance(value, str) and value.strip():
            result.append(value.strip())
    return tuple(dict.fromkeys(result))


def _named_values(values: Iterable[object] | object | None) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, str):
        return _strings(values)
    if isinstance(values, dict):
        direct = next(
            (
                str(values[key]).strip()
                for key in ("name", "title", "label")
                if values.get(key)
            ),
            "",
        )
        if direct:
            return (direct,)
        flattened: list[str] = []
        for nested in values.values():
            flattened.extend(_named_values(nested))
        return tuple(dict.fromkeys(flattened))
    if not isinstance(values, Iterable):
        return ()

    names: list[str] = []
    for value in values:
        names.extend(_named_values(value))
    return tuple(dict.fromkeys(names))




def thumbnail_source(media) -> str | None:
    """The picture a media item's artwork is made from, as the item stores it: a web address, or
    ``thumbnails/<name>.jpg`` for a thumbnail VODLoft took from the video itself."""
    for attribute in (
        "thumbnail_square_path",
        "thumbnail_portrait_path",
        "thumbnail_landscape_path",
        "background_image_path",
    ):
        value = getattr(media, attribute, None)
        if isinstance(value, str) and (value.startswith(("http://", "https://")) or own_thumbnail_file(value) is not None):
            return value
    return None


def thumbnail_location(source: str | None) -> str | Path | None:
    """Where the picture of ``thumbnail_source`` is: its web address, or the file of VODLoft's own thumbnail."""
    if source is None:
        return None
    return own_thumbnail_file(source) or source


def select_thumbnail(media) -> str | Path | None:
    """Choose the best artwork for embedding or a per-media sidecar.

    That is a web address, or the file of a thumbnail VODLoft took from the video itself.
    """
    return thumbnail_location(thumbnail_source(media))
