from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import inspect
from sqlalchemy.orm.attributes import set_committed_value

from backend.services.video_cache import (
    VideoCacheError,
    get_cached_mp4_path,
    joins_mp4,
    mark_used,
    prepare_cached_mp4,
    stream_height,
)
from .source_stream import episode_stream, proxy_response
from .source_live import live_audio_response, live_master_response, live_part_response, live_playlist_response
from .source_tracks import (
    EpisodeRef,
    join_in_background,
    joined_mp4,
    joined_mp4_response,
    master_playlist_response,
    note_file_streamed,
    track_part_response,
    track_playlist_response,
    track_redirect_response,
)
from .service import enclosure_kind, feed_picture_collection, podcast_chapters, render_rss_feed
from backend.services.stream_episodes import (
    can_stream_from_source,
    get_local_download_for_episode,
    get_local_hls_master,
    get_source_stream_url,
    get_stream_episode,
    get_stream_profile_by_token,
    keeps_site_stream,
    remember_live_episode_handoff,
)
from backend.api.basic_auth import basic_credentials, sign_in_needed
from backend.app import db_session
from backend.services.stream_tokens import profile_signs_in
from backend.db.core import run_write_transaction
from backend.types.episode_types import EpisodePublishStatus
from backend.types.local_media_profile_types import PREFERRED_FORMAT_HEIGHTS
from backend.types.stream_profile_types import StreamMediaKind, StreamProfileType
from backend.services.collection_cookies import uses_cookies
from backend.services.demo import SAMPLE_FILES, SampleKind, sample_file, sample_folder
from backend.utils.feed_urls import request_base_url
from config.demo import demo_mode
from backend.services.collection_pictures import own_picture_name
from backend.services.thumbnails import thumbnail_file
from backend.services.sites import episode_site
from backend.services.stream_profile_sites import episode_settings
from downloader import hls_asset_root
from sources import Feature, StreamMethod, get_source
from task_manager.tasks.workers.file_watcher.service import resolve_media_download_file


router = APIRouter(prefix="/feeds", tags=["Feeds"])

_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
}


def _temporary_stream_redirect(url: str, *, head_only: bool = False) -> Response:
    headers = {"Location": url, **_NO_CACHE_HEADERS}
    if head_only:
        return Response(status_code=302, headers=headers)
    return RedirectResponse(url, status_code=302, headers=_NO_CACHE_HEADERS)


def _rss_response(xml: bytes, *, head_only: bool = False) -> Response:
    return Response(
        content=b"" if head_only else xml,
        media_type="application/rss+xml; charset=utf-8",
        headers={
            **_NO_CACHE_HEADERS,
            "Content-Length": str(len(xml)),
        },
    )


def _cached_mp4_head_response(file_path: Path | None, *, filename: str) -> Response:
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": f'inline; filename="{filename}"',
        **_NO_CACHE_HEADERS,
    }
    if file_path is not None:
        headers["Content-Length"] = str(file_path.stat().st_size)

    response = Response(content=b"", media_type="video/mp4", headers=headers)
    if file_path is None and "content-length" in response.headers:
        # Response adds Content-Length: 0 for the empty body; an uncached file has no known size.
        del response.headers["content-length"]
    return response


def _stream_profile(s, profile_type: str, token: str):
    """The stream profile of this type whose media addresses carry this token."""
    try:
        kind = StreamProfileType(profile_type)
    except ValueError:
        raise HTTPException(status_code=404, detail="Feed not found") from None
    return get_stream_profile_by_token(s, token, kind)


def _require_media(profile, episode, kind: StreamMediaKind, what: str) -> None:
    """Refuse media the profile doesn't serve of the episode, by the settings of the episode's Site."""
    if kind not in profile.media_kinds(episode_settings(profile, episode)):
        raise HTTPException(status_code=404, detail=f"{what} is not enabled for this feed")


def _episode_ref(episode) -> EpisodeRef:
    return EpisodeRef(uuid=episode.uuid, url=episode.sharing_url, use_cookies=uses_cookies(episode.collection),
        ytdlp_options=episode.collection.ytdlp_option_texts,
    )


def _profile_stream_height(profile, episode, site) -> int | None:
    return stream_height(site, PREFERRED_FORMAT_HEIGHTS.get(episode_settings(profile, episode).preferred_format))


def _proxies(profile, episode, site) -> bool:
    """Whether the profile passes the Site's stream of the episode on through VODLoft."""
    return episode_settings(profile, episode).proxy_source_stream or not site.stream_proxy_choice


def _site_video_mp4(source, profile, episode, request: Request) -> Response:
    """The episode's MP4 from a Site whose episodes are listed, such as YouTube: joined from its tracks
    when the feed's resolution needs that and it is ready, and otherwise the Site's own MP4 with sound."""
    site = episode_site(episode)
    height = _profile_stream_height(profile, episode, site)
    head_only = request.method == "HEAD"
    filename = f"{episode.slug}.mp4"
    if joins_mp4(site, height):
        joined = joined_mp4(episode.uuid, height)
        if joined is not None:
            return joined_mp4_response(joined, filename=filename)
        join_in_background(source, _episode_ref(episode), height)
        note_file_streamed(episode.uuid)
    if _proxies(profile, episode, site):
        return proxy_response(
            source, episode, audio=False, media_type="video/mp4", filename=filename,
            range_header=request.headers.get("range"), head_only=head_only,
        )
    stream = episode_stream(source, episode, audio=False)
    if stream is None:
        raise HTTPException(status_code=404, detail=f"No {source.name} video stream for this episode")
    return _temporary_stream_redirect(stream.url, head_only=head_only)


def _media_type(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix == ".m3u8":
        return "application/x-mpegURL"
    if suffix == ".ts":
        return "video/mp2t"
    if suffix == ".vtt":
        return "text/vtt"
    return mimetypes.guess_type(path.name)[0]


def _demo_sample(request: Request, kind: SampleKind) -> Response:
    """The demo plays its sample in place of the Site's video: it streams nothing from a Site."""
    return _temporary_stream_redirect(
        f"{request_base_url(request)}/feeds/demo/{SAMPLE_FILES[kind]}", head_only=request.method == "HEAD",
    )


def _not_in_demo() -> HTTPException:
    return HTTPException(status_code=404, detail="The VODLoft demo streams nothing from a Site")


def _not_streamed(episode, media: str) -> HTTPException:
    site = episode_site(episode)
    reason = "this feed does not stream episodes" if site.streams else f"{site.name} cannot stream episodes"
    return HTTPException(status_code=404, detail=f"No local {media} is available and {reason}")


def _save_feed_state(s) -> None:
    """Store what reading a feed changed, such as the live episodes it hands off, in a short write of its own.

    The request keeps reading with ``s``, which stays a read session.
    """
    changes = []
    for item in list(s.dirty):
        state = inspect(item)
        values = {attr.key: attr.value for attr in state.attrs if attr.history.has_changes()}
        if not values:
            continue
        changes.append((type(item), state.identity, values))
        for key, value in values.items():
            set_committed_value(item, key, value)
    if not changes:
        return

    def work(w) -> None:
        for model, identity, values in changes:
            stored = w.get(model, identity)
            if stored is not None:
                for key, value in values.items():
                    setattr(stored, key, value)

    run_write_transaction(work, concurrent=True)


def _resolved_download_path(s, download) -> Path | None:
    if download is None:
        return None
    return resolve_media_download_file(
        s,
        download,
        release_read_transaction=True,
    )


def _local_file(s, profile, episode, *, kind: StreamMediaKind, version: str | None) -> Path | None:
    """The downloaded file a media address serves, if any. An address that played the episode from its Site keeps
    doing so after the episode is downloaded, as the app playing it knows that file and not the download."""
    if keeps_site_stream(profile, episode, version):
        return None
    return _resolved_download_path(s, get_local_download_for_episode(s, profile, episode, kind=kind))


@router.api_route("/demo/{asset_path:path}", methods=["GET", "HEAD"])
def demo_sample(asset_path: str):
    """The demo's sample video, sound and HLS bundle, which its feeds play in place of a Site's video."""
    if not demo_mode():
        raise HTTPException(status_code=404, detail="Not found")
    kind = next((kind for kind, name in SAMPLE_FILES.items() if name == asset_path), None)
    if kind is not None:
        candidate = sample_file(kind)
    else:
        sample_file("hls")
        root = hls_asset_root(sample_folder() / SAMPLE_FILES["hls"]).resolve()
        # The bundle's master lists its playlists under hls/, as a downloaded bundle's does.
        candidate = (root / asset_path.removeprefix("hls/")).resolve()
        if not asset_path.startswith("hls/") or not candidate.is_relative_to(root) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(
        candidate, filename=candidate.name, content_disposition_type="inline",
        media_type=_media_type(candidate), headers=_NO_CACHE_HEADERS,
    )


@router.api_route("/rss/{token}/{collection_slug}.xml", methods=["GET", "HEAD"])
def rss_feed(token: str, collection_slug: str, request: Request):
    with db_session() as s:
        profile = get_stream_profile_by_token(s, token, StreamProfileType.RSS)
        # A feed that requires signing in asks for its user name and password. The episodes, pictures and chapters
        # in it open by the token in their addresses, as not every podcast app signs in again for those.
        credentials = basic_credentials(request)
        if profile.require_sign_in and (credentials is None or not profile_signs_in(profile, *credentials)):
            raise sign_in_needed("feed")
        xml = render_rss_feed(s, request, profile)
        _save_feed_state(s)
    return _rss_response(xml, head_only=request.method == "HEAD")


@router.api_route("/rss/{token}/thumbnails/{name}", methods=["GET", "HEAD"])
def feed_picture(token: str, name: str):
    """The picture the user gave the feed's custom collection, which podcast apps load without signing in."""
    with db_session() as s:
        profile = get_stream_profile_by_token(s, token, StreamProfileType.RSS)
        pictured = feed_picture_collection(profile)
        shown = pictured is not None and own_picture_name(pictured) == name
        s.rollback()
    path = thumbnail_file(name) if shown else None
    if path is None:
        raise HTTPException(status_code=404, detail="This feed has no such picture")
    # Each new picture gets a new name, so the old one can be kept.
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})


@router.api_route("/rss/{token}/episodes/{episode_slug}/chapters.json", methods=["GET", "HEAD"])
def episode_chapters(token: str, episode_slug: str, request: Request):
    """The chapters of the file a feed item plays, as podcast apps read them (Podcasting 2.0 chapters)."""
    with db_session() as s:
        profile = get_stream_profile_by_token(s, token, StreamProfileType.RSS)
        episode = get_stream_episode(s, profile, episode_slug)
        kind = enclosure_kind(episode_settings(profile, episode))
        chapters = podcast_chapters(get_local_download_for_episode(s, profile, episode, kind=kind))
        _save_feed_state(s)
    if chapters is None:
        raise HTTPException(status_code=404, detail="This episode has no chapters")
    if request.method == "HEAD":
        return Response(media_type="application/json+chapters", headers=_NO_CACHE_HEADERS)
    return Response(
        chapters.model_dump_json(by_alias=True), media_type="application/json+chapters", headers=_NO_CACHE_HEADERS,
    )


@router.api_route("/{profile_type}/{token}/episodes/{episode_slug}", methods=["GET", "HEAD"])
def episode_media(profile_type: str, token: str, episode_slug: str, request: Request):
    """Keep previously published generic media URLs usable after the stable split."""
    with db_session() as s:
        profile = _stream_profile(s, profile_type, token)
        episode = get_stream_episode(s, profile, episode_slug)
        _save_feed_state(s)
        audio_primary = profile.media_kinds(episode_settings(profile, episode))[0] == "audio"

    suffix = "audio.m4a" if audio_primary else "video.mp4"
    target = f"{str(request.url).rstrip('/')}/{suffix}"
    headers = {"Location": target, **_NO_CACHE_HEADERS}
    if request.method == "HEAD":
        return Response(status_code=307, headers=headers)
    return RedirectResponse(target, status_code=307, headers=_NO_CACHE_HEADERS)


@router.api_route(
    "/{profile_type}/{token}/episodes/{episode_slug}/audio.m4a",
    methods=["GET", "HEAD"],
)
def episode_audio(profile_type: str, token: str, episode_slug: str, request: Request, v: str | None = None):
    with db_session() as s:
        profile = _stream_profile(s, profile_type, token)
        episode = get_stream_episode(s, profile, episode_slug)
        _save_feed_state(s)

        file_path = _local_file(s, profile, episode, kind="audio", version=v)
        if file_path is not None:
            return FileResponse(
                file_path,
                filename=file_path.name,
                content_disposition_type="inline",
                media_type="audio/mp4",
                headers=_NO_CACHE_HEADERS,
            )

        if not can_stream_from_source(profile, episode):
            raise _not_streamed(episode, "audio")
        if demo_mode():
            return _demo_sample(request, "audio")

        source = get_source(episode.source_key)
        if source.has(Feature.PAGE_STREAMS) and episode.publish_status == EpisodePublishStatus.LIVE.value:
            return live_audio_response(source, _episode_ref(episode), head_only=request.method == "HEAD")
        if source.has(Feature.PAGE_STREAMS):
            return proxy_response(
                source, episode, audio=True, media_type="audio/mp4", filename=f"{episode.slug}.m4a",
                range_header=request.headers.get("range"), head_only=request.method == "HEAD",
            )

        return _temporary_stream_redirect(
            get_source_stream_url(
                profile,
                episode,
                media_kind="audio",
            ),
            head_only=request.method == "HEAD",
        )


@router.api_route(
    "/{profile_type}/{token}/episodes/{episode_slug}/video.mp4",
    methods=["GET", "HEAD"],
)
def episode_video_mp4(profile_type: str, token: str, episode_slug: str, request: Request, v: str | None = None):
    with db_session() as s:
        profile = _stream_profile(s, profile_type, token)
        episode = get_stream_episode(s, profile, episode_slug)
        _require_media(profile, episode, "mp4", "MP4 video")
        _save_feed_state(s)
        if episode.publish_status == EpisodePublishStatus.LIVE.value:
            raise HTTPException(
                status_code=404,
                detail="Live video is available through the HLS enclosure only",
            )
        file_path = _local_file(s, profile, episode, kind="mp4", version=v)
        if file_path is not None and file_path.suffix.lower() == ".mp4":
            return FileResponse(
                file_path,
                filename=file_path.name,
                content_disposition_type="inline",
                media_type="video/mp4",
                headers=_NO_CACHE_HEADERS,
            )

        if not can_stream_from_source(profile, episode):
            raise _not_streamed(episode, "MP4 video")
        if demo_mode():
            return _demo_sample(request, "video")

        source = get_source(episode.source_key)
        if source.has(Feature.PAGE_STREAMS):
            return _site_video_mp4(source, profile, episode, request)

        episode_uuid = episode.uuid
        filename = f"{episode.slug}.mp4"
        cached_file = get_cached_mp4_path(episode_uuid)
        if request.method == "HEAD":
            return _cached_mp4_head_response(cached_file, filename=filename)

        if cached_file is None:
            source_url = get_source_stream_url(
                profile,
                episode,
                media_kind="video",
            )

    if cached_file is None:
        try:
            cached_file = prepare_cached_mp4(source_url, episode_uuid=episode_uuid)
        except VideoCacheError as error:
            raise HTTPException(status_code=error.status_code, detail=error.detail) from error
    else:
        mark_used(cached_file)

    return FileResponse(
        cached_file,
        filename=filename,
        content_disposition_type="inline",
        media_type="video/mp4",
        headers=_NO_CACHE_HEADERS,
    )


@router.api_route(
    "/{profile_type}/{token}/episodes/{episode_slug}/video.m3u8",
    methods=["GET", "HEAD"],
)
def episode_video_hls(profile_type: str, token: str, episode_slug: str, request: Request):
    with db_session() as s:
        profile = _stream_profile(s, profile_type, token)
        episode = get_stream_episode(s, profile, episode_slug)
        _require_media(profile, episode, "hls", "HLS video")
        _save_feed_state(s)
        download = get_local_download_for_episode(
            s,
            profile,
            episode,
            kind="hls",
        )
        file_path = _resolved_download_path(s, download)
        if file_path is not None and file_path.suffix.lower() == ".m3u8":
            return FileResponse(
                file_path,
                filename="video.m3u8",
                content_disposition_type="inline",
                media_type="application/x-mpegURL",
                headers=_NO_CACHE_HEADERS,
            )

        if not can_stream_from_source(profile, episode):
            raise _not_streamed(episode, "HLS video")
        site = episode_site(episode)
        if StreamMethod.HLS not in site.stream_methods:
            raise HTTPException(status_code=404, detail=f"{site.name} cannot stream episodes as HLS")
        if demo_mode():
            return _demo_sample(request, "hls")
        source = get_source(episode.source_key)
        if source.has(Feature.PAGE_STREAMS) and episode.publish_status == EpisodePublishStatus.LIVE.value:
            if request.method != "HEAD":
                remember_live_episode_handoff(profile, episode)
                _save_feed_state(s)
            return live_master_response(
                source, _episode_ref(episode), height=_profile_stream_height(profile, episode, site) or 0,
                head_only=request.method == "HEAD",
            )
        if source.has(Feature.PAGE_STREAMS):
            return master_playlist_response(
                source, _episode_ref(episode), height=_profile_stream_height(profile, episode, site) or 0,
                head_only=request.method == "HEAD",
            )

        source_url = get_source_stream_url(
            profile,
            episode,
            media_kind="video",
        )
        if request.method != "HEAD":
            remember_live_episode_handoff(profile, episode)
            _save_feed_state(s)

    return _temporary_stream_redirect(
        source_url,
        head_only=request.method == "HEAD",
    )


@router.api_route(
    "/{profile_type}/{token}/episodes/{episode_slug}/live/{name}",
    methods=["GET", "HEAD"],
)
def episode_live(profile_type: str, token: str, episode_slug: str, name: str, request: Request, u: str | None = None, s: str | None = None):
    """One of the live playlists of an episode of a Site whose episodes are listed, or a part of it,
    passed on for a feed that proxies its Site's video."""
    with db_session() as session:
        profile = _stream_profile(session, profile_type, token)
        episode = get_stream_episode(session, profile, episode_slug)
        _require_media(profile, episode, "hls", "HLS video")
        _save_feed_state(session)
        if not can_stream_from_source(profile, episode):
            raise _not_streamed(episode, "live video")
        if demo_mode():
            raise _not_in_demo()
        source = get_source(episode.source_key)
        if not source.has(Feature.PAGE_STREAMS):
            raise HTTPException(status_code=404, detail="No such playlist")
        site = episode_site(episode)
        proxy = _proxies(profile, episode, site)
        episode_ref = _episode_ref(episode)

    head_only = request.method == "HEAD"
    if name == "part":
        if not proxy or u is None or s is None:
            raise HTTPException(status_code=404, detail="No such part")
        return live_part_response(u, s, range_header=request.headers.get("range"), head_only=head_only)
    return live_playlist_response(source, episode_ref, name, part_base="part" if proxy else None, head_only=head_only)


@router.api_route(
    "/{profile_type}/{token}/episodes/{episode_slug}/tracks/{name}",
    methods=["GET", "HEAD"],
)
def episode_track(profile_type: str, token: str, episode_slug: str, name: str, request: Request):
    """A playlist of one of the video or audio tracks of a Site's HLS stream that VODLoft writes, or
    that track's bytes: passed on for a feed that proxies its Site's video, and otherwise a redirect
    to the Site with a fresh link."""
    with db_session() as s:
        profile = _stream_profile(s, profile_type, token)
        episode = get_stream_episode(s, profile, episode_slug)
        _require_media(profile, episode, "hls", "HLS video")
        _save_feed_state(s)
        if not can_stream_from_source(profile, episode):
            raise _not_streamed(episode, "HLS video")
        if demo_mode():
            raise _not_in_demo()
        source = get_source(episode.source_key)
        if not source.has(Feature.PAGE_STREAMS):
            raise HTTPException(status_code=404, detail="No such track")
        site = episode_site(episode)
        proxy = _proxies(profile, episode, site)
        episode_ref = _episode_ref(episode)

    head_only = request.method == "HEAD"
    if name.endswith(".m3u8"):
        return track_playlist_response(source, episode_ref, name, head_only=head_only)
    if not proxy:
        return track_redirect_response(source, episode_ref, name, head_only=head_only)
    return track_part_response(source, episode_ref, name, range_header=request.headers.get("range"), head_only=head_only)


@router.api_route(
    "/{profile_type}/{token}/episodes/{episode_slug}/hls/{asset_path:path}",
    methods=["GET", "HEAD"],
)
def episode_hls_asset(
    profile_type: str,
    token: str,
    episode_slug: str,
    asset_path: str,
):
    with db_session() as s:
        profile = _stream_profile(s, profile_type, token)
        master_path = get_local_hls_master(s, profile, episode_slug)
        if master_path is None:
            raise HTTPException(status_code=404, detail="Local HLS video is not available")

        root = hls_asset_root(master_path).resolve()
        candidate = (root / asset_path).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="HLS asset not found")

    media_type = _media_type(candidate)

    return FileResponse(
        candidate,
        filename=candidate.name,
        content_disposition_type="inline",
        media_type=media_type,
    )
