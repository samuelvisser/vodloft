from __future__ import annotations

import json
import math
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from collections.abc import Mapping, Sequence
from typing import Optional

from .errors import DownloadCanceled, DownloadError, FfmpegNotFoundError
from .language_codes import mp4_language_code
from .models import CancelCheck, Chapter

logger = logging.getLogger(__name__)

# How many of the last (non-boilerplate) output lines to surface in the
# raised error / stored error_message.
_ERROR_TAIL_LINES = 15

# ffmpeg always prints these before touching the actual input/output, and
# they carry no diagnostic value for a remux failure: the "configuration:"
# line alone is routinely 600-900+ characters (every --enable-lib flag the
# binary was built with), so on a build with a large config, keeping it in
# the tail can by itself fill (and overflow) the entire error budget before
# the line that actually explains the failure. Drop them outright rather
# than count on the tail window happening to be short enough to exclude them.
_FFMPEG_BANNER_PREFIXES = (
    "ffmpeg version",
    "built with",
    "configuration:",
    "libavutil",
    "libavcodec",
    "libavformat",
    "libavdevice",
    "libavfilter",
    "libswscale",
    "libswresample",
)


def ffmpeg_available(ffmpeg_path: str = "ffmpeg") -> bool:
    """Whether the given ffmpeg binary can be found on PATH (or is an existing file)."""
    return shutil.which(ffmpeg_path) is not None


_DURATION = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")
_DURATION_TIMEOUT_SECONDS = 60


def media_duration(media_path: str, *, ffmpeg_path: str = "ffmpeg") -> float | None:
    """The length of a media file, or of a local HLS playlist, in seconds; None when ffmpeg cannot tell."""
    if not ffmpeg_available(ffmpeg_path):
        return None
    try:
        # Without an output, ffmpeg only describes its input, and exits with an error for the missing output.
        result = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-nostdin", "-i", media_path],
            capture_output=True, text=True, errors="replace", timeout=_DURATION_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.warning("Could not tell the length of %s", media_path, exc_info=True)
        return None
    found = _DURATION.search(result.stderr)
    if found is None:
        return None
    hours, minutes, seconds = found.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def media_chapters(media_path: str, *, ffmpeg_path: str = "ffmpeg") -> tuple[Chapter, ...] | None:
    """The chapters a media file holds, in order; None when ffprobe, next to ffmpeg, cannot tell."""
    ffprobe = _ffprobe_beside(ffmpeg_path)
    if ffprobe is None:
        return None
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_chapters", "-of", "json", media_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=_DURATION_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            return None
        found = json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        logger.warning("Could not read the chapters of %s", media_path, exc_info=True)
        return None
    chapters = []
    for number, chapter in enumerate(found.get("chapters") or [], start=1):
        try:
            start, end = float(chapter["start_time"]), float(chapter["end_time"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(start) and math.isfinite(end)) or end <= start:
            continue
        title = str((chapter.get("tags") or {}).get("title") or "").strip()
        chapters.append(Chapter(title or f"Chapter {number}", round(start, 3), round(end, 3)))
    return tuple(sorted(chapters, key=lambda chapter: chapter.start))


def has_attached_picture(media_path: str, *, ffmpeg_path: str = "ffmpeg") -> bool:
    """Whether the media file carries artwork, such as an MP4's cover."""
    try:
        result = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-nostdin", "-i", media_path],
            capture_output=True, text=True, errors="replace", timeout=_DURATION_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.warning("Could not tell whether %s has artwork", media_path, exc_info=True)
        return False
    return "(attached pic)" in result.stderr


_STREAM = re.compile(r"Stream #0:(\d+)\S*: (\w+):")


def picture_streams(media_path: str, *, ffmpeg_path: str = "ffmpeg") -> tuple[list[int], bool]:
    """The streams of a media file that are its artwork, and whether it has video besides them."""
    try:
        result = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-nostdin", "-i", media_path],
            capture_output=True, text=True, errors="replace", timeout=_DURATION_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DownloadError(f"Could not read the streams of {media_path}") from exc
    pictures, video = [], False
    for line in result.stderr.splitlines():
        found = _STREAM.search(line)
        if found is None or found.group(2) != "Video":
            continue
        if "(attached pic)" in line:
            pictures.append(int(found.group(1)))
        else:
            video = True
    return pictures, video


def convert_picture(
    source: str, dest_path: str, *, ffmpeg_path: str = "ffmpeg", should_cancel: Optional[CancelCheck] = None,
) -> None:
    """Save the picture at ``source``, a web address or a file, as the kind of picture ``dest_path`` names, such as a
    JPEG for ``.jpg``."""
    if not ffmpeg_available(ffmpeg_path):
        raise FfmpegNotFoundError(f"ffmpeg binary '{ffmpeg_path}' not found on PATH")
    part_path = dest_path + ".part"
    image_format = {".png": "png", ".webp": "webp"}.get(Path(dest_path).suffix.lower(), "mjpeg")
    command = [
        ffmpeg_path, "-y", "-nostdin", "-loglevel", "error", "-i", source, "-frames:v", "1",
        *(("-q:v", "2") if image_format == "mjpeg" else ()), "-c:v", image_format if image_format != "webp" else "libwebp",
        "-f", "image2", part_path,
    ]
    try:
        result = (_run_cancellable(command, should_cancel) if should_cancel is not None
                  else subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace"))
        if result.returncode != 0:
            raise DownloadError(f"Could not read the picture {source}: {_tail_lines(result.stdout)}")
        os.replace(part_path, dest_path)
    except BaseException:
        _remove_quietly(part_path)
        raise


# An MP4 with artwork keeps its tags in MP4's own atoms (see embed_media), which have no place for the other tags
# VODLoft writes, and keep media_type as a number.
_MP4_ATOM_TAGS = frozenset({
    "title", "description", "comment", "album", "track", "show", "artist", "album_artist", "date", "season_number",
    "episode_id", "episode_sort", "genre",
})
# The tags a format has no place for: ffmpeg leaves them out of the file.
_DROPPED_TAGS = {".flac": frozenset({"description"}), ".opus": frozenset({"description"})}


def has_embedded_tags(
    media_path: str, metadata: Mapping[str, str], *, cleared_metadata: tuple[str, ...] = (),
    ffmpeg_path: str = "ffmpeg",
) -> bool:
    """Whether the file has the tags ``embed_metadata`` would give it already: each tag of ``metadata``, apart from
    the ones its format has no place for, and none of ``cleared_metadata``. Reads only the file's header with
    ffprobe, next to ffmpeg; False when it cannot tell, so the tags are written."""
    probe = _probe_tags(media_path, ffmpeg_path=ffmpeg_path)
    if probe is None:
        return False
    tags, has_artwork = probe
    suffix = Path(media_path).suffix.lower()
    for key, value in metadata.items():
        # embed_media writes no empty tag, and the format keeps no tag it has no place for.
        if value and _keeps_tag(suffix, key.lower(), has_artwork=has_artwork) and tags.get(key.lower()) != value:
            return False
    return not any(tags.get(key.lower()) for key in cleared_metadata)


def _keeps_tag(suffix: str, key: str, *, has_artwork: bool) -> bool:
    if suffix in {".mp4", ".m4a", ".m4v"} and has_artwork:
        return key in _MP4_ATOM_TAGS
    return key not in _DROPPED_TAGS.get(suffix, frozenset())


def _probe_tags(media_path: str, *, ffmpeg_path: str) -> tuple[dict[str, str], bool] | None:
    """The tags of the file, by lowercase name, and whether it carries artwork; None when ffprobe cannot tell. An
    Opus file keeps its tags on its sound stream."""
    ffprobe = _ffprobe_beside(ffmpeg_path)
    if ffprobe is None:
        return None
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format_tags:stream_tags:stream_disposition=attached_pic",
             "-of", "json", media_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=_DURATION_TIMEOUT_SECONDS,
        )
        if result.returncode != 0:
            return None
        found = json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        logger.warning("Could not read the tags of %s", media_path, exc_info=True)
        return None
    streams = found.get("streams") or []
    if Path(media_path).suffix.lower() == ".opus":
        source = next((stream.get("tags") or {} for stream in streams), {})
    else:
        source = found.get("format", {}).get("tags") or {}
    tags = {str(key).lower(): str(value) for key, value in source.items()}
    has_artwork = any((stream.get("disposition") or {}).get("attached_pic") for stream in streams)
    return tags, has_artwork


def _ffprobe_beside(ffmpeg_path: str) -> str | None:
    """ffprobe, which comes with ffmpeg: in the same folder as a configured ffmpeg, or on PATH."""
    path = Path(ffmpeg_path)
    name = path.name.replace("ffmpeg", "ffprobe") if "ffmpeg" in path.name else "ffprobe"
    return shutil.which(str(path.with_name(name)) if path.parent != Path() else name)


def remux_to_mp4(
        src_path: str,
        dest_path: str,
        *,
        ffmpeg_path: str = "ffmpeg",
        should_cancel: Optional[CancelCheck] = None,
) -> None:
    """Repackage a downloaded media file (e.g. raw HLS/MPEG-TS) into an MP4 container.

    This is a stream copy, not a re-encode: ffmpeg only rewrites the container,
    so it is fast and lossless. It exists because plain MPEG-TS output (what HLS
    segments concatenate into) plays poorly in most media players/servers
    compared to MP4. Writes to ``<dest_path>.part`` and renames on success.

    ``-f mp4`` forces the output muxer explicitly: ffmpeg otherwise picks it
    from the *output filename's own extension*, and the real destination
    write path here is ``<dest_path>.part`` (renamed into place only once
    the mux succeeds) - an extension ffmpeg can't map to any muxer at all,
    so without this it fails outright with "Unable to choose an output
    format" before ever touching a single frame.

    Two more flags address failure modes that show up once muxing actually
    starts: ``-fflags +genpts`` regenerates timestamps across the segment
    boundaries in a concatenated TS file (MP4 is far less forgiving of
    discontinuous/non-monotonic timestamps than TS is), and
    ``-bsf:a aac_adtstoasc`` converts ADTS-framed AAC audio (how HLS carries
    it) into the raw-AAC-in-esds form MP4 requires; without it, muxing AAC
    audio from TS into MP4 reliably fails. It is a no-op when there is no
    audio stream, and the HLS streams this remuxes carry AAC audio.
    """
    if not ffmpeg_available(ffmpeg_path):
        raise FfmpegNotFoundError(
            f"ffmpeg binary '{ffmpeg_path}' not found on PATH; install ffmpeg or disable "
            f"download_settings.remux_video_to_mp4"
        )

    part_path = dest_path + ".part"
    try:
        command = [
            ffmpeg_path, "-nostdin", "-y",
            "-fflags", "+genpts",
            "-i", src_path,
            "-c", "copy",
            "-bsf:a", "aac_adtstoasc",
            "-movflags", "+faststart",
            "-f", "mp4",
            part_path,
        ]
        result = (
            _run_cancellable(command, should_cancel)
            if should_cancel is not None
            else subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )
        )
        if result.returncode != 0:
            logger.error(
                "ffmpeg remux to mp4 failed (exit %s) for '%s' -> '%s':\n%s",
                result.returncode, src_path, dest_path, result.stdout,
            )
            raise DownloadError(
                f"ffmpeg remux to mp4 failed (exit {result.returncode}): {_tail_lines(result.stdout)}"
            )
        os.replace(part_path, dest_path)
    except BaseException:
        _remove_quietly(part_path)
        raise


def segment_as_hls(
        src_path: str,
        directory: Path,
        *,
        ffmpeg_path: str = "ffmpeg",
        should_cancel: Optional[CancelCheck] = None,
) -> None:
    """Write one track as ``media.mp4`` in ``directory`` and an HLS ``playlist.m3u8`` that lists its
    parts as byte ranges of that file. Nothing is encoded again: the parts start at the video's
    keyframes.

    The parts carry no edit list. A video whose first frame does not start at 0, as YouTube's do,
    would otherwise get one that begins with an empty edit, and Apple's players then show no picture
    while the sound plays.

    Only the picture and the sound are kept. A file yt-dlp wrote chapters into, such as for SponsorBlock marks, also
    has a chapter track, which ffmpeg would copy into every part as data that no player can use."""
    if not ffmpeg_available(ffmpeg_path):
        raise FfmpegNotFoundError(f"ffmpeg binary '{ffmpeg_path}' not found on PATH; ffmpeg is required for HLS downloads")
    command = [
        ffmpeg_path, "-nostdin", "-y", "-i", src_path, "-map", "0", "-map", "-0:d", "-map", "-0:s", "-map", "-0:t", "-c", "copy",
        "-f", "hls", "-hls_time", "6", "-hls_playlist_type", "vod",
        "-hls_segment_type", "fmp4", "-hls_flags", "single_file", "-hls_segment_options", "use_editlist=0",
        "-hls_segment_filename", str(directory / "media.mp4"), str(directory / "playlist.m3u8"),
    ]
    result = (
        _run_cancellable(command, should_cancel)
        if should_cancel is not None
        else subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    )
    if result.returncode != 0:
        logger.error("ffmpeg could not write HLS for '%s' (exit %s):\n%s", src_path, result.returncode, result.stdout)
        raise DownloadError(f"ffmpeg could not write HLS (exit {result.returncode}): {_tail_lines(result.stdout)}")


def convert_video_to_m4a(
        src_path: str,
        dest_path: str,
        *,
        ffmpeg_path: str = "ffmpeg",
        should_cancel: Optional[CancelCheck] = None,
) -> None:
    """Extract the first audio stream from video and package it as M4A.

    The source audio is stream-copied rather than re-encoded. The videos this
    converts carry AAC audio, so this preserves quality while discarding the video stream
    and writing a normal MP4/M4A container for audio-only profiles.
    """
    if not ffmpeg_available(ffmpeg_path):
        raise FfmpegNotFoundError(
            f"ffmpeg binary '{ffmpeg_path}' not found on PATH; ffmpeg is required "
            f"to convert a video fallback into M4A audio"
        )

    part_path = dest_path + ".part"
    try:
        command = [
            ffmpeg_path, "-nostdin", "-y",
            "-i", src_path,
            "-map", "0:a:0",
            "-vn",
            "-c:a", "copy",
            "-movflags", "+faststart",
            "-f", "mp4",
            part_path,
        ]
        result = (
            _run_cancellable(command, should_cancel)
            if should_cancel is not None
            else subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )
        )
        if result.returncode != 0:
            logger.error(
                "ffmpeg video-to-m4a conversion failed (exit %s) for '%s' -> '%s':\n%s",
                result.returncode, src_path, dest_path, result.stdout,
            )
            raise DownloadError(
                f"ffmpeg video-to-m4a conversion failed (exit {result.returncode}): {_tail_lines(result.stdout)}"
            )
        os.replace(part_path, dest_path)
    except BaseException:
        _remove_quietly(part_path)
        raise


def embed_thumbnail(
    media_path: str, thumbnail_path: str, *, audio_only: bool,
    ffmpeg_path: str = "ffmpeg", should_cancel: Optional[CancelCheck] = None,
) -> None:
    embed_media(media_path, thumbnail_path=thumbnail_path, audio_only=audio_only,
                ffmpeg_path=ffmpeg_path, should_cancel=should_cancel)


def embed_metadata(
    media_path: str, metadata: Mapping[str, str], *, cleared_metadata: tuple[str, ...] = (),
    ffmpeg_path: str = "ffmpeg", should_cancel: Optional[CancelCheck] = None,
) -> None:
    embed_media(media_path, metadata=metadata, cleared_metadata=cleared_metadata, ffmpeg_path=ffmpeg_path,
                should_cancel=should_cancel)


def embed_media(
    media_path: str, *, metadata: Mapping[str, str] | None = None,
    cleared_metadata: tuple[str, ...] = (),
    thumbnail_path: str | None = None, audio_only: bool = False,
    subtitles: tuple[tuple[str, str, bool, str | None], ...] = (),
    default_subtitle: int | None = None, square_artwork: bool = False,
    chapters: Sequence[Chapter] | None = None,
    ffmpeg_path: str = "ffmpeg", should_cancel: Optional[CancelCheck] = None,
) -> None:
    """Apply artwork, metadata, and optional subtitles in one serialized pass.

    ``chapters`` replace the chapters the file holds; none, an empty list, removes them. Without it they stay.

    ``square_artwork`` cuts the artwork to a square from its middle, as music players show album covers.

    ``cleared_metadata`` names tags to remove from the file, as rewriting a file's tags does for the ones that no
    longer apply. Every stream of the file is copied as it is, so artwork and subtitles it has stay.

    Each subtitle is (language, SRT path, forced, track title or None);
    ``default_subtitle`` is the index of the one players pick by default.

    FFmpeg's growing output is not a time/progress estimate: faststart can still
    rewrite a full file after that output has reached its apparent final size.
    The coordinator reports this as an indeterminate activity until it returns.
    """
    if not metadata and not cleared_metadata and thumbnail_path is None and not subtitles and chapters is None:
        return
    if not ffmpeg_available(ffmpeg_path):
        raise FfmpegNotFoundError(f"ffmpeg binary '{ffmpeg_path}' not found on PATH")
    suffix = Path(media_path).suffix.lower()
    muxer = {
        ".mp4": "mp4", ".m4a": "mp4", ".m4v": "mp4", ".mp3": "mp3", ".mkv": "matroska", ".flac": "flac", ".opus": "opus",
    }.get(suffix)
    if muxer is None or (muxer == "opus" and thumbnail_path is not None):
        raise DownloadError(f"Cannot embed {'artwork' if muxer else 'artwork, metadata or subtitles'} into '{suffix}' media")
    if subtitles and (audio_only or muxer not in {"mp4", "matroska"} or suffix == ".m4a"):
        raise DownloadError("Embedding subtitles requires an MP4 or MKV video file")
    part_path = media_path + ".metadata.part"
    chapters_path = media_path + ".chapters.part"
    try:
        # An MP3 starts a little after 0, where its encoder's delay ends; without -copyts ffmpeg moves its chapters
        # earlier by that much each time its tags are written.
        command = [ffmpeg_path, "-nostdin", "-y", *(("-copyts",) if muxer == "mp3" else ()), "-i", media_path]
        # Matroska keeps cover art as an attachment; as a stream it would be a second video track.
        attach = thumbnail_path is not None and muxer == "matroska"
        if thumbnail_path is not None and not attach:
            command += ["-i", thumbnail_path]
        subtitle_input_index = 2 if thumbnail_path is not None and not attach else 1
        for _language, path, _forced, _title in subtitles:
            command += ["-i", path]
        if chapters is not None:
            Path(chapters_path).write_text(ffmetadata_chapters(chapters), encoding="utf-8")
            chapters_input_index = subtitle_input_index + len(subtitles)
            command += ["-f", "ffmetadata", "-i", chapters_path, "-map_chapters", str(chapters_input_index)]
        # Data streams (such as RTP hint tracks) cannot be copied into MP4.
        command += ["-map", "0", "-map", "-0:d?"]
        if thumbnail_path is not None:
            # New artwork takes the place of the artwork the file has.
            if attach:
                command += ["-map", "-0:t?"]
            else:
                for index in picture_streams(media_path, ffmpeg_path=ffmpeg_path)[0]:
                    command += ["-map", f"-0:{index}"]
        if subtitles:
            # Our tracks replace any the media already carries, so the language
            # and forced flags below land on the tracks they describe.
            command += ["-map", "-0:s?"]
        if thumbnail_path is not None and not attach:
            command += ["-map", "1:v:0"]
        for index in range(len(subtitles)):
            command += ["-map", f"{subtitle_input_index + index}:s:0"]
        command += ["-c", "copy"]
        if subtitles:
            command += ["-c:s", "mov_text" if muxer == "mp4" else "srt"]
            for index, (language, _path, forced, title) in enumerate(subtitles):
                code = mp4_language_code(language) if muxer == "mp4" else language
                command += [f"-metadata:s:s:{index}", f"language={code}"]
                if title:
                    command += [f"-metadata:s:s:{index}", f"title={title}"]
                disposition = "forced" if forced else "default" if index == default_subtitle else "0"
                command += [f"-disposition:s:{index}", disposition]
        if attach:
            extension = Path(thumbnail_path).suffix.lower().lstrip(".")
            extension = "jpg" if extension == "jpeg" else extension
            mimetype = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(extension, "image/jpeg")
            command += ["-attach", thumbnail_path, "-metadata:s:t", f"mimetype={mimetype}",
                        "-metadata:s:t", f"filename=cover.{extension or 'jpg'}"]
        elif thumbnail_path is not None:
            artwork_stream_index = 0 if audio_only else 1
            command += [f"-c:v:{artwork_stream_index}", "mjpeg",
                        f"-disposition:v:{artwork_stream_index}", "attached_pic"]
            if square_artwork:
                command += [f"-filter:v:{artwork_stream_index}", "crop='min(iw,ih)':'min(iw,ih)'"]
        for key, value in (metadata or {}).items():
            if value:
                command += ["-metadata", f"{key}={value}"]
        for key in cleared_metadata:
            # An empty value removes the tag.
            command += ["-metadata", f"{key}="]
        if muxer == "mp4":
            # FFmpeg's mdta writer does not emit the covr atom. Selecting it
            # alongside attached_pic silently drops the requested artwork even
            # though FFmpeg exits successfully. Use native MP4 tags when writing
            # artwork, or when the file already has artwork it keeps; metadata-only
            # downloads can retain arbitrary mdta keys.
            arbitrary_keys = (
                (metadata or cleared_metadata or chapters is not None) and thumbnail_path is None
                and not has_attached_picture(media_path, ffmpeg_path=ffmpeg_path)
            )
            flags = "+faststart+use_metadata_tags" if arbitrary_keys else "+faststart"
            command += ["-movflags", flags]
        command += ["-f", muxer, part_path]
        result = (_run_cancellable(command, should_cancel) if should_cancel is not None
                  else subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace"))
        if result.returncode != 0:
            raise DownloadError(f"ffmpeg embedding failed (exit {result.returncode}): {_tail_lines(result.stdout)}")
        os.replace(part_path, media_path)
    except BaseException:
        _remove_quietly(part_path)
        raise
    finally:
        _remove_quietly(chapters_path)


def write_chapters(
    media_path: str, chapters: Sequence[Chapter], *, ffmpeg_path: str = "ffmpeg",
    should_cancel: Optional[CancelCheck] = None,
) -> None:
    """Replace the chapters of a media file, copying everything else of it as it is."""
    embed_media(media_path, chapters=chapters, ffmpeg_path=ffmpeg_path, should_cancel=should_cancel)


def ffmetadata_chapters(chapters: Sequence[Chapter]) -> str:
    """The chapters as ffmpeg's metadata file, which ``-map_chapters`` takes them from."""
    lines = [";FFMETADATA1"]
    for chapter in chapters:
        lines += [
            "[CHAPTER]", "TIMEBASE=1/1000",
            f"START={round(chapter.start * 1000)}", f"END={round(chapter.end * 1000)}",
            f"title={_ffmetadata_escape(chapter.title)}",
        ]
    return "\n".join(lines) + "\n"


def _ffmetadata_escape(text: str) -> str:
    return re.sub(r"([=;#\\\n])", r"\\\1", text)


def _run_cancellable(command: list[str], should_cancel: CancelCheck):
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    try:
        while True:
            if should_cancel():
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise DownloadCanceled("Download canceled during local processing")
            try:
                output, _ = process.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                continue
    except BaseException:
        if process.poll() is None:
            process.kill()
            process.wait()
        raise

    return subprocess.CompletedProcess(command, process.returncode, output)


def _tail_lines(output: str, count: int = _ERROR_TAIL_LINES) -> str:
    all_lines = [line for line in output.splitlines() if line.strip()]
    content_lines = [
        line for line in all_lines
        if not line.strip().startswith(_FFMPEG_BANNER_PREFIXES)
    ]
    # If literally everything was banner (e.g. ffmpeg died before printing
    # anything else), fall back to the raw tail so something is still shown.
    lines = content_lines or all_lines
    return "\n".join(lines[-count:])


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


_H264 = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "32", "-pix_fmt", "yuv420p")
_AAC = ("-c:a", "aac", "-b:a", "64k")
# ffmpeg's muxer and codecs for a test file of each kind: (muxer, video codec options, audio codec options).
_TEST_VIDEO_FORMATS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "mp4": ("mp4", _H264, _AAC),
    "m4v": ("mp4", _H264, _AAC),
    "mov": ("mov", _H264, _AAC),
    "mkv": ("matroska", _H264, _AAC),
    "ts": ("mpegts", _H264, _AAC),
    "webm": ("webm", ("-c:v", "libvpx", "-deadline", "realtime", "-b:v", "500k"), ("-c:a", "libopus")),
}
_TEST_AUDIO_FORMATS: dict[str, tuple[str, tuple[str, ...]]] = {
    "m4a": ("ipod", _AAC),
    "mp4": ("ipod", _AAC),
    "aac": ("adts", _AAC),
    "mp3": ("mp3", ("-c:a", "libmp3lame")),
    "opus": ("opus", ("-c:a", "libopus")),
    "ogg": ("ogg", ("-c:a", "libopus")),
    "webm": ("webm", ("-c:a", "libopus")),
    "flac": ("flac", ("-c:a", "flac")),
    "wav": ("wav", ("-c:a", "pcm_s16le")),
}


def write_test_media(
        dest_path: str,
        *,
        extension: str,
        seconds: int,
        audio: bool = True,
        video: bool = True,
        size: tuple[int, int] = (640, 360),
        ffmpeg_path: str = "ffmpeg",
        should_cancel: Optional[CancelCheck] = None,
) -> None:
    """Make a short test file of ``extension``: ffmpeg's test picture of ``size`` (width, height) with a tone, or
    only one of the two.

    It stands in for a video where nothing may be downloaded, such as in VODLoft's demo. Writes to
    ``<dest_path>.part`` and renames on success."""
    if not ffmpeg_available(ffmpeg_path):
        raise FfmpegNotFoundError(f"ffmpeg binary '{ffmpeg_path}' not found on PATH")
    extension = extension.lower()
    if video:
        if extension not in _TEST_VIDEO_FORMATS:
            raise DownloadError(f"VODLoft can not make a test video as .{extension}")
        muxer, video_codec, audio_codec = _TEST_VIDEO_FORMATS[extension]
    else:
        if extension not in _TEST_AUDIO_FORMATS:
            raise DownloadError(f"VODLoft can not make test audio as .{extension}")
        muxer, audio_codec = _TEST_AUDIO_FORMATS[extension]
        video_codec = ()
    inputs: list[str] = []
    if video:
        inputs += ["-f", "lavfi", "-i", f"testsrc2=size={size[0]}x{size[1]}:rate=25:duration={seconds}"]
    if audio:
        inputs += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}"]
    part_path = dest_path + ".part"
    command = [
        ffmpeg_path, "-nostdin", "-y", "-loglevel", "error", *inputs,
        *(video_codec if video else ()), *(audio_codec if audio else ()),
        *(("-movflags", "+faststart") if muxer in ("mp4", "mov", "ipod") else ()),
        "-f", muxer, part_path,
    ]
    try:
        result = (
            _run_cancellable(command, should_cancel)
            if should_cancel is not None
            else subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        )
        if result.returncode != 0:
            raise DownloadError(f"ffmpeg could not make a test file (exit {result.returncode}): {_tail_lines(result.stdout)}")
        os.replace(part_path, dest_path)
    except BaseException:
        _remove_quietly(part_path)
        raise
