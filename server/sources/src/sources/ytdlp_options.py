"""Your own yt-dlp options, checked one line at a time with yt-dlp's own parser.

A Local Media Profile and a Collection can each add yt-dlp options to the
downloads yt-dlp makes for them. Every line is read the way yt-dlp reads an
option file, then checked: options VODLoft has to control itself are blocked
with the reason, and options VODLoft already has a setting for point to that
setting. Only lines that pass are ever handed to yt-dlp, and VODLoft's own
options come after them, so they can never change where files go.
"""
from __future__ import annotations

import contextlib
import functools
from contextlib import contextmanager
from contextvars import ContextVar
import io
import optparse
import shlex
from dataclasses import dataclass
from typing import Iterator, Literal

import yt_dlp
from yt_dlp.options import create_parser

from config.demo import demo_mode
from progress_plan import PlanTracker

LineStatus = Literal["valid", "blocked", "has_setting", "invalid"]
Setting = Literal[
    "quality", "subtitles", "thumbnails", "metadata", "file_names", "sponsorblock", "which_episodes", "cookies",
    "chapters", "file_date", "download_speed",
]

MAX_OPTIONS_LENGTH = 8000

# Options VODLoft must control itself, by yt-dlp's name for them.
_BLOCKED: dict[str, str] = {
    **dict.fromkeys(("outtmpl", "paths", "outtmpl_na_placeholder"),
                    "VODLoft decides where files go and what they are called with the output template"),
    **dict.fromkeys(("format", "format_sort", "format_sort_force"),
                    "VODLoft picks the format from the Quality setting, which a format choice here would bypass"),
    **dict.fromkeys(("exec_cmd", "exec_before_dl_cmd", "add_postprocessors", "plugin_dirs", "external_downloader",
                     "external_downloader_args", "postprocessor_args"),
                    "Runs other programs or plugins on the server"),
    **dict.fromkeys(("config_locations", "ignoreconfig", "batchfile", "load_info_filename", "_"),
                    "Reads more options or links from somewhere else"),
    **dict.fromkeys(("enable_file_urls", "load_pages"), "Reads files on the server"),
    **dict.fromkeys(("cachedir", "rm_cachedir"), "Writes to or removes a folder on the server"),
    **dict.fromkeys(("forceprint", "print_to_file", "progress_template", "progress_with_newline", "quiet", "noprogress",
                     "simulate", "skip_download", "dumpjson", "dump_single_json", "geturl", "gettitle", "getid",
                     "getthumbnail", "getdescription", "getduration", "getfilename", "getformat", "listformats", "print_json",
                     "listsubtitles", "list_thumbnails", "verbose", "dump_intermediate_pages", "write_pages",
                     "print_traffic", "extract_flat", "no_color", "color", "consoletitle"),
                    "VODLoft follows the download through what yt-dlp prints, which this changes"),
    **dict.fromkeys(("noplaylist", "playlist_items", "playliststart", "playlistend", "playlist_reverse",
                     "playlist_random", "lazy_playlist", "download_archive", "break_on_existing", "break_per_url"),
                    "VODLoft downloads one video at a time and keeps track of what it downloaded itself"),
    **dict.fromkeys(("test",), "Downloads only the first few kilobytes, which VODLoft would keep as the whole video"),
    **dict.fromkeys(("no_warnings",),
                    "VODLoft reads yt-dlp's warnings to notice a site holding better versions back, and tries again later"),
    **dict.fromkeys(("hls_split_discontinuity",), "Can split one video into several files, and VODLoft keeps one file"),
    **dict.fromkeys(("ignore_no_formats_error",),
                    "Ends without a file and without saying why, so VODLoft could only try again and again"),
    **dict.fromkeys(("download_ranges",),
                    "VODLoft keeps whole videos; only split chapters download a part of one, as an episode of its own"),
    **dict.fromkeys(("update_self",), "VODLoft keeps yt-dlp up to date itself"),
    **dict.fromkeys(("ffmpeg_location",), "VODLoft's download settings say where ffmpeg is"),
    **dict.fromkeys(("split_chapters",), "VODLoft keeps one file per video"),
    **dict.fromkeys(("usenetrc", "netrc_location", "netrc_cmd", "username", "password", "twofactor", "videopassword",
                     "ap_mso", "ap_username", "ap_password", "client_certificate", "client_certificate_key",
                     "client_certificate_password"),
                    "Sign-in details would be stored as plain text here"),
}

# Options VODLoft already has a setting for.
_HAS_SETTING: dict[str, Setting] = {
    **dict.fromkeys(("merge_output_format", "remuxvideo", "recodevideo", "extractaudio", "audioformat",
                     "prefer_free_formats", "allow_multiple_audio_streams", "allow_multiple_video_streams"), "quality"),
    **dict.fromkeys(("writesubtitles", "writeautomaticsub", "subtitleslangs", "embedsubtitles", "subtitlesformat",
                     "convertsubtitles", "allsubtitles"), "subtitles"),
    **dict.fromkeys(("writethumbnail", "embedthumbnail", "convertthumbnails", "write_all_thumbnails"), "thumbnails"),
    **dict.fromkeys(("addmetadata", "embed_infojson", "writeinfojson", "writedescription"), "metadata"),
    **dict.fromkeys(("restrictfilenames", "windowsfilenames", "trim_file_name"), "file_names"),
    **dict.fromkeys(("sponsorblock_mark", "sponsorblock_remove", "no_sponsorblock", "sponsorblock_chapter_title",
                     "sponsorblock_api"), "sponsorblock"),
    **dict.fromkeys(("match_filter", "breaking_match_filter", "dateafter", "datebefore", "date", "min_filesize",
                     "max_filesize", "min_views", "max_views", "age_limit", "matchtitle", "rejecttitle",
                     "break_on_reject", "max_downloads"), "which_episodes"),
    **dict.fromkeys(("remove_chapters",), "chapters"),
    **dict.fromkeys(("updatetime",), "file_date"),
    **dict.fromkeys(("ratelimit",), "download_speed"),
    **dict.fromkeys(("cookiefile", "cookiesfrombrowser", "no_cookies", "no_cookies_from_browser"), "cookies"),
}


@dataclass(frozen=True)
class OptionLine:
    """One line of options and what VODLoft makes of it."""

    line: int
    """The line number, from 1."""
    text: str
    status: LineStatus
    message: str = ""
    setting: Setting | None = None
    """For ``has_setting``, the VODLoft setting that does this."""


class OptionsRefused(ValueError):
    """At least one line can not be used; the message names the first."""


def _matched(tokens: list[str]) -> list[tuple[str, str]]:
    """Each option in ``tokens`` as (as written, yt-dlp's name), matched the way yt-dlp's parser matches it."""
    return [(written, dest) for _start, _end, written, dest in _spans(tokens)]


def _spans(tokens: list[str]) -> list[tuple[int, int, str, str]]:
    """Each option in ``tokens`` as (first token, token after its value, as written, yt-dlp's name)."""
    parser = create_parser()
    found: list[tuple[int, int, str, str]] = []
    index = 0
    while index < len(tokens):
        start = index
        token = tokens[index]
        index += 1
        if token == "--":
            found.extend((position, position + 1, tokens[position], "url") for position in range(index, len(tokens)))
            break
        if not token.startswith("-") or token == "-":
            found.append((start, index, token, "url"))
            continue
        if token.startswith("--"):
            name, equals, _rest = token.partition("=")
            try:
                name = parser._match_long_opt(name)
            except Exception:
                found.append((start, index, name, "unknown"))
                continue
            option = parser._long_opt[name]
            inline = bool(equals)
        else:
            name = token[:2]
            option = parser._short_opt.get(name)
            if option is None:
                found.append((start, index, name, "unknown"))
                continue
            inline = len(token) > 2
        if option.takes_value():
            index += (option.nargs or 1) - (1 if inline else 0)
        found.append((start, index, name, option.dest or name))
    return found


def _parse_error(tokens: list[str]) -> str | None:
    stderr = io.StringIO()
    try:
        with contextlib.redirect_stderr(stderr):
            yt_dlp.parse_options(["--ignore-config", *tokens])
    except SystemExit:
        return _last_error(stderr.getvalue())
    except optparse.OptParseError as exc:
        return _last_error(str(exc))
    except (ValueError, TypeError) as exc:
        return str(exc)
    return None


def _last_error(output: str) -> str:
    lines = [line for line in output.strip().splitlines() if line.strip()]
    message = lines[-1] if lines else "yt-dlp does not accept this line"
    return message.split("error: ", 1)[-1].strip()


def _check_line(number: int, text: str) -> OptionLine | None:
    try:
        tokens = shlex.split(text, comments=True)
    except ValueError as exc:
        return OptionLine(number, text, "invalid", f"Can not be read: {exc}")
    if not tokens:
        return None
    options = _matched(tokens)
    for written, dest in options:
        if dest == "unknown":
            return OptionLine(number, text, "invalid", f"yt-dlp has no option {written}")
        if dest == "url":
            return OptionLine(number, text, "blocked", f"'{written}' is not an option; a web address here would be downloaded too")
    for written, dest in options:
        if dest in _BLOCKED:
            return OptionLine(number, text, "blocked", f"{written}: {_BLOCKED[dest]}")
    for written, dest in options:
        if dest in _HAS_SETTING:
            return OptionLine(number, text, "has_setting", f"{written}: VODLoft already has a setting for this", _HAS_SETTING[dest])
    error = _parse_error(tokens)
    if error is not None:
        return OptionLine(number, text, "invalid", error)
    return OptionLine(number, text, "valid")


def check_ytdlp_options(text: str) -> list[OptionLine]:
    """Every line with options in ``text``, checked. Blank lines and comments are left out."""
    checked = (_check_line(number, line) for number, line in enumerate(text.splitlines(), start=1))
    return [line for line in checked if line is not None]


def ytdlp_option_arguments(text: str) -> tuple[str, ...]:
    """The options in ``text`` as arguments for yt-dlp, refusing them when any line can not be used."""
    if len(text) > MAX_OPTIONS_LENGTH:
        raise OptionsRefused(f"Keep your own yt-dlp options under {MAX_OPTIONS_LENGTH} characters")
    lines = check_ytdlp_options(text)
    if lines and demo_mode():
        # The public demo runs yt-dlp only with VODLoft's own options, also any saved before it became a demo.
        raise OptionsRefused("Your own yt-dlp options can't be used in the VODLoft demo")
    arguments: list[str] = []
    for line in lines:
        if line.status != "valid":
            raise OptionsRefused(f"Line {line.line}: {line.message}")
        arguments.extend(shlex.split(line.text, comments=True))
    return tuple(arguments)


_UNPLAYABLE = "allow_unplayable_formats"


def without_unplayable_formats(arguments: tuple[str, ...]) -> tuple[str, ...]:
    """``arguments`` without ``--allow-unplayable-formats`` and ``--no-allow-unplayable-formats``.

    With it, yt-dlp merges and converts nothing, so it is only kept for media that needs it.
    """
    tokens = list(arguments)
    return tuple(
        token for start, end, _written, dest in _spans(tokens) if dest != _UNPLAYABLE for token in tokens[start:end]
    )


@functools.lru_cache(maxsize=256)
def allows_unplayable_formats(text: str) -> bool:
    """Whether the options in ``text`` turn on yt-dlp's ``--allow-unplayable-formats``.

    yt-dlp then also offers formats it can not play back, such as ones protected by DRM, and saves them as the
    site has them. VODLoft only passes the option on: it never changes what yt-dlp downloads. Options that can not
    be used are never handed to yt-dlp, so they turn nothing on. The last of ``--allow-unplayable-formats`` and
    ``--no-allow-unplayable-formats`` wins, as in yt-dlp.
    """
    try:
        arguments = ytdlp_option_arguments(text)
    except OptionsRefused:
        return False
    parser = create_parser()
    allowed = False
    for written, dest in _matched(list(arguments)):
        if dest == _UNPLAYABLE:
            option = parser._long_opt.get(written) or parser._short_opt.get(written)
            allowed = option is not None and option.action == "store_true"
    return allowed
# Options that change how yt-dlp reaches a site rather than what it downloads, by yt-dlp's name for them. They
# go with every yt-dlp VODLoft runs for a Collection: its lookups, scans and streams as well as its downloads.
_EVERY_CALL = frozenset((
    "proxy", "geo_verification_proxy", "impersonate", "extractor_args", "user_agent", "referer", "headers",
    "geo_bypass", "source_address", "socket_timeout", "no_check_certificate", "prefer_insecure",
    "legacy_server_connect", "extractor_retries", "sleep_interval_requests", "remote_components",
))


def every_call_arguments(text: str) -> tuple[str, ...]:
    """The options in ``text`` that change how yt-dlp reaches a site, for every yt-dlp VODLoft runs; none when any
    line can not be used, since such options are never handed to yt-dlp."""
    try:
        tokens = list(ytdlp_option_arguments(text))
    except OptionsRefused:
        return ()
    return tuple(
        token for start, end, _written, dest in _spans(tokens) if dest in _EVERY_CALL for token in tokens[start:end]
    )


_call_options: ContextVar[tuple[str, ...]] = ContextVar("ytdlp_call_options", default=())


@contextmanager
def call_options(arguments: tuple[str, ...]) -> Iterator[None]:
    """Run every yt-dlp started inside this block with these options too (see ``every_call_arguments``)."""
    token = _call_options.set(arguments)
    try:
        yield
    finally:
        _call_options.reset(token)


def current_call_options() -> tuple[str, ...]:
    """The options ``call_options`` gives every yt-dlp started now."""
    return _call_options.get()


_run_plan: ContextVar[PlanTracker | None] = ContextVar("ytdlp_run_plan", default=None)


@contextmanager
def runs_shown_in(plan: PlanTracker) -> Iterator[None]:
    """Show in this plan what yt-dlp runs started inside this block do besides the work they are for, such as trying a
    Site again as a browser."""
    token = _run_plan.set(plan)
    try:
        yield
    finally:
        _run_plan.reset(token)


def current_run_plan() -> PlanTracker | None:
    """The plan ``runs_shown_in`` shows yt-dlp runs started now in."""
    return _run_plan.get()


def _keep(options: tuple[str, ...], plan: PlanTracker | None) -> None:
    _call_options.set(options)
    _run_plan.set(plan)


def keep_call_options() -> dict:
    """``ThreadPoolExecutor`` arguments that give its threads the ``call_options`` of this thread, and the plan its
    yt-dlp runs are shown in (``runs_shown_in``).

    A thread starts without them, so yt-dlp started there would leave them out.
    """
    return {"initializer": _keep, "initargs": (current_call_options(), current_run_plan())}
