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
    """In the demo, refuse to give ``collection`` a schedule of its own it does not have yet: a visitor could have it
    checked every minute. Checking it as usual, or less often, is fine."""
    if not demo_mode() or frequency != CheckFrequency.OWN:
        return
    if collection is not None and collection.check_frequency == CheckFrequency.OWN and cron == collection.check_cron:
        return
    raise ServiceError(DEMO_LOCKS.schedules, field="checkFrequency")


def keep_output_path_in_demo(template: str, current: str | None = None) -> None:
    """In the demo, refuse an output path a visitor wrote: a profile keeps its own. A new profile would need one of
    its own, since no two profiles may make the same file, so the demo adds none."""
    if demo_mode() and template != current:
        raise ServiceError(DEMO_LOCKS.output_paths, field="outputTemplate")
