"""Video stills: YouTube's in their widest form, and a frame of the video when it has none, on any Site.

yt-dlp often names a video's hqdefault or sddefault still. Those are 4:3 frames, so a 16:9 video gets
black bars inside the picture. maxresdefault is the 16:9 still, but YouTube only makes it for videos
uploaded in high resolution, so it is used only when YouTube serves it.
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from config import get_settings
from downloader import budget
from downloader.ytdlp import error_message
from .. import ytdlp_runner as runner
from .sites import cookies_for

logger = logging.getLogger(__name__)

_STILL = re.compile(
    r"^(?P<base>https?://i\d?\.ytimg\.com/vi(?P<webp>_webp)?/[\w-]{11}/)(?:hq|sd|mq)?default\.(?:jpg|webp)(?:\?.*)?$"
)
# What a Site answers for a picture it does not have: YouTube for a still it never made (with a grey placeholder),
# X for the picture of a video it no longer serves.
_NOT_THERE = frozenset({404, 410})
# ffmpeg opens a picture's address only over the web: a site's metadata names the picture, and ffmpeg would otherwise
# also read a file on the server, or a playlist that names one.
_WEB_ADDRESS = re.compile(r"^https?://", re.IGNORECASE)
_WEB_PROTOCOLS = "http,https,tcp,tls"
# A playlist's own picture, which the playlist's owner uploaded.
_PLAYLIST_PICTURE = re.compile(r"^https?://i\d?\.ytimg\.com/s_p/")
_TIMEOUT_SECONDS = 5
# A 720p stream is sharp enough for a card, and its first seconds are small.
_FRAME_FORMAT = "bv*[height<=720]/b[height<=720]/wv*/w"
_FRAME_SECONDS = 4
_FRAME_TIMEOUT_SECONDS = 120
# A channel can list hundreds of playlists, each with a still to check. One connection per thread, kept open, answers
# a check in a tenth of the time a new connection takes, and several threads check a channel's stills together.
_connections = threading.local()
_checks = ThreadPoolExecutor(16, thread_name_prefix="still-check")


def _head(url: str):
    """A Site's answer to a HEAD request, over this thread's open connection."""
    session = getattr(_connections, "session", None)
    if session is None:
        session = _connections.session = requests.Session()
    return session.head(url, timeout=_TIMEOUT_SECONDS, allow_redirects=True)


def widest_still(url: str | None) -> str | None:
    """The maxresdefault still for a YouTube still URL when YouTube has one; any other URL as given."""
    match = _STILL.match(url or "")
    if match is None:
        return url
    candidate = f"{match['base']}maxresdefault.{'webp' if match['webp'] else 'jpg'}"
    try:
        response = _head(candidate)
    except requests.RequestException:
        return url
    return candidate if response.status_code == 200 else url


def widest_stills(urls: Sequence[str | None]) -> list[str | None]:
    """``widest_still`` of each URL, in the same order, with YouTube asked about several at once."""
    if sum(1 for url in urls if _STILL.match(url or "")) < 2:
        return [widest_still(url) for url in urls]
    return list(_checks.map(widest_still, urls))


def served(url: str | None) -> bool:
    """Whether YouTube serves a playlist's own picture at this link. YouTube lists sizes of it that it never made, such
    as maxresdefault, and answers those, like a link without its signature, with a grey placeholder and HTTP 404.
    Any other picture is taken as it is."""
    if not url:
        return False
    if _PLAYLIST_PICTURE.match(url) is None:
        return True
    try:
        response = _head(url)
    except requests.RequestException:
        return True
    return response.status_code != 404


def first_served(urls: Sequence[str | None]) -> str | None:
    """The first of these pictures YouTube serves, or None."""
    return next((url for url in urls if url and served(url)), None)


def still_missing(url: str | None) -> bool:
    """Whether a video has no picture: none at all, or a link to one its Site does not serve, such as a YouTube still
    YouTube never made. A Site that can't be asked, or refuses a HEAD request, is taken to serve it.
    """
    if not url:
        return True
    if not _WEB_ADDRESS.match(url):
        return False
    try:
        response = _head(url)
    except requests.RequestException:
        return False
    return response.status_code in _NOT_THERE


def as_jpeg(url: str) -> bytes | None:
    """A JPEG of the picture at ``url``, whatever kind of picture it is, or None when it can't be read."""
    if not _WEB_ADDRESS.match(url):
        logger.warning("Not keeping the picture %s, because it is not a web address", url)
        return None
    ffmpeg_program = shutil.which(get_settings().download_settings.ffmpeg_path)
    if ffmpeg_program is None:
        logger.warning("Not keeping the picture %s, because ffmpeg is not installed", url)
        return None
    try:
        result = subprocess.run(
            [ffmpeg_program, "-nostdin", "-loglevel", "error", "-protocol_whitelist", _WEB_PROTOCOLS, "-i", url, "-frames:v", "1", "-q:v", "2", "-f", "image2", "-c:v", "mjpeg", "pipe:1"],
            capture_output=True, timeout=_FRAME_TIMEOUT_SECONDS, check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning("Not keeping the picture %s, because ffmpeg took too long", url)
        return None
    if result.returncode != 0 or not result.stdout:
        logger.warning("Could not keep the picture %s: %s", url, result.stderr.decode(errors="replace").strip()[-300:])
        return None
    budget.spend(len(result.stdout))
    return result.stdout


def first_frame(url: str, reach: tuple[str, ...] = ()) -> bytes | None:
    """A JPEG of the start of a video, like the still YouTube makes itself.

    YouTube refuses a stream URL that ffmpeg opens on its own, so yt-dlp
    downloads only the first seconds. ffmpeg keeps the frame that best
    represents them, so a fade in from black does not become the picture.
    ``reach`` is what yt-dlp is told on every run for the video's Site.
    """
    ffmpeg = get_settings().download_settings.ffmpeg_path
    ffmpeg_program = shutil.which(ffmpeg)
    if ffmpeg_program is None:
        logger.warning("Not taking a frame of %s, because ffmpeg is not installed", url)
        return None
    with tempfile.TemporaryDirectory(prefix="vodloft-frame-") as directory:
        clip = Path(directory) / "start.mp4"
        try:
            with runner.signed_in_with(cookies_for(url)) as cookies:
                result = subprocess.run(
                    [
                        *runner.command(cookies=cookies), *reach, "--no-playlist", "--no-progress",
                        "--ffmpeg-location", ffmpeg_program,
                        "-f", _FRAME_FORMAT, "--download-sections", f"*0-{_FRAME_SECONDS}",
                        "--merge-output-format", "mp4", "-o", str(clip), "--", url,
                    ],
                    capture_output=True, text=True, timeout=_FRAME_TIMEOUT_SECONDS, check=False,
                )
        except subprocess.TimeoutExpired:
            logger.warning("Not taking a frame of %s, because yt-dlp took too long", url)
            return None
        if result.returncode != 0 or not clip.is_file():
            logger.warning("Not taking a frame of %s: %s", url, error_message(result.stderr))
            return None
        try:
            result = subprocess.run(
                [
                    ffmpeg_program, "-nostdin", "-loglevel", "error", "-i", str(clip),
                    "-vf", "thumbnail,scale='min(1280,iw)':-2", "-frames:v", "1", "-q:v", "3",
                    "-f", "image2", "-c:v", "mjpeg", "pipe:1",
                ],
                capture_output=True, timeout=_FRAME_TIMEOUT_SECONDS, check=False,
            )
        except subprocess.TimeoutExpired:
            logger.warning("Not taking a frame of %s, because ffmpeg took too long", url)
            return None
    if result.returncode != 0 or not result.stdout:
        logger.warning("Not taking a frame of %s: %s", url, result.stderr.decode(errors="replace").strip()[-300:])
        return None
    budget.spend(len(result.stdout))
    return result.stdout
