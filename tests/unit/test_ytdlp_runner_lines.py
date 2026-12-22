"""Looking several links up in one yt-dlp run, heard as it goes."""
from __future__ import annotations

import sys

import pytest

from sources import ytdlp_runner as runner

# Stands in for yt-dlp: prints the info of each link it can look up, and an error for one it can't, as yt-dlp does.
_FAKE = """
import json, sys, time
for link in [arg for arg in sys.argv[1:] if arg.startswith("https://")]:
    if link.endswith("gone"):
        print("ERROR: [youtube] gone: Video unavailable", file=sys.stderr, flush=True)
    elif link.endswith("slow"):
        time.sleep(30)
    else:
        print(json.dumps({"id": link[-1], "original_url": link}), flush=True)
"""


@pytest.fixture
def fake_ytdlp(monkeypatch, tmp_path):
    script = tmp_path / "yt_dlp_fake.py"
    script.write_text(_FAKE)
    monkeypatch.setattr(runner, "command", lambda cookies=None: (sys.executable, str(script)))


def test_each_link_yt_dlp_looks_up_is_heard_as_it_goes(fake_ytdlp):
    heard = []
    infos, errors = runner.run_json_lines(
        "--no-playlist", "https://example.com/1", "https://example.com/gone", "https://example.com/2",
        looked_up=heard.append,
    )

    assert [info["id"] for info in infos] == ["1", "2"]
    assert errors == {"gone": "Video unavailable"}
    # A link yt-dlp could not look up is not counted: the caller looks it up again on its own.
    assert heard == [1, 2]


def test_a_run_that_takes_too_long_is_stopped(fake_ytdlp):
    with pytest.raises(runner.YtDlpError):
        runner.run_json_lines("https://example.com/1", "https://example.com/slow", timeout=2)
