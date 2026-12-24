"""What VODLoft does differently as the public demo (``config.demo``): it downloads nothing and streams nothing from
a Site. A short test file, made with ffmpeg, stands in for every video. A download yt-dlp would make still asks
yt-dlp, with ``--simulate``, which format it would pick, so it fails as the real download would."""
from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import Literal

from backend.services.errors import ServiceError
from backend.types.collection_types import CheckFrequency
from backend.types.demo_locks import DEMO_LOCKS
from config import get_settings
from config.demo import demo_mode
from downloader.plan import ResolvedDownloadSource, YtdlpChapters, YtdlpSponsorBlock, YtdlpSubtitles
from downloader.simulated import write_sample

SampleKind = Literal["video", "audio", "hls"]

# The file of each kind of sample, under the demo's own folder in the stream cache.
SAMPLE_FILES: dict[SampleKind, str] = {"video": "video.mp4", "audio": "audio.m4a", "hls": "video.m3u8"}

_sample_lock = threading.Lock()


def simulated_in_demo(source: ResolvedDownloadSource) -> ResolvedDownloadSource:
    """In the demo, the download of ``source`` made up on the spot in its format; elsewhere ``source`` itself."""
    if not demo_mode():
        return source
    return replace(
        source,
        simulated=True,
        simulated_ytdlp_command=source.ytdlp_command,
        use_hls=False,
        remux_to_mp4=False,
        convert_video_to_m4a=False,
        subtitles=(),
        ytdlp_command=(),
        ytdlp_subtitles=YtdlpSubtitles(),
        ytdlp_sponsorblock=YtdlpSponsorBlock(),
        ytdlp_chapters=YtdlpChapters(),
        ytdlp_throttle_guard=False,
        ytdlp_unplayable=False,
    )


def sample_folder() -> Path:
    return Path(get_settings().download_settings.stream_cache_root) / "demo-sample"


def sample_file(kind: SampleKind) -> Path:
    """The demo's sample of one kind, which it streams in place of a Site's video; made the first time it is asked for."""
    path = sample_folder() / SAMPLE_FILES[kind]
    with _sample_lock:
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            write_sample(
                str(path), extension=path.suffix.lstrip("."), audio_only=kind == "audio",
                ffmpeg_path=get_settings().download_settings.ffmpeg_path,
            )
    return path


def keep_schedule_in_demo(collection, frequency: CheckFrequency | None, cron: str | None) -> None:
    """In the demo, refuse to change when ``collection`` is checked: a visitor could have it checked every minute.
    What is left out stays as it is."""
    if not demo_mode():
        return
    if frequency is not None and frequency != collection.check_frequency:
        raise ServiceError(DEMO_LOCKS.schedules, field="checkFrequency")
    if frequency == CheckFrequency.OWN and cron != collection.check_cron:
        raise ServiceError(DEMO_LOCKS.schedules, field="checkCron")


def keep_output_path_in_demo(fields, profile=None) -> None:
    """In the demo, refuse where a visitor would have files end up: a profile keeps its output path and how it makes
    names safe. A new profile would need an output path of its own, since no two profiles may make the same file, so
    the demo adds none."""
    if not demo_mode():
        return
    if profile is None or fields.output_template != profile.output_template:
        raise ServiceError(DEMO_LOCKS.output_paths, field="outputTemplate")
    if fields.filename_restriction_mode != profile.filename_restriction_mode:
        raise ServiceError(DEMO_LOCKS.output_paths, field="filenameRestrictionMode")
