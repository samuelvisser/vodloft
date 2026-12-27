"""The chapters a downloaded file holds: read with ffprobe, and kept when VODLoft writes the file's metadata again."""
from __future__ import annotations

import shutil
import subprocess

import pytest

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

_FFMETADATA = (
    ";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=4000\ntitle=Intro\n"
    "[CHAPTER]\nTIMEBASE=1/1000\nSTART=4000\nEND=8000\ntitle=Q&A\n"
)


def _with_chapters(tmp_path, extension):
    """A short sound with two chapters, as yt-dlp writes them in."""
    chapters = tmp_path / "chapters.txt"
    chapters.write_text(_FFMETADATA)
    path = tmp_path / f"media.{extension}"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-t", "8", "-i", "sine", "-i", str(chapters),
                    "-map", "0", "-map_chapters", "1", str(path)], check=True)
    return path


@pytest.mark.parametrize("extension", ["mp3", "m4a", "mp4", "mkv"])
def test_a_file_s_chapters_are_read_and_survive_new_metadata(tmp_path, extension):
    from downloader.ffmpeg import embed_metadata, media_chapters
    from downloader.models import Chapter

    path = _with_chapters(tmp_path, extension)
    expected = (Chapter("Intro", 0.0, 4.0), Chapter("Q&A", 4.0, 8.0))
    assert media_chapters(str(path)) == expected

    embed_metadata(str(path), {"title": "Episode"})
    assert media_chapters(str(path)) == expected


def test_a_file_without_chapters_has_none(tmp_path):
    from downloader.ffmpeg import media_chapters

    path = tmp_path / "plain.m4a"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-t", "2", "-i", "sine", str(path)], check=True)
    assert media_chapters(str(path)) == ()
    # Not a media file: not known.
    (tmp_path / "notes.txt").write_text("hello")
    assert media_chapters(str(tmp_path / "notes.txt")) is None
