"""Verify actual muxed outputs, not just a successful FFmpeg command line."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from downloader.ffmpeg import embed_media

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="FFmpeg and ffprobe are required for media-output verification",
)


def ffmpeg(*arguments: str) -> None:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *arguments],
        stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=30,
    )


@pytest.mark.parametrize("audio_only", [False, True], ids=["mp4", "m4a"])
@pytest.mark.parametrize("with_metadata", [False, True], ids=["artwork", "artwork-and-metadata"])
def test_embedded_artwork_survives_the_actual_muxer(tmp_path: Path, audio_only: bool, with_metadata: bool):
    media = tmp_path / ("episode.m4a" if audio_only else "episode.mp4")
    image = tmp_path / "artwork.jpg"
    if audio_only:
        ffmpeg("-f", "lavfi", "-i", "sine=frequency=440", "-t", "0.2", "-c:a", "aac", str(media))
    else:
        ffmpeg("-f", "lavfi", "-i", "color=s=64x64:r=10", "-t", "0.2", "-c:v", "mpeg4", "-threads", "1", str(media))
    ffmpeg("-f", "lavfi", "-i", "color=s=32x32", "-frames:v", "1", "-threads", "1", str(image))

    embed_media(
        str(media), thumbnail_path=str(image), audio_only=audio_only,
        metadata={"title": "Example", "show": "Example Show", "season_number": "2"} if with_metadata else None,
        should_cancel=lambda: False,
    )
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(media)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=30,
    )
    details = json.loads(result.stdout)
    artwork = [stream for stream in details["streams"] if stream["disposition"].get("attached_pic")]
    assert len(artwork) == 1
    assert artwork[0]["codec_name"] == "mjpeg"
    assert len(details["streams"]) == 2
    if with_metadata:
        assert details["format"]["tags"]["title"] == "Example"
        assert details["format"]["tags"]["show"] == "Example Show"
        assert details["format"]["tags"]["season_number"] == "2"
    assert not Path(str(media) + ".metadata.part").exists()


def test_embedding_tolerates_ffmpeg_output_cut_mid_character(tmp_path: Path):
    # FFmpeg's log splits long metadata lines at a fixed byte length, which can
    # cut a multi-byte character in half. That must not fail the download.
    media = tmp_path / "episode.m4a"
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=440", "-t", "0.2", "-c:a", "aac",
           "-metadata", "description=" + "x" * 14 + "\u2019" * 800, str(media))

    embed_media(str(media), metadata={"title": "Example"}, should_cancel=lambda: False)
    embed_media(str(media), metadata={"title": "Example 2"})


@pytest.mark.parametrize("extension", ["mkv", "mp3"])
def test_quick_download_formats_take_artwork_and_tags(tmp_path: Path, extension: str):
    media = tmp_path / f"video.{extension}"
    image = tmp_path / "artwork.jpg"
    if extension == "mp3":
        ffmpeg("-f", "lavfi", "-i", "sine=frequency=440", "-t", "0.2", "-c:a", "libmp3lame", str(media))
    else:
        ffmpeg("-f", "lavfi", "-i", "color=s=64x64:r=10", "-f", "lavfi", "-i", "sine=frequency=440",
               "-t", "0.2", "-c:v", "mpeg4", "-c:a", "aac", "-threads", "1", str(media))
    ffmpeg("-f", "lavfi", "-i", "color=s=32x32", "-frames:v", "1", "-threads", "1", str(image))

    embed_media(str(media), thumbnail_path=str(image), audio_only=extension == "mp3",
                metadata={"title": "Example", "artist": "A Channel"}, should_cancel=lambda: False)
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(media)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=30,
    )
    details = json.loads(result.stdout)
    artwork = [stream for stream in details["streams"] if stream["disposition"].get("attached_pic")]
    assert len(artwork) == 1
    if extension == "mkv":
        # Cover art is an attachment, not a second video track.
        assert artwork[0]["tags"]["filename"] == "cover.jpg"
        assert artwork[0]["tags"]["mimetype"] == "image/jpeg"
    tags = {key.lower(): value for key, value in details["format"]["tags"].items()}
    assert tags["title"] == "Example" and tags["artist"] == "A Channel"


def _every_tag() -> dict[str, str]:
    from downloader.metadata import REWRITTEN_FFMPEG_TAGS

    tags = {key: f"{key} é" for key in REWRITTEN_FFMPEG_TAGS}
    tags.update(date="2026-01-02", season_number="3", episode_id="12", episode_sort="45", track="3/10",
                media_type="episode", description="First line\nSecond line", youtube_id="abc")
    return tags


@pytest.mark.parametrize("kind", ["m4a", "m4a-artwork", "mp4-artwork", "mp3", "flac", "opus", "mkv"])
def test_a_file_has_the_tags_embedding_gave_it(tmp_path: Path, kind: str):
    from downloader.ffmpeg import embed_metadata, has_embedded_tags

    extension = kind.split("-")[0]
    media = tmp_path / f"episode.{extension}"
    codec = {"mp3": "libmp3lame", "flac": "flac", "opus": "libopus"}.get(extension, "aac")
    if extension in {"mp4", "mkv"}:
        ffmpeg("-f", "lavfi", "-i", "color=s=64x64:r=10", "-f", "lavfi", "-i", "sine=frequency=440",
               "-t", "0.2", "-c:v", "mpeg4", "-c:a", "aac", "-threads", "1", str(media))
    else:
        ffmpeg("-f", "lavfi", "-i", "sine=frequency=440", "-t", "0.2", "-c:a", codec, str(media))
    if kind.endswith("artwork"):
        image = tmp_path / "artwork.jpg"
        ffmpeg("-f", "lavfi", "-i", "color=s=32x32", "-frames:v", "1", "-threads", "1", str(image))
        embed_media(str(media), thumbnail_path=str(image), audio_only=extension == "m4a")
    tags = _every_tag()

    assert not has_embedded_tags(str(media), tags)
    embed_metadata(str(media), tags)
    # Whatever the format has no place for, such as most tags of an MP4 with artwork, does not count.
    assert has_embedded_tags(str(media), tags)
    assert not has_embedded_tags(str(media), {**tags, "title": "Another title"})
    assert not has_embedded_tags(str(media), {**tags, "episode_id": "13"})
    # A tag that should be gone is not.
    without = {key: value for key, value in tags.items() if key != "genre"}
    assert not has_embedded_tags(str(media), without, cleared_metadata=("genre",))
    embed_metadata(str(media), without, cleared_metadata=("genre",))
    # An Opus file keeps its tags on its sound stream, which a cleared tag does not reach yet.
    assert has_embedded_tags(str(media), without, cleared_metadata=("genre",)) is (extension != "opus")


def test_a_file_cannot_tell_its_tags_without_ffprobe(tmp_path: Path):
    from downloader.ffmpeg import has_embedded_tags

    media = tmp_path / "episode.m4a"
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=440", "-t", "0.2", "-c:a", "aac", "-metadata", "title=A", str(media))
    assert has_embedded_tags(str(media), {"title": "A"})
    assert not has_embedded_tags(str(media), {"title": "A"}, ffmpeg_path=str(tmp_path / "ffmpeg"))
