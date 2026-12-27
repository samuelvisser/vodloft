from __future__ import annotations

import logging


def _access_record(path: str) -> logging.LogRecord:
    return logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:12345", "GET", path, "1.1", 200),
        exc_info=None,
    )


def test_logs_endpoint_access_is_not_captured():
    from backend.logging_buffer import is_logs_endpoint_access

    assert is_logs_endpoint_access(_access_record("/api/v1/logs"))
    assert is_logs_endpoint_access(_access_record("/api/v1/logs?limit=20000&level=INFO"))


def test_other_access_logs_are_still_captured():
    from backend.logging_buffer import is_logs_endpoint_access

    assert not is_logs_endpoint_access(_access_record("/api/v1/pull"))
    assert not is_logs_endpoint_access(_access_record("/api/v1/tasks/ledger?limit=100"))


def test_logs_endpoint_returns_newest_records_shortened_and_without_pull_requests(monkeypatch):
    from datetime import datetime, timezone

    from backend.api.endpoints.logs import router as logs_router
    from backend.logging_buffer import ApplicationLogEntry

    now = datetime.now(timezone.utc)
    entries = [
        ApplicationLogEntry(id=i, timestamp=now, level="INFO", logger="vodloft", message=f"record {i}")
        for i in range(1, 1501)
    ]
    entries.append(
        ApplicationLogEntry(
            id=1501, timestamp=now, level="INFO", logger="uvicorn.access",
            message='127.0.0.1:1 - "GET /api/v1/pull?since=1 HTTP/1.1" 200',
        )
    )
    entries.append(ApplicationLogEntry(id=1502, timestamp=now, level="INFO", logger="vodloft", message="x" * 50_000))
    monkeypatch.setattr(logs_router, "get_application_logs", lambda: entries)

    page = logs_router.application_logs(
        level=None, search=None, hide_pull_requests=True, before=None, after=None, limit=1_000
    )

    assert page.total == 1501
    assert len(page.items) == 1_000
    assert page.items[0].id == 502
    assert all(item.logger != "uvicorn.access" for item in page.items)
    assert page.items[-1].message.startswith("x" * 10_000)
    assert page.items[-1].message.endswith("(40,000 more characters)")


def test_logs_endpoint_pages_before_and_after_a_record(monkeypatch):
    from datetime import datetime, timezone

    from backend.api.endpoints.logs import router as logs_router
    from backend.logging_buffer import ApplicationLogEntry

    now = datetime.now(timezone.utc)
    entries = [
        ApplicationLogEntry(id=i, timestamp=now, level="ERROR" if i % 2 else "INFO", logger="vodloft", message=str(i))
        for i in range(1, 101)
    ]
    monkeypatch.setattr(logs_router, "get_application_logs", lambda: entries)

    def page(**kwargs):
        options = {"level": None, "search": None, "hide_pull_requests": False, "before": None, "after": None}
        return logs_router.application_logs(**(options | kwargs))

    newest = page(limit=10)
    assert [item.id for item in newest.items] == list(range(91, 101))
    assert (newest.total, newest.has_older, newest.has_newer) == (100, True, False)

    older = page(before=91, limit=10)
    assert [item.id for item in older.items] == list(range(81, 91))
    assert older.has_older and older.has_newer

    first = page(before=6, limit=10)
    assert [item.id for item in first.items] == list(range(1, 6))
    assert not first.has_older

    newer = page(after=50, limit=10)
    assert [item.id for item in newer.items] == list(range(51, 61))
    assert newer.has_newer

    errors = page(level="ERROR", after=94, limit=10)
    assert [item.id for item in errors.items] == [95, 97, 99]
    assert (errors.total, errors.has_older, errors.has_newer) == (50, True, False)


def test_logs_endpoint_level_shows_that_level_and_every_more_severe_one(monkeypatch):
    from datetime import datetime, timezone

    from backend.api.endpoints.logs import router as logs_router
    from backend.logging_buffer import ApplicationLogEntry

    now = datetime.now(timezone.utc)
    levels = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    entries = [
        ApplicationLogEntry(id=i, timestamp=now, level=name, logger="vodloft", message=name)
        for i, name in enumerate(levels, start=1)
    ]
    monkeypatch.setattr(logs_router, "get_application_logs", lambda: entries)

    def shown(level):
        page = logs_router.application_logs(
            level=level, search=None, hide_pull_requests=False, before=None, after=None, limit=1_000
        )
        return page.level, [item.level for item in page.items]

    assert shown("DEBUG") == ("DEBUG", levels)
    assert shown("WARNING") == ("WARNING", ["WARNING", "ERROR", "CRITICAL"])
    assert shown("CRITICAL") == ("CRITICAL", ["CRITICAL"])

    class Configured:
        log_level = "ERROR"

    monkeypatch.setattr(logs_router, "get_settings", lambda: Configured())
    assert shown(None) == ("ERROR", ["ERROR", "CRITICAL"])


def test_the_tokens_of_feeds_channels_and_shares_are_left_out_of_the_access_log():
    from backend.logging_buffer import get_application_logs, install_application_log_handler

    install_application_log_handler()
    access = logging.getLogger("uvicorn.access")
    for path in (
        "/feeds/rss/s3cretToken_1/show.xml", "/iptv/s3cretToken_2/playlist.m3u", "/webdav/s3cretToken_3/Show/e.mkv",
        "/live/tv/s3cretToken_4/12.m3u8", "/player_api.php?username=tv&password=s3cretToken_5&action=get_live_streams",
    ):
        access.handle(_access_record(path))
    access.handle(_access_record("/iptv/off-air.ts"))

    messages = [entry.message for entry in get_application_logs()[-6:]]
    assert not any("s3cretToken" in message for message in messages)
    assert [message.split()[3] for message in messages] == [
        "/feeds/rss/<token>/show.xml", "/iptv/<token>/playlist.m3u", "/webdav/<token>/Show/e.mkv",
        "/live/<username>/<password>/12.m3u8", "/player_api.php?username=<hidden>&password=<hidden>&action=get_live_streams",
        "/iptv/off-air.ts",
    ]
