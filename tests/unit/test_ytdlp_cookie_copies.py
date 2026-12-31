"""yt-dlp writes its cookies back into the file it was given, so no run gets the file other runs read."""
from __future__ import annotations

_COOKIE = ".youtube.com\tTRUE\t/\tTRUE\t0\t{name}\t{value}\n"


def _cookies(tmp_path, value="one"):
    path = tmp_path / "youtube.txt"
    path.write_text("# Netscape HTTP Cookie File\n" + _COOKIE.format(name="SID", value=value))
    return path


def test_a_lookup_runs_on_a_copy_and_the_file_keeps_what_it_renewed(tmp_path):
    from sources.ytdlp_runner import signed_in_with

    stored = _cookies(tmp_path)
    with signed_in_with(stored) as own:
        assert own != stored and own.read_text() == stored.read_text()
        own.write_text("# Netscape HTTP Cookie File\n" + _COOKIE.format(name="SID", value="renewed"))
        assert "one" in stored.read_text()
    assert "renewed" in stored.read_text()
    assert not own.exists()


def test_the_file_keeps_new_cookies_a_run_did_not_start_with(tmp_path):
    from sources.ytdlp_runner import signed_in_with

    stored = _cookies(tmp_path)
    with signed_in_with(stored) as own:
        own.write_text("# Netscape HTTP Cookie File\n" + _COOKIE.format(name="SID", value="renewed"))
        # Meanwhile the user uploaded other cookies.
        stored.write_text("# Netscape HTTP Cookie File\n" + _COOKIE.format(name="SID", value="uploaded"))
    assert "uploaded" in stored.read_text()


def test_a_run_that_emptied_its_copy_does_not_empty_the_file(tmp_path):
    from sources.ytdlp_runner import signed_in_with

    stored = _cookies(tmp_path)
    with signed_in_with(stored) as own:
        own.write_text("")
    assert "one" in stored.read_text()


def test_a_download_gets_a_copy_of_the_cookies_in_its_work_folder(tmp_path):
    from downloader.ytdlp import _with_own_cookies

    stored = _cookies(tmp_path)
    work = tmp_path / "work"
    work.mkdir()

    command = _with_own_cookies(("yt-dlp", "--cookies", str(stored), "--no-warnings"), work)

    assert command == ("yt-dlp", "--cookies", str(work / "cookies.txt"), "--no-warnings")
    assert (work / "cookies.txt").read_text() == stored.read_text()
    assert _with_own_cookies(("yt-dlp", "--no-warnings"), work) == ("yt-dlp", "--no-warnings")


def test_a_listing_that_failed_part_way_keeps_what_it_found(monkeypatch):
    import subprocess

    import pytest

    from sources import ytdlp_runner as runner

    # The real run_json, with no yt-dlp behind it: subprocess.run answers instead.
    monkeypatch.undo()

    def ran(stdout, returncode):
        monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess(
            [], returncode, stdout=stdout, stderr="ERROR: [youtube:tab] UCx: HTTP Error 403: Forbidden",
        ))

    ran('{"entries": [{"id": "PL1", "title": "One"}]}', 1)
    assert runner.run_json("--ignore-errors", "url", partial=True)["entries"] == [{"id": "PL1", "title": "One"}]
    with pytest.raises(runner.YtDlpError, match="403"):
        runner.run_json("url")
    ran("", 1)
    with pytest.raises(runner.YtDlpError, match="403"):
        runner.run_json("--ignore-errors", "url", partial=True)
