"""The streams a feed plays of a YouTube video, picked from yt-dlp's info for it by YouTube's own formats."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

from ...contract import LiveStream, MediaStream, MediaTracks

# The formats a feed can pass on as they are: YouTube's M4A audio, and its one MP4 with sound (360p).
_READY_AUDIO_FORMAT = "140"
# The sound of YouTube's live streams is AAC, which yt-dlp does not say.
_LIVE_AUDIO_CODECS = "mp4a.40.2"
_READY_VIDEO_FORMAT = "18"
_DIRECT_PROTOCOLS = {"http", "https"}


def _direct(entry: dict) -> bool:
    """A format VODLoft can fetch with plain HTTP range requests: no playlist, no DRM, no storyboard."""
    return (
        isinstance(entry, dict) and bool(entry.get("url")) and entry.get("protocol") in _DIRECT_PROTOCOLS
        and not entry.get("has_drm") and entry.get("format_note") != "storyboard"
    )


def _expires_at(url: str) -> float | None:
    """When a googlevideo URL stops working, from its own ``expire`` parameter."""
    values = parse_qs(urlsplit(url).query).get("expire")
    try:
        return float(values[0]) if values else None
    except ValueError:
        return None


def _media_stream(entry: dict, *, ready: bool) -> MediaStream:
    size = entry.get("filesize")
    codecs = [entry.get(kind) for kind in ("vcodec", "acodec") if (entry.get(kind) or "none") != "none"]
    bitrate = entry.get("tbr") or entry.get("abr")
    return MediaStream(
        url=entry["url"], headers=dict(entry.get("http_headers") or {}), expires_at=_expires_at(entry["url"]),
        size_bytes=int(size) if isinstance(size, (int, float)) and size > 0 else None, ready=ready,
        codecs=",".join(codecs) or None, bitrate=int(bitrate * 1000) if bitrate else None,
        width=entry.get("width"), height=entry.get("height"),
    )


def _original_language(entries: list[dict]) -> dict | None:
    """A video with dubbed audio lists each format once per language, as 140-0, 140-1 and so on, and
    also as 140-drc with its loudness evened out. Take the original language as it was made."""
    versions = [entry for entry in entries if not str(entry.get("format_id")).endswith("-drc")]
    return max(versions, key=lambda entry: entry.get("language_preference") or 0, default=None)


def stream_of(info: dict, *, audio: bool) -> MediaStream | None:
    """The stream a feed plays from yt-dlp's info for a video.

    Audio is YouTube's M4A when it is offered, and otherwise the best audio for VODLoft to
    transcode. Video is only the MP4 that already has sound in it.
    """
    formats = [entry for entry in info.get("formats") or [] if _direct(entry)]
    wanted = _READY_AUDIO_FORMAT if audio else _READY_VIDEO_FORMAT
    ready = _original_language([entry for entry in formats if str(entry.get("format_id")).split("-")[0] == wanted])
    if ready is not None:
        return _media_stream(ready, ready=True)
    if not audio:
        return None
    sound_only = [
        entry for entry in formats
        if (entry.get("vcodec") or "none") == "none" and (entry.get("acodec") or "none") != "none"
        and not str(entry.get("format_id")).endswith("-drc")
    ]
    if not sound_only:
        return None
    best = max(sound_only, key=lambda entry: (entry.get("language_preference") or 0, entry.get("abr") or entry.get("tbr") or 0))
    return _media_stream(best, ready=False)


def tracks_of(info: dict, heights: Sequence[int]) -> MediaTracks | None:
    """The H.264 video without sound at each of ``heights`` that YouTube has, and the M4A audio, from
    yt-dlp's info for a video. None without audio or video."""
    formats = [entry for entry in info.get("formats") or [] if _direct(entry)]
    audio = _original_language([
        entry for entry in formats if str(entry.get("format_id")).split("-")[0] == _READY_AUDIO_FORMAT
    ])
    video = []
    for height in sorted(heights, reverse=True):
        candidates = [
            entry for entry in formats
            if entry.get("height") == height and entry.get("ext") == "mp4" and (entry.get("acodec") or "none") == "none"
            and str(entry.get("vcodec") or "").startswith("avc1")
        ]
        best = max(candidates, key=lambda entry: entry.get("tbr") or 0, default=None)
        if best is not None:
            video.append(_media_stream(best, ready=False))
    if audio is None or not video:
        return None
    return MediaTracks(video=tuple(video), audio=_media_stream(audio, ready=True))


def _live_playlist(entry: dict) -> bool:
    return isinstance(entry, dict) and bool(entry.get("url")) and "m3u8" in str(entry.get("protocol") or "") and not entry.get("has_drm")


def live_of(info: dict, heights: Sequence[int]) -> LiveStream | None:
    """The HLS playlists of a video while it is live, from yt-dlp's info: one per resolution up to the
    highest of ``heights``, and the sound when YouTube lists it apart from the video. None when the
    video is not live."""
    if info.get("live_status") != "is_live":
        return None
    playlists = [entry for entry in info.get("formats") or [] if _live_playlist(entry)]
    best: dict[int, dict] = {}
    for entry in playlists:
        height = entry.get("height") or 0
        if (entry.get("vcodec") or "none") == "none" or not height or height > max(heights):
            continue
        if height not in best or (entry.get("tbr") or 0) > (best[height].get("tbr") or 0):
            best[height] = entry
    video = [_media_stream(best[height], ready=True) for height in sorted(best, reverse=True)]
    if not video:
        return None
    if all((best[height].get("acodec") or "none") != "none" for height in best):
        return LiveStream(video=tuple(video))
    # YouTube lists the sound of most live streams apart, as 233 and 234 without a codec or bitrate:
    # the higher number is the better one.
    sound = max(
        (entry for entry in playlists if entry.get("vcodec") == "none" and entry.get("acodec") != "none"),
        key=lambda entry: (entry.get("language_preference") or 0, entry.get("tbr") or entry.get("abr") or 0, str(entry.get("format_id"))),
        default=None,
    )
    if sound is None:
        return None
    audio = _media_stream(sound, ready=True)
    if audio.codecs is None:
        audio = replace(audio, codecs=_LIVE_AUDIO_CODECS)
    return LiveStream(video=tuple(video), audio=audio)
