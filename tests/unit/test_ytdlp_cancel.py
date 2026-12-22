import os
import sys
import time

import pytest

from downloader.errors import DownloadCanceled
from downloader.ytdlp import _run


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")
def test_canceling_also_stops_what_yt_dlp_started(tmp_path):
    # Stands in for yt-dlp running ffmpeg: a process that starts a child and waits for it.
    child_pid = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, pathlib\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid))\n"
        "print('started', flush=True)\n"
        "child.wait()\n"
    )
    started = time.monotonic()

    def should_cancel() -> bool:
        return child_pid.exists() or time.monotonic() - started > 20

    with pytest.raises(DownloadCanceled):
        _run([sys.executable, "-c", script], progress=None, should_cancel=should_cancel)

    pid = int(child_pid.read_text())
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(pid)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A child that ended but was not yet reaped by its orphaned parent's new parent counts as gone.
    try:
        with open(f"/proc/{pid}/stat") as stat:
            return stat.read().split(")")[-1].split()[0] != "Z"
    except FileNotFoundError:
        return False
