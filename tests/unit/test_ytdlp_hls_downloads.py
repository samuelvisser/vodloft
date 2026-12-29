"""A YouTube video downloads as an HLS bundle: each resolution and the audio as yt-dlp downloads them,
split into parts by ffmpeg without encoding them again."""
from __future__ import annotations

import shutil
import subprocess
import sys
import textwrap

import pytest

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

# Writes a small H.264 video per requested resolution and an AAC audio, as YouTube has them.
FAKE_YTDLP = textwrap.dedent('''
    import pathlib, subprocess, sys
    args = sys.argv[1:]
    work = pathlib.Path(args[args.index("-P") + 1])
    selectors = args[args.index("-f") + 1].split(",")
    track = next(value for value in args[args.index("--print") + 1:] if "[vodloft-track]" in value).removeprefix("after_move:")
    template = args[args.index("--progress-template") + 1].removeprefix("download:")
    kept = next((value for value in args if "[vodloft-kept-chapters]" in value), None)
    CHAPTERS = '[{"start_time": 0.0, "end_time": 6.5, "title": "Intro"}, {"start_time": 6.5, "end_time": 14.0, "title": "Q&A"}]'
    # The video has 360p and 720p; the 1080p selector takes the 720p again.
    formats = {360: ("134", 640, 360), 720: ("136", 1280, 720), 1080: ("136", 1280, 720)}
    for selector in selectors:
        if selector.startswith("bv"):
            height = int(selector.split("<=")[1].split("]")[0])
            format_id, width, real = formats[height]
            path = work / f"track-{format_id}.mp4"
            if not path.exists():
                subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size={width}x{real}:rate=5",
                                "-t", "14", "-c:v", "libx264", "-preset", "ultrafast", "-g", "10", "-an", str(path)], check=True)
            values = dict(format_id=format_id, width=width, height=real, vcodec="avc1.4d401f", acodec="none")
        else:
            path = work / "track-140.m4a"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440", "-t", "14",
                            "-c:a", "aac", str(path)], check=True)
            values = dict(format_id="140", width="NA", height="NA", vcodec="none", acodec="mp4a.40.2")
        size = path.stat().st_size
        print(template.replace("%(progress.downloaded_bytes)s", str(size)).replace("%(progress.total_bytes)s", str(size))
              .replace("%(progress.total_bytes_estimate)s", "NA"))
        line = track
        for key, value in {**values, "filepath": str(path)}.items():
            line = line.replace(f"%({key})s", str(value))
        print(line)
        if kept:
            print(kept.removeprefix("after_move:").replace("%(chapters)j", CHAPTERS))
''')


def _part_header(playlist):
    """The header the parts of an HLS playlist share."""
    byte_range = playlist.read_text().split('BYTERANGE="', 1)[1].split('"', 1)[0]
    length, offset = (int(value) for value in byte_range.split("@"))
    with (playlist.parent / "media.mp4").open("rb") as media:
        media.seek(offset)
        return media.read(length)


@pytest.fixture
def fake_ytdlp(tmp_path):
    script = tmp_path / "fake_ytdlp.py"
    script.write_text(FAKE_YTDLP)
    return (sys.executable, str(script))


def test_a_youtube_video_downloads_as_an_hls_bundle(fake_ytdlp, tmp_path):
    from downloader import missing_hls_bundle_files
    from downloader.hls_bundle import playlist_bitrates
    from downloader.ytdlp import download_ytdlp_hls_bundle, resolve_ytdlp_source

    source = resolve_ytdlp_source("https://x/video", command=fake_ytdlp, preferred_format="format_hls", audio_only=False)
    assert (source.extension, source.hls_bundle, source.format_downloaded) == ("m3u8", True, "HLS 360p/720p/1080p")
    master = tmp_path / "episode.m3u8"
    seen = []
    result = download_ytdlp_hls_bundle("https://x/video", str(master), command=source.ytdlp_command, progress=seen.append)

    assert result.path == str(master) and result.bytes_downloaded > 0 and seen
    lines = master.read_text().splitlines()
    assert '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Audio",DEFAULT=YES,AUTOSELECT=YES,URI="hls/audio-0/playlist.m3u8"' in lines
    # One variant per resolution the video has, from the lowest up.
    assert [line for line in lines if not line.startswith("#")] == ["hls/360p/playlist.m3u8", "hls/720p/playlist.m3u8"]
    # Each resolution says what its busiest part takes with the audio, as Apple's players hold it to.
    assets = tmp_path / "episode.m3u8.assets"
    video, audio = playlist_bitrates(assets / "720p" / "playlist.m3u8"), playlist_bitrates(assets / "audio-0" / "playlist.m3u8")
    assert video.peak > video.average > 0 and audio.peak >= audio.average > 0
    assert (
        f'#EXT-X-STREAM-INF:BANDWIDTH={video.peak + audio.peak},AVERAGE-BANDWIDTH={video.average + audio.average},'
        'CODECS="avc1.4d401f,mp4a.40.2",RESOLUTION=1280x720,AUDIO="audio"'
    ) in lines
    playlist = (tmp_path / "episode.m3u8.assets" / "720p" / "playlist.m3u8").read_text()
    assert '#EXT-X-MAP:URI="media.mp4",BYTERANGE=' in playlist and "#EXT-X-BYTERANGE:" in playlist
    assert missing_hls_bundle_files(master) == []
    assert not (tmp_path / "episode.m3u8.ytdlp").exists()

    # The parts play: ffmpeg reads each track back from its playlist. Their header has no edit list,
    # which Apple's players would show no picture with.
    for name in ("360p", "720p", "audio-0"):
        assert b"edts" not in _part_header(tmp_path / "episode.m3u8.assets" / name / "playlist.m3u8")
        probe = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(tmp_path / "episode.m3u8.assets" / name / "playlist.m3u8"), "-f", "null", "-"],
            capture_output=True, text=True,
        )
        assert probe.returncode == 0, probe.stderr


def test_a_playlist_takes_the_bitrate_of_its_busiest_part(tmp_path):
    from downloader.hls_bundle import Bitrates, playlist_bitrates

    playlist = tmp_path / "playlist.m3u8"
    playlist.write_text(
        '#EXTM3U\n#EXT-X-TARGETDURATION:12\n#EXT-X-MAP:URI="media.mp4",BYTERANGE="800@0"\n'
        "#EXTINF:12.000000,\n#EXT-X-BYTERANGE:3000000@800\nmedia.mp4\n"
        "#EXTINF:8.000000,\n#EXT-X-BYTERANGE:200000@3000800\nmedia.mp4\n"
        "#EXTINF:4.0,\npart.ts\n#EXT-X-ENDLIST\n"
    )
    (tmp_path / "part.ts").write_bytes(b"x" * 100000)
    # 2 Mbit/s in the first part, while the three parts average 1.1 Mbit/s.
    assert playlist_bitrates(playlist) == Bitrates(peak=2_000_000, average=1_100_000)


def test_an_hls_bundle_misses_a_listed_resolution(tmp_path):
    from downloader import hls_asset_marker, hls_asset_root, missing_hls_bundle_files

    master = tmp_path / "episode.m3u8"
    master.write_text("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nhls/360p/playlist.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=2\nhls/720p/playlist.m3u8\n")
    hls_asset_root(master).mkdir()
    hls_asset_marker(master).write_text("owned")
    (hls_asset_root(master) / "360p").mkdir()
    (hls_asset_root(master) / "360p" / "media.mp4").write_bytes(b"x")
    (hls_asset_root(master) / "360p" / "playlist.m3u8").write_text("#EXTM3U\n#EXTINF:6,\nmedia.mp4\n")
    assert missing_hls_bundle_files(master) == [hls_asset_root(master) / "720p" / "playlist.m3u8"]
    # A master that lists no video is no bundle at all.
    master.write_text("#EXTM3U\n")
    assert missing_hls_bundle_files(master) == [master]


def test_an_hls_bundle_only_marks_sponsorblock_segments():
    from downloader.plan import YtdlpSponsorBlock
    from downloader.ytdlp import resolve_ytdlp_source

    source = resolve_ytdlp_source(
        "https://x", command=("yt-dlp",), preferred_format="format_hls", audio_only=False,
        sponsorblock=YtdlpSponsorBlock(chapter=("intro",), cut=("sponsor",)),
    )
    assert "--sponsorblock-remove" not in source.ytdlp_command
    assert source.ytdlp_command[source.ytdlp_command.index("--sponsorblock-mark") + 1] == "intro,sponsor"


def test_a_track_with_chapters_keeps_only_its_picture_in_the_hls_parts(tmp_path):
    """yt-dlp writes chapters into each track for SponsorBlock marks; ffmpeg would copy them into every part as
    data no player uses."""
    from downloader.ffmpeg import segment_as_hls

    video = tmp_path / "video.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=5", "-t", "14",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "10", str(video)], check=True)
    chapters = tmp_path / "chapters.txt"
    chapters.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=7000\ntitle=Sponsor\n"
                        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=7000\nEND=14000\ntitle=Video\n")
    with_chapters = tmp_path / "with-chapters.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(video), "-i", str(chapters), "-map", "0",
                    "-map_chapters", "1", "-c", "copy", str(with_chapters)], check=True)
    directory = tmp_path / "720p"
    directory.mkdir()

    segment_as_hls(str(with_chapters), directory)

    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                              str(directory / "media.mp4")], check=True, capture_output=True, text=True).stdout.split()
    assert streams == ["video"]


def test_an_hls_bundle_keeps_its_chapters_in_its_master_playlist(fake_ytdlp, tmp_path):
    """Its tracks stay as the site has them, so the chapters go into the master as Apple's HLS chapter data."""
    import json

    from downloader import missing_hls_bundle_files
    from downloader.models import Chapter
    from downloader.plan import YtdlpChapters
    from downloader.ytdlp import download_ytdlp_hls_bundle, resolve_ytdlp_source

    chapters = YtdlpChapters(keep=True)
    source = resolve_ytdlp_source(
        "https://x/video", command=fake_ytdlp, preferred_format="format_hls", audio_only=False, chapters=chapters,
    )
    assert "--no-embed-chapters" in source.ytdlp_command and "--embed-chapters" not in source.ytdlp_command
    master = tmp_path / "episode.m3u8"
    result = download_ytdlp_hls_bundle("https://x/video", str(master), command=source.ytdlp_command, chapters=chapters)

    assert result.chapters == (Chapter("Intro", 0.0, 6.5), Chapter("Q&A", 6.5, 14.0))
    assert '#EXT-X-SESSION-DATA:DATA-ID="com.apple.hls.chapters",URI="hls/chapters.json"' in master.read_text().splitlines()
    assert json.loads((tmp_path / "episode.m3u8.assets" / "chapters.json").read_text()) == [
        {"chapter": 1, "start-time": 0.0, "duration": 6.5, "titles": [{"language": "und", "title": "Intro"}]},
        {"chapter": 2, "start-time": 6.5, "duration": 7.5, "titles": [{"language": "und", "title": "Q&A"}]},
    ]
    assert missing_hls_bundle_files(master) == []

    # Without chapters asked for, the master names none.
    plain = tmp_path / "plain.m3u8"
    assert download_ytdlp_hls_bundle("https://x/video", str(plain), command=source.ytdlp_command).chapters is None
    assert "SESSION-DATA" not in plain.read_text()
    assert not (tmp_path / "plain.m3u8.assets" / "chapters.json").exists()
