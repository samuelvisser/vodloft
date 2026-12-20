"""Translate application policy and domain facts into an immutable library plan.

The downloader owns all transfer, optional processing, publication and cleanup.
This adapter alone knows Local Media Profiles, output templates and ORM models.
"""
from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy.orm import Session

from sources import FREE_LEVEL
from backend.services.collection_cookies import uses_cookies
from backend.services.demo import simulated_in_demo
from backend.services.playback import resolve_playback
from backend.services.local_media_profile_sites import format_for_site
from backend.services.sites import episode_site, video_site
from backend.services.no_ascii_names import settle_no_ascii_name
from backend.services.media_access import link_access
from backend.db.core import run_write_transaction
from backend.db.models import Episode, Movie, MovieExtra, Video
from backend.services.site_settings import local_media_profile_site_choices
from backend.db.models.media_download import MediaDownloadBase
from backend.services.download_metadata import build_episode_metadata, build_track_metadata, build_movie_metadata, build_video_metadata, publish_time, select_thumbnail
from backend.services.download_options import effective_download_mode, effective_filename_mode, effective_metadata_mode, effective_thumbnail_mode
from backend.services.download_quality import (
    chosen_subtitle_tracks, custom_ytdlp_options, default_subtitle_languages, ytdlp_chapters, ytdlp_quality, ytdlp_sponsorblock, ytdlp_subtitles,
)
from backend.types.download_profile_types import AutoSubtitles
from backend.services.source_options import ytdlp_source_options
from backend.services.throttle_guard import refuses_throttled
from backend.services.unplayable_formats import downloads_unplayable_formats
from backend.services.movies import update_movie_extra_source_metadata
from backend.types.local_media_profile_types import LocalMediaProfileSubtitleMode, LocalMediaProfileType, PreferredFormat, keeps_tracks
from backend.utils.output_template import resolve_episode_output_path, resolve_movie_output_path, resolve_video_output_path
from config import get_settings
from config.network import is_no_internet_error
from config.settings.submodels import MetadataMode, ThumbnailMode
from downloader import (
    AccessRequiredError, DownloadCanceled, DownloadError, MediaUnavailableError,
)
from downloader.lifecycle import DownloadTracker
from downloader.metadata import render_nfo
from downloader.plan import EMBEDS_ARTWORK, EMBEDS_METADATA, DownloadPlan, SidecarSpec, YtdlpChapters, YtdlpSponsorBlock, build_download_plan
from downloader.source import resolve_download_source
from downloader.ytdlp import resolve_ytdlp_source
from sources import Feature, PlaybackKind, Source, get_source
from sources.ytdlp_options import without_unplayable_formats

logger = logging.getLogger(__name__)


def prepare_download_plan(session: Session, media_download_id: int, tracker: DownloadTracker) -> DownloadPlan:
    download = session.get(MediaDownloadBase, media_download_id)
    if download is None:
        raise DownloadCanceled("The download was deleted before preparation")
    media = download.media
    profile = download.local_media_profile
    episode = media if isinstance(media, Episode) else None
    movie = media if isinstance(media, Movie) else media.movie if isinstance(media, MovieExtra) else None
    video = media if isinstance(media, Video) else None
    is_extra = isinstance(media, MovieExtra)
    if episode is None and movie is None and video is None:
        raise DownloadError("Unsupported media type")
    if LocalMediaProfileType(profile.type).for_collections != (episode is not None):
        raise DownloadError("The Local Media Profile does not match the media type")
    preferred = profile.preferred_format
    media_site = None
    if episode is not None or video is not None:
        media_site = episode_site(episode) if episode is not None else video_site(video)
        # The profile may be offered for Sites that cannot give what it chose, such as an HLS bundle.
        preferred = format_for_site(media_site, preferred)
    audio_only = preferred == PreferredFormat.FORMAT_AUDIO_ONLY.value
    if episode is None and preferred == PreferredFormat.FORMAT_HLS.value:
        raise DownloadError("Videos and movies cannot be kept as an HLS bundle")

    # Snapshot configuration before network I/O; later setting edits apply only
    # to later attempts. ORM reads are released before every remote call.
    settings = get_settings().download_settings
    download_mode = effective_download_mode(profile).value
    thumbnail_mode = effective_thumbnail_mode(profile)
    metadata_mode, kodi_safe_nfo = effective_metadata_mode(profile), profile.kodi_safe_nfo
    subtitle_mode = LocalMediaProfileSubtitleMode(profile.subtitle_mode)
    # A part of a split video is just its stretch of the video, which the video's subtitles and SponsorBlock
    # segments do not line up with.
    section = (episode.part_start, episode.part_end) if episode is not None and episode.part_start is not None else None
    if section is not None:
        subtitle_mode = LocalMediaProfileSubtitleMode.NO_SUBTITLES
    quality = ytdlp_quality(profile)
    site_choices = local_media_profile_site_choices(profile, media_site) if media_site is not None else None
    auto_subtitles = AutoSubtitles(site_choices["auto_subtitles"]) if site_choices else AutoSubtitles.NEVER
    sponsorblock = ytdlp_sponsorblock(
        site_choices["sponsorblock_enabled"], dict(site_choices["sponsorblock_segments"]),
    ) if site_choices and section is None else YtdlpSponsorBlock()
    chapters = ytdlp_chapters(site_choices) if site_choices else YtdlpChapters()
    option_texts = [("the yt-dlp Source", ytdlp_source_options(session))]
    if episode is not None:
        # The creator's options come before the collection's own, so that the collection's win.
        creator = episode.collection.creator
        if creator is not None:
            option_texts.append((f"the creator '{creator.title}'", creator.ytdlp_options))
        option_texts.append((f"the Collection '{episode.collection.title}'", episode.collection.ytdlp_options))
    # Only media protected by DRM, or that yt-dlp found no playable formats for, is downloaded with
    # --allow-unplayable-formats, when its Collection's own options have it. yt-dlp then merges and converts nothing,
    # so other media is downloaded without it.
    unplayable = downloads_unplayable_formats(media)
    subtitle_request = ytdlp_subtitles(profile, AutoSubtitles.NEVER)
    default_languages = default_subtitle_languages(profile)
    remux, ffmpeg_path, temporary_root = settings.remux_video_to_mp4, settings.ffmpeg_path, str(settings.temporary_download_root)
    output_template, filename_mode = profile.output_template, effective_filename_mode(profile)
    music = keeps_tracks(profile)
    file_date_from_publish_date = profile.file_date_from_publish_date
    save_info_json = profile.save_info_json
    title, slug, media_id = media.title, media.slug, media.id
    thumbnail = select_thumbnail(media)
    media_source = get_source(media.source_key)
    throttle_guard = refuses_throttled(session, media_download_id)
    if (episode is not None and media_source.has(Feature.PAGE_STREAMS)) or video is not None:
        # A listed episode is a video on a page, just like a single video.
        page_url = media.sharing_url
        use_cookies = None
        if episode is not None and media_source.has(Feature.OPTIONAL_COOKIES):
            use_cookies = uses_cookies(episode.collection)
        session.rollback()
        playback = resolve_playback(
            media_source, slug=slug, url=page_url, title=title, tracker=tracker, use_cookies=use_cookies,
        )
        if playback.kind is PlaybackKind.YTDLP:
            # The profile's choices for the Site; a setting the Site does not show is off.
            subtitle_request = ytdlp_subtitles(profile, auto_subtitles)
            custom = custom_ytdlp_options(*option_texts) if media_source.has(Feature.YTDLP_OPTIONS) else ()
            source = resolve_ytdlp_source(
                playback.url, command=playback.command, preferred_format=preferred, audio_only=audio_only,
                quality=quality, subtitles=subtitle_request,
                sponsorblock=sponsorblock, chapters=chapters,
                custom_options=custom if unplayable else without_unplayable_formats(custom),
                ffmpeg_path=ffmpeg_path, throttle_guard=throttle_guard, section=section, unplayable=unplayable,
            )
        elif section is not None:
            raise DownloadError(f"{media_source.name} can only download '{title}' whole, not as a part of its video")
        else:
            tracker.preparing("inspect_stream")
            source = resolve_download_source(playback.url, preferred_format=preferred, audio_only=audio_only, remux_video_to_mp4=remux, cancellation=tracker.is_canceled)
    elif episode is not None:
        video_url, audio_url = episode.video_url, episode.audio_url
        member_only = episode.collection.membership_level != FREE_LEVEL
        page_url = episode.sharing_url
        session.rollback()
        refreshed = False
        while True:
            tracker.ensure_active()
            video_fallback_for_audio = audio_only and not audio_url and bool(video_url)
            url = audio_url if audio_only and audio_url else video_url
            if not url:
                if refreshed:
                    media_kind = (
                        "media" if not audio_url and not video_url
                        else "audio" if audio_only
                        else "video"
                    )
                    _raise_if_access_required(media_source, slug=slug, url=page_url, title=title)
                    raise MediaUnavailableError(
                        f"{media_source.name} provides no playable {media_kind} for '{title}'"
                    )
                tracker.preparing("resolve_playback")
                detail = media_source.episode_media(slug=slug, members_only=member_only)
                tracker.ensure_active()
                video_url, audio_url = detail.video_url, detail.audio_url
                run_write_transaction(lambda w: _store_episode_media(w, media_id, detail))
                refreshed = True
                continue
            tracker.preparing("inspect_stream")
            try:
                source = resolve_download_source(
                    url,
                    preferred_format=preferred,
                    audio_only=audio_only,
                    remux_video_to_mp4=remux,
                    video_fallback_for_audio=video_fallback_for_audio,
                    cancellation=tracker.is_canceled,
                )
                break
            except MediaUnavailableError as exc:
                if is_no_internet_error(exc):
                    raise
                if refreshed:
                    media_kind = (
                        "media" if not audio_url and not video_url
                        else "audio" if audio_only
                        else "video"
                    )
                    _raise_if_access_required(media_source, slug=slug, url=page_url, title=title)
                    raise MediaUnavailableError(
                        f"{media_source.name} provides no playable {media_kind} for '{title}'"
                    ) from exc
                # A stored URL can go stale. Refresh both candidates once, which
                # also gives an audio request a chance to switch between the
                # direct audio source and the video fallback.
                video_url = audio_url = None
    else:
        assert movie is not None
        movie_slug, duration = movie.slug, movie.duration
        is_official_trailer = is_extra and movie.official_trailer_id == media_id
        session.rollback()
        tracker.preparing("resolve_playback")
        playback = media_source.movie_playback(
            movie_slug=movie_slug, title=title, duration=duration,
            is_extra=is_extra, extra_slug=slug if is_extra else None,
            is_official_trailer=is_official_trailer,
        )
        tracker.ensure_active()
        if playback.metadata is not None and is_extra:
            run_write_transaction(lambda w: _store_movie_extra_metadata(w, media_id, playback.metadata))
            if playback.metadata.model_fields_set & {"thumbnail_landscape_path", "thumbnail_portrait_path", "thumbnail_square_path", "background_image_path"}:
                thumbnail = select_thumbnail(playback.metadata)
        tracker.preparing("inspect_stream")
        # A movie only comes as video, so an audio only profile keeps the video's sound.
        source = resolve_download_source(
            playback.url, preferred_format=preferred, audio_only=audio_only, remux_video_to_mp4=remux,
            video_fallback_for_audio=audio_only, cancellation=tracker.is_canceled,
        )

    # The demo downloads nothing: a short test file stands in for the media.
    source = simulated_in_demo(source)
    tracker.ensure_active()
    tracker.preparing("plan_outputs")
    session.expire_all()
    download = session.get(MediaDownloadBase, media_download_id)
    if download is None:
        raise DownloadCanceled("Download was deleted while preparing output paths")
    media = download.media
    if isinstance(media, Episode):
        destination = resolve_episode_output_path(output_template, episode=media, local_media_profile=download.local_media_profile, media_download=download, filename_mode=filename_mode, extension=source.extension)
        metadata = (build_track_metadata if music else build_episode_metadata)(media, media.collection, download.local_media_profile)
    elif isinstance(media, Video):
        destination = resolve_video_output_path(output_template, video=media, filename_mode=filename_mode, extension=source.extension)
        metadata = build_video_metadata(media, source_name=media_source.name)
    else:
        movie = media.movie if isinstance(media, MovieExtra) else media
        destination = resolve_movie_output_path(output_template, movie=movie, media_item=media, filename_mode=filename_mode, extension=source.extension)
        metadata = build_movie_metadata(movie, media)
    destination = settle_no_ascii_name(download, destination, session=session)
    file_date = publish_time(media) if file_date_from_publish_date else None
    session.rollback()

    assets: list[SidecarSpec] = []
    artwork_id = None
    # VODLoft embeds into MP4, M4A, MP3, MKV and FLAC; an Opus file takes tags, but artwork only as a sidecar.
    # A file of unplayable formats is kept just as yt-dlp saved it, so nothing is embedded in it.
    embeddable = not source.hls_bundle and not source.ytdlp_unplayable and source.extension in EMBEDS_ARTWORK
    takes_tags = not source.hls_bundle and not source.ytdlp_unplayable and source.extension in EMBEDS_METADATA
    if thumbnail is not None and thumbnail_mode is not ThumbnailMode.NO_THUMBNAIL:
        publish_artwork = thumbnail_mode in (ThumbnailMode.SIDECAR, ThumbnailMode.EMBED_AND_SIDECAR)
        embed_artwork = thumbnail_mode in (ThumbnailMode.EMBED, ThumbnailMode.EMBED_AND_SIDECAR) and embeddable
        if publish_artwork or embed_artwork:
            if isinstance(thumbnail, Path):
                # A frame VODLoft took from the video: a JPEG it already has.
                assets.append(SidecarSpec("artwork", "thumbnail", content=thumbnail.read_bytes(), extension="jpg", publish=publish_artwork))
            else:
                assets.append(SidecarSpec("artwork", "thumbnail", url=thumbnail, extension="jpg", publish=publish_artwork, allowed_extensions=("jpg", "jpeg", "png", "webp")))
        if embed_artwork:
            artwork_id = "artwork"
    tags = ()
    if metadata_mode in (MetadataMode.EMBED, MetadataMode.EMBED_AND_NFO) and takes_tags:
        tags = tuple(metadata.ffmpeg_tags().items())
    if metadata_mode in (MetadataMode.NFO, MetadataMode.EMBED_AND_NFO):
        assets.append(SidecarSpec("nfo", "nfo", content=render_nfo(metadata, kodi_safe=kodi_safe_nfo), extension="nfo", target_suffix=".nfo"))

    # The source resolver already inspected the HLS master once. Reuse those
    # advertised renditions rather than requesting a second, potentially
    # expiring signed manifest for subtitles.
    publish_subtitles = subtitle_mode in (LocalMediaProfileSubtitleMode.SIDECAR, LocalMediaProfileSubtitleMode.EMBED_AND_SIDECAR)
    # An HLS bundle keeps embedded subtitles as WebVTT files inside the bundle, listed in its playlist.
    embed_subtitles = (
        subtitle_mode in (LocalMediaProfileSubtitleMode.EMBED, LocalMediaProfileSubtitleMode.EMBED_AND_SIDECAR)
        and not source.audio_only
        and not source.ytdlp_unplayable
        and (source.hls_bundle or source.extension in {"mp4", "m4v", "mkv"})
    )
    embedded_subtitle_ids: list[str] = []
    if save_info_json and source.ytdlp_command and not source.hls_bundle:
        # yt-dlp writes the video's info file while it downloads the media.
        assets.append(SidecarSpec(
            "info_json", "info_json", url=source.url, extension="json", target_suffix=".info.json",
            source_format="ytdlp", required=False,
        ))
    if source.ytdlp_unplayable and not source.audio_only:
        # A site without one file of both gives yt-dlp the sound as a file of its own, kept beside the video.
        assets.append(SidecarSpec(
            "separate_audio", "audio", url=source.url, extension="m4a", target_suffix=".audio.m4a",
            source_format="ytdlp", required=False,
        ))
    if (publish_subtitles or embed_subtitles) and source.ytdlp_command:
        # yt-dlp writes the subtitles itself while it downloads the media.
        assets.append(SidecarSpec(
            "subtitles", "subtitle", url=source.url, extension="srt", source_format="ytdlp",
            publish=publish_subtitles, required=False,
        ))
        if embed_subtitles:
            embedded_subtitle_ids.append("subtitles")
    elif publish_subtitles or embed_subtitles:
        for index, track in enumerate(chosen_subtitle_tracks(subtitle_request, source.subtitles)):
            asset_id = f"subtitle_{index}"
            assets.append(SidecarSpec(
                asset_id, "subtitle", url=track.url, extension="srt",
                source_format="hls_webvtt", language=track.language,
                forced=track.forced, target_suffix=track.target_suffix,
                publish=publish_subtitles, required=False,
            ))
            if embed_subtitles:
                embedded_subtitle_ids.append(asset_id)
    return build_download_plan(
        source=source, requested_destination=destination, download_mode=download_mode,
        temporary_root=temporary_root, ffmpeg_path=ffmpeg_path, assets=tuple(assets),
        metadata_tags=tags, artwork_asset_id=artwork_id,
        subtitle_asset_ids=tuple(embedded_subtitle_ids),
        default_subtitle_languages=default_languages,
        attempt_id=tracker.attempt_id,
        file_date=file_date, square_artwork=music,
        # The space the "disk almost full" alert asks for: below it, a download waits instead of failing halfway.
        keep_free_bytes=get_settings().health.min_free_disk_mb * 1024 * 1024,
        media_lane=(f"source:{media_source.id}", streams) if (streams := media_source.download_streams) else None,
    )


def _raise_if_access_required(source: Source, *, slug: str, url: str, title: str) -> None:
    """A Source that gives no media for an episode may only give it to members: say so, so that the
    episode is locked instead of retried."""
    try:
        access = source.current_access(slug=slug, url=url)
    except Exception:
        logger.info("Could not ask %s which access '%s' needs", source.name, title, exc_info=True)
        return
    if access is not None:
        found = link_access(source.id, url, access)
        label = found.label if found else "an access VODLoft does not have"
        raise AccessRequiredError(f"{source.name} only gives '{title}' with {label}", access)


def _store_episode_media(session: Session, media_id: int, detail) -> None:
    """Store the media links the Source just gave for an episode."""
    current = session.get(Episode, media_id)
    if current is None:
        raise DownloadCanceled("Episode was deleted during preparation")
    current.video_url, current.audio_url = detail.video_url, detail.audio_url


def _store_movie_extra_metadata(session: Session, media_id: int, metadata) -> None:
    current = session.get(MovieExtra, media_id)
    if current is None:
        raise DownloadCanceled("Movie extra was deleted during preparation")
    update_movie_extra_source_metadata(current.source, metadata)
