"""Running yt-dlp, and keeping it up to date.

More than one Source uses yt-dlp: the yt-dlp Source looks links up with it,
and NPO Start has it download its streams. VODLoft ships the yt-dlp Python
package. Sites change faster than VODLoft releases, so "Update now" and the
weekly update fetch yt-dlp's own release into the config directory, and that
copy wins over the shipped one.
"""
from __future__ import annotations

import hashlib
import re
import json
import os
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Callable, Iterator

import requests

from config.demo import demo_mode
from config.settings.base import get_config_path
from downloader.ytdlp import error_message
from sources.cookies import cookie_lines
from sources.ytdlp_options import current_call_options

RELEASE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"
CHECKSUMS_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS"
UPDATE_INTERVAL = timedelta(days=7)
LOOKUP_TIMEOUT_SECONDS = 120
"""How long one lookup may take; a run of several links gets longer."""
DEMO_EXTRACTORS = "default,-generic,-peertube.*,-mediasite.*"
"""The extractors the public demo lets yt-dlp use: not the generic one, nor those that take a link to any server,
such as ``peertube:<server>:<video>``."""
_update_lock = threading.Lock()
# How yt-dlp reports a link it could not look up: ERROR: [extractor] <video id>: <why>.
_ERROR_LINE = re.compile(r"^ERROR: \[[^\]]+\] ([^:\s]+): (.+)$", re.MULTILINE)


class YtDlpError(RuntimeError):
    """yt-dlp could not do what was asked; the message is yt-dlp's own."""


def ytdlp_directory() -> Path:
    """yt-dlp's updated release, in the config directory."""
    return get_config_path().parent / "yt-dlp"


def updated_program_path() -> Path:
    return ytdlp_directory() / "yt-dlp"


def _state_path() -> Path:
    return ytdlp_directory() / "update.json"


def program() -> tuple[str, ...]:
    """The command that starts yt-dlp: the updated release when there is one."""
    updated = updated_program_path()
    if updated.is_file():
        return (sys.executable, str(updated))
    return (sys.executable, "-m", "yt_dlp")


def command(*, cookies: Path | None = None, warnings: bool = False) -> tuple[str, ...]:
    """yt-dlp with the options every run uses, signed in with the ``cookies`` file when one is given.

    A lookup has no use for yt-dlp's warnings. A download keeps them (``warnings``): the downloader reads them to
    notice a site holding better versions back.
    """
    options = ["--ignore-config", *(() if warnings else ("--no-warnings",)), "--color", "never"]
    # YouTube needs a JavaScript runtime. VODLoft installs Deno next to Python,
    # which is not always on the PATH of the process that runs yt-dlp.
    deno = Path(sys.executable).with_name("deno")
    if deno.is_file():
        options += ["--js-runtimes", f"deno:{deno}"]
    # The user's own options that change how yt-dlp reaches a site, for the Collection the work is for.
    options += current_call_options()
    if demo_mode():
        # The public demo never lets yt-dlp download anything, whatever the run is for: --simulate stops yt-dlp
        # before it writes a file. Users can't turn it off: their own options may not touch it (ytdlp_options).
        options += ["--simulate"]
        # The public demo looks up only the sites yt-dlp knows, at their own addresses: the generic extractor
        # would read any address a visitor gives, also one on the demo server's own network, and so would those
        # for software anyone can host (DEMO_EXTRACTORS).
        options += ["--use-extractors", DEMO_EXTRACTORS]
    if cookies is not None:
        options += ["--cookies", str(cookies)]
    return (*program(), *options)


def in_process(options: dict) -> dict:
    """The options of a ``YoutubeDL`` VODLoft runs in its own process, such as to ask a site's API through one of
    yt-dlp's extractors. In the public demo it can't download, as ``command`` can't."""
    return {**options, "simulate": True} if demo_mode() else options


_cookies_lock = threading.Lock()


@contextmanager
def signed_in_with(cookies: Path | None) -> Iterator[Path | None]:
    """A copy of the ``cookies`` file for one run of yt-dlp, and what that run renewed kept in the file afterwards.

    yt-dlp writes its cookies back into the file it was given when it ends, by emptying the file and writing it
    again. Runs at the same time would read that half-written file and run signed out, so each gets a copy of its
    own. The file takes the copy's cookies when the run changed them and nothing else changed the file meanwhile."""
    if cookies is None:
        yield None
        return
    try:
        original = cookies.read_bytes()
    except OSError:
        # yt-dlp says what is wrong with the file.
        yield cookies
        return
    with tempfile.TemporaryDirectory(prefix="vodloft-cookies-") as directory:
        own = Path(directory) / "cookies.txt"
        own.write_bytes(original)
        os.chmod(own, 0o600)
        yield own
        _keep_renewed(cookies, original, own)


def _keep_renewed(cookies: Path, original: bytes, own: Path) -> None:
    try:
        renewed = own.read_bytes()
    except OSError:
        return
    if renewed == original or not cookie_lines(renewed.decode(errors="replace")):
        return
    with _cookies_lock:
        try:
            if cookies.read_bytes() != original:
                # The user uploaded new cookies, or another run kept what it renewed.
                return
        except OSError:
            return
        # Written beside the file and moved over it, so a run that reads it meanwhile never sees half a file.
        temporary = cookies.with_name(f"{cookies.name}.{os.getpid()}.tmp")
        temporary.write_bytes(renewed)
        os.chmod(temporary, 0o600)
        os.replace(temporary, cookies)


def run_json(*args: str, cookies: Path | None = None, partial: bool = False) -> dict:
    """Run yt-dlp with ``-J`` and return the info it prints, signed in with the ``cookies`` file when one is given.

    With ``partial``, for a run with ``--ignore-errors``, what yt-dlp printed counts even though it ended with an
    error: it still prints what it found before a page that failed, but ends with an error whenever one was
    reported."""
    try:
        with signed_in_with(cookies) as own:
            result = subprocess.run(
                [*command(cookies=own), "--no-progress", "-J", *args], capture_output=True, text=True,
                timeout=LOOKUP_TIMEOUT_SECONDS, check=False,
            )
    except subprocess.TimeoutExpired as exc:
        raise YtDlpError("yt-dlp took too long to look up this link") from exc
    if result.returncode != 0 and not (partial and result.stdout.strip()):
        raise YtDlpError(error_message(result.stderr))
    try:
        info = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        if result.returncode != 0:
            raise YtDlpError(error_message(result.stderr)) from exc
        raise YtDlpError("yt-dlp returned no information for this link") from exc
    if not isinstance(info, dict):
        raise YtDlpError("yt-dlp returned no information for this link")
    return info


def run_listing(
    *args: str, cookies: Path | None = None, listed: Callable[[int], None] | None = None,
) -> list[dict]:
    """The entries of the flat listing of the page that is the last argument, as ``run_json`` with
    ``--flat-playlist`` gives them, read as yt-dlp lists them page by page. ``listed`` hears how many it listed so
    far. The run may go on for as long as yt-dlp keeps listing: only a pause of ``LOOKUP_TIMEOUT_SECONDS`` without
    a new entry ends it."""
    with signed_in_with(cookies) as own:
        return _listing(args, own, listed)


def _listing(args: tuple[str, ...], cookies: Path | None, listed: Callable[[int], None] | None) -> list[dict]:
    process = subprocess.Popen(
        [*command(cookies=cookies), "--no-progress", "--flat-playlist", "--lazy-playlist", "-j", *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    errors: list[str] = []
    # stderr is read beside stdout, so a long list of warnings never fills its pipe and stops yt-dlp.
    reader = threading.Thread(target=lambda: errors.extend(process.stderr), daemon=True)
    reader.start()
    heard = threading.Event()
    stalled = threading.Event()

    def watch() -> None:
        while process.poll() is None:
            if not heard.wait(LOOKUP_TIMEOUT_SECONDS) and process.poll() is None:
                stalled.set()
                process.kill()
                return
            heard.clear()

    threading.Thread(target=watch, daemon=True).start()
    entries = []
    for line in process.stdout:
        heard.set()
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        # A link to a single video lists that video, not a page of entries.
        if isinstance(entry, dict) and "playlist_index" in entry:
            entries.append(entry)
            if listed is not None:
                listed(len(entries))
    process.wait()
    heard.set()
    reader.join()
    if stalled.is_set():
        raise YtDlpError("yt-dlp took too long to look up this link")
    if process.returncode != 0:
        raise YtDlpError(error_message("".join(errors)))
    return entries


def run_json_lines(
    *args: str, cookies: Path | None = None, timeout: float = LOOKUP_TIMEOUT_SECONDS,
    looked_up: Callable[[int], None] | None = None,
) -> tuple[list[dict], dict[str, str]]:
    """Run yt-dlp with ``-j`` over several links at once, the last arguments, and return the info of each one it
    could look up, and the error of each it couldn't by the video's id; it goes on past a link it can't. One run
    saves starting yt-dlp for every link. Each info's ``original_url`` is the link it was given. ``looked_up`` hears
    how many links yt-dlp has looked up so far, as it goes."""
    with signed_in_with(cookies) as own:
        return _json_lines(args, own, timeout, looked_up)


def _json_lines(
    args: tuple[str, ...], cookies: Path | None, timeout: float, looked_up: Callable[[int], None] | None,
) -> tuple[list[dict], dict[str, str]]:
    process = subprocess.Popen(
        [*command(cookies=cookies), "--no-progress", "--ignore-errors", "-j", *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    stderr: list[str] = []
    # stderr is read beside stdout, so a long list of warnings never fills its pipe and stops yt-dlp.
    reader = threading.Thread(target=lambda: stderr.extend(process.stderr), daemon=True)
    reader.start()
    infos: list[dict] = []
    expired = threading.Event()

    def expire() -> None:
        expired.set()
        process.kill()

    timer = threading.Timer(timeout, expire)
    timer.start()
    try:
        for line in process.stdout:
            try:
                info = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(info, dict):
                infos.append(info)
                if looked_up is not None:
                    looked_up(len(infos))
        process.wait()
        reader.join()
    finally:
        timer.cancel()
        if process.poll() is None:
            # The run was given up, such as by work that was stopped.
            process.kill()
            process.wait()
    if expired.is_set():
        raise YtDlpError("yt-dlp took too long to look up these links")
    errors = {match[1]: match[2] for match in _ERROR_LINE.finditer("".join(stderr))}
    return infos, errors


def version(prog: tuple[str, ...] | None = None) -> str | None:
    try:
        result = subprocess.run(
            [*(prog or program()), "--version"], capture_output=True, text=True, timeout=60, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _read_state() -> dict:
    try:
        state = json.loads(_state_path().read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _write_state(**values) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**_read_state(), **values}))


def _parse_time(value) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def last_update() -> tuple[datetime | None, str | None]:
    """When the last update succeeded, and why the one after it failed."""
    state = _read_state()
    return _parse_time(state.get("last_update_at")), state.get("last_update_error")


def update_due(now: datetime | None = None) -> bool:
    last = _parse_time(_read_state().get("last_update_at"))
    return last is None or (now or datetime.now(timezone.utc)) - last >= UPDATE_INTERVAL


def _release_checksum() -> str:
    """The SHA-256 that yt-dlp publishes for its release program."""
    response = requests.get(CHECKSUMS_URL, timeout=60)
    response.raise_for_status()
    for line in response.text.splitlines():
        checksum, _, name = line.strip().partition("  ")
        if name == "yt-dlp":
            return checksum.lower()
    raise YtDlpError("The yt-dlp release lists no checksum for its program")


def update() -> str:
    """Fetch the latest yt-dlp release and use it from now on. Returns its version.

    The release only replaces the current program when it matches the checksum
    yt-dlp publishes with it.
    """
    with _update_lock:
        target = updated_program_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        download: Path | None = None
        try:
            expected = _release_checksum()
            digest = hashlib.sha256()
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".yt-dlp-", delete=False) as handle:
                download = Path(handle.name)
                with requests.get(RELEASE_URL, stream=True, timeout=60) as response:
                    response.raise_for_status()
                    for chunk in response.iter_content(1024 * 1024):
                        handle.write(chunk)
                        digest.update(chunk)
            if digest.hexdigest() != expected:
                raise YtDlpError("The downloaded yt-dlp release does not match its published checksum")
            new_version = version((sys.executable, str(download)))
            if new_version is None:
                raise YtDlpError("The downloaded yt-dlp release does not run")
            os.replace(download, target)
        except Exception as exc:
            if download is not None:
                download.unlink(missing_ok=True)
            _write_state(last_update_error=str(exc))
            raise
        _write_state(last_update_at=datetime.now(timezone.utc).isoformat(), last_update_error=None)
        return new_version

