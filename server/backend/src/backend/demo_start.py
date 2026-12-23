"""The public demo's starting state, and the loop that brings the demo back to it every hour.

The starting state is a copy of the config folder (with the SQLite database) and of the download folder, kept in
the config folder as ``demo-start``. ``backend-api demo serve`` runs VODLoft from it until the next whole hour,
stops VODLoft, puts the starting state back, and starts VODLoft again. ``backend-api demo save`` makes what the demo
holds now its starting state, such as after adding the collections every visitor should find.

After an update of VODLoft the starting state is migrated once and saved again (``upgrade_start``), so the
migrations don't run again on every reset.
"""
from __future__ import annotations

import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from config import get_settings, reload_settings
from config.demo import next_reset
from config.settings.base import get_config_path

from backend.db.alembic_version import SETTINGS_VERSION_COLUMN, SETTINGS_VERSION_TABLE
from backend.db.background_migrations import get_background_migration_head_revision

START_FOLDER = "demo-start"

# What stays in the config folder when the demo starts over: the demo's own secrets, its logs, the yt-dlp it
# updated to and that program's caches belong to the server, not to what visitors did.
_KEPT = frozenset((START_FOLDER, "keyring", "logs", "home", "yt-dlp", ".downloads-owner", "locks"))

_STOP_SECONDS = 30
"""How long VODLoft gets to stop before it is killed."""

_UPGRADE_SECONDS = 2 * 60 * 60
"""How long the background migrations of an update get before the demo gives up starting."""


class DemoError(RuntimeError):
    """The demo can not start over, and says why."""


def config_folder() -> Path:
    return get_config_path().parent


def start_folder() -> Path:
    return config_folder() / START_FOLDER


def _database() -> Path:
    settings = get_settings()
    if settings.database_url:
        raise DemoError("The VODLoft demo runs on SQLite: it starts over from a copy of its database file")
    return Path(settings.database_path)


def _database_files(database: Path) -> set[str]:
    """The names of the database file and SQLite's files beside it, which are copied as one database."""
    return {database.name, *(database.name + suffix for suffix in ("-wal", "-shm", "-journal"))}


def _clearable(folder: Path, what: str) -> Path:
    """``folder``, which the demo empties when it starts over: never a whole disk, nor one that holds the config."""
    folder = folder.resolve()
    config = config_folder().resolve()
    if folder == Path(folder.anchor) or folder == config or config.is_relative_to(folder):
        raise DemoError(f"The demo empties its {what} when it starts over, which {folder} can not be")
    return folder


def _download_root() -> Path:
    root = _clearable(Path(get_settings().download_settings.download_root), "download folder")
    if root.is_relative_to(config_folder().resolve()):
        raise DemoError(f"The demo empties its download folder when it starts over, which {root} can not be")
    return root


def _clear(folder: Path, *, keep: frozenset[str] = frozenset()) -> None:
    """Remove everything in ``folder`` but the names in ``keep``."""
    if not folder.is_dir():
        return
    for entry in folder.iterdir():
        if entry.name in keep:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _copy_folder(source: Path, target: Path, *, skip: frozenset[str] = frozenset()) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for entry in source.iterdir():
        if entry.name in skip:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.copytree(entry, target / entry.name, symlinks=True)
        else:
            shutil.copy2(entry, target / entry.name, follow_symlinks=False)


def save_start() -> Path:
    """Make what the demo holds now its starting state. The database is copied with SQLite's own backup, so this
    works while the demo runs."""
    database, downloads = _database(), _download_root()
    staging = config_folder() / f"{START_FOLDER}.part"
    shutil.rmtree(staging, ignore_errors=True)
    _copy_folder(config_folder(), staging / "config", skip=_KEPT | _database_files(database) | {staging.name})
    if database.is_file():
        with sqlite3.connect(database) as live, sqlite3.connect(staging / "database.db") as copy:
            live.backup(copy)
    if downloads.is_dir():
        _copy_folder(downloads, staging / "downloads")
    shutil.rmtree(start_folder(), ignore_errors=True)
    staging.rename(start_folder())
    return start_folder()


def restore_start() -> None:
    """Put the starting state back. VODLoft must not be running. A starting state saved before VODLoft made its
    database starts as a new VODLoft."""
    saved = start_folder()
    if not (saved / "config").is_dir():
        raise DemoError(f"The demo has no starting state in {saved}: run 'backend-api demo save' first")
    database = _database()
    # Wherever they are, nothing a visitor left in VODLoft's other folders stays: pictures it kept, its stream cache,
    # quick downloads, half-done downloads. Emptied first: by default they are in the config
    # or download folder, which then get what was saved.
    settings = get_settings().download_settings
    for folder, what in (
        (settings.temporary_download_root, "folder for downloads in progress"),
        (settings.lock_root, "lock folder"),
        (settings.thumbnail_root, "thumbnail folder"),
        (settings.stream_cache_root, "stream cache"),
        (settings.quick_download_root, "quick download folder"),
    ):
        _clear(_clearable(Path(folder), what))
    _clear(config_folder(), keep=_KEPT | {f"{START_FOLDER}.part"})
    for name in _database_files(database):
        (database.parent / name).unlink(missing_ok=True)
    _copy_folder(saved / "config", config_folder())
    if (saved / "database.db").is_file():
        database.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(saved / "database.db", database)
    # The starting state's own config.yml may name other folders.
    reload_settings()
    downloads = _download_root()
    downloads.mkdir(parents=True, exist_ok=True)
    _clear(downloads)
    if (saved / "downloads").is_dir():
        _copy_folder(saved / "downloads", downloads)


def _backend(*arguments: str) -> list[str]:
    return [sys.executable, "-m", "backend", *arguments]


def _revisions() -> tuple[str | None, str | None]:
    """The database's migration revision and background migration revision, (None, None) without a database."""
    database = _database()
    if not database.is_file():
        return None, None
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
        try:
            row = connection.execute(
                f"SELECT {SETTINGS_VERSION_COLUMN}, background_migration_version FROM {SETTINGS_VERSION_TABLE} "
                "ORDER BY id LIMIT 1"
            ).fetchone()
        except sqlite3.OperationalError:
            return None, None
    return (row[0], row[1]) if row else (None, None)


def _stop(running: subprocess.Popen) -> None:
    if running.poll() is not None:
        return
    running.terminate()
    try:
        running.wait(_STOP_SECONDS)
    except subprocess.TimeoutExpired:
        running.kill()
        running.wait()


def _private_port() -> int:
    """A free port on this machine only, so no visitor reaches VODLoft while it migrates the starting state."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def upgrade_start() -> bool:
    """Migrate the starting state to this VODLoft and save it again, when an update brought new migrations.

    The database migrations run first; VODLoft then runs where no visitor can reach it until its background
    migrations are done, and what it holds then becomes the starting state. The demo opens to visitors only after
    that, so nothing a visitor does becomes part of the starting state. Returns whether it was saved again."""
    restore_start()
    before = _revisions()
    subprocess.run(_backend("db", "upgrade"), check=True)
    head = get_background_migration_head_revision()
    if _revisions() == before and before[1] == head:
        return False
    if _revisions()[1] != head:
        print("[demo] Running the background migrations of this update on the starting state", flush=True)
        running = subprocess.Popen(_backend("run", "--host", "127.0.0.1", "--port", str(_private_port())))
        try:
            deadline = time.monotonic() + _UPGRADE_SECONDS
            while _revisions()[1] != head:
                if running.poll() is not None:
                    raise DemoError("VODLoft stopped while it migrated the demo's starting state")
                if time.monotonic() > deadline:
                    raise DemoError("The background migrations of this update did not finish on the demo's "
                                    "starting state: see VODLoft's log")
                time.sleep(2)
        finally:
            _stop(running)
    save_start()
    print("[demo] Saved the migrated starting state", flush=True)
    return True


def serve(host: str, port: int) -> int:
    """Run the demo, starting it over on every whole hour. Returns VODLoft's exit status when it stops by itself."""
    _database()
    if not (start_folder() / "config").is_dir():
        # The first start: what this VODLoft holds now, usually nothing at all, is where the demo starts from.
        subprocess.run(_backend("db", "upgrade"), check=True)
        save_start()
        print(f"[demo] Saved the demo's starting state in {start_folder()}", flush=True)

    running: subprocess.Popen | None = None

    def stop(*_args) -> None:
        if running is not None:
            _stop(running)
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    upgrade_start()
    while True:
        print("[demo] Starting the demo over", flush=True)
        restore_start()
        subprocess.run(_backend("db", "upgrade"), check=True)
        reset_at = next_reset()
        running = subprocess.Popen(_backend("run", "--host", host, "--port", str(port)))
        while running.poll() is None and datetime.now(timezone.utc) < reset_at:
            time.sleep(min(5.0, max(0.1, (reset_at - datetime.now(timezone.utc)).total_seconds())))
        if running.poll() is not None:
            return running.returncode
        _stop(running)
