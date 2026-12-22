"""Noticing problems: what Needs attention finds, tasks that keep failing, a full disk, a Source that needs you, and
updates."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from importlib.metadata import PackageNotFoundError, version

import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.core import write_when_changed
from backend.db.models import NotificationEvent as EventRow
from backend.services import attention_checks
from backend.services.attention import (
    Found, is_open, open_state, remind_open_states, resolve_others, resolve_state, sync_states,
)
from backend.services.disk_space import read_only_disks
from backend.services.health import disk_almost_full, disk_space
from config import get_settings
from sources import all_sources
from task_manager.scheduler.db.TaskDefinition import TaskDefinition
from task_manager.scheduler.db.TaskRun import TaskRun
from task_manager.scheduler.types import TaskStatus
from backend.types.happenings import Happening

from .events import emit

logger = logging.getLogger(__name__)

_LOOK_BACK = timedelta(hours=2)
_FAILURES_IN_A_ROW = 3
_RELEASES_URL = "https://api.github.com/repos/samuelvisser/vodloft/releases/latest"
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def _already(session: Session, event: Happening, marker: str) -> bool:
    return session.scalar(select(EventRow.id).where(
        EventRow.event == event.value, EventRow.data["marker"].as_string() == marker,
    ).limit(1)) is not None


def failing_tasks(session: Session, now: datetime) -> int:
    """A task whose last few runs all failed stays a problem until it runs fine again."""
    failing: set[str] = set()
    for definition in session.scalars(select(TaskDefinition).where(TaskDefinition.key.notin_(attention_checks.DOWNLOAD_TASKS))):
        runs = session.scalars(
            select(TaskRun)
            .where(TaskRun.definition_id == definition.id, TaskRun.status.in_((TaskStatus.SUCCEEDED, TaskStatus.FAILED)))
            .order_by(TaskRun.finished_at.desc())
            .limit(_FAILURES_IN_A_ROW)
        ).all()
        if not runs or runs[0].status != TaskStatus.FAILED:
            continue
        subject = f"task:{definition.key}"
        if is_open(session, Happening.TASK_FAILING, subject):
            # It keeps failing until a run succeeds, however long ago its last run was.
            failing.add(subject)
            continue
        if (
            len(runs) < _FAILURES_IN_A_ROW or any(run.status != TaskStatus.FAILED for run in runs)
            or runs[0].finished_at is None or runs[0].finished_at < now - _LOOK_BACK
        ):
            continue
        failing.add(subject)
        open_state(
            session, Happening.TASK_FAILING, subject, title=f"{definition.title} keeps failing",
            body=(runs[0].last_error or "").strip()[:200], url="/tasks", now=now,
        )
    return resolve_others(session, Happening.TASK_FAILING, failing, now=now) + len(failing)


def disk_check(session: Session, disk) -> bool:
    """``disk`` is the download folder's ``disk_space()``. Almost full stays a problem until there is room again."""
    if disk is None:
        return False
    minimum = get_settings().health.min_free_disk_mb * 1024 * 1024
    if not disk_almost_full(disk):
        return resolve_state(session, Happening.DISK_ALMOST_FULL, "disk")
    open_state(
        session, Happening.DISK_ALMOST_FULL, "disk", title="The disk is almost full",
        body=(
            f"Only {disk.free_bytes / 1024 ** 3:.1f} GB is free in the download folder. "
            f"Downloads wait until {minimum / 1024 ** 3:.1f} GB is free again."
        ),
        url="/settings?tab=downloads",
    )
    return True


def read_only_check(session: Session, paths: list[str]) -> None:
    """``paths`` are the ``read_only_disks()``. Each stays a problem until VODLoft can save on that disk again."""
    sync_states(session, Happening.DISK_READ_ONLY, {
        f"disk:{path}"[:128]: Found(
            f"{path} is read-only",
            "VODLoft can't save downloads on this disk until it is mounted with write access.",
            "/local-media-profiles",
        )
        for path in paths
    })


def report_downloads_not_ours(session: Session, count: int, *, user: int) -> None:
    """``count`` downloads VODLoft wrote as another user could not be given to ``user``, who cannot change them
    either. It stays a problem until a later start finds none."""
    if not count:
        resolve_state(session, Happening.DOWNLOADS_NOT_OURS, "downloads")
        return
    files = "1 file" if count == 1 else f"{count} files"
    open_state(
        session, Happening.DOWNLOADS_NOT_OURS, "downloads", title=f"VODLoft can't change {files} it downloaded",
        body=(
            f"VODLoft downloaded them as another user, and the download folder does not let user {user}, which it runs "
            "as now, rename, rewrite or delete them. Set PUID and PGID to the user that owns them, or let that user "
            "write there. VODLoft checks again each time it starts."
        ),
        url="/settings?tab=downloads",
    )


def sources_with_problems() -> list[tuple[object, list | None]]:
    """Each Source with the problems it reports, or None when it could not be asked. Asking may go out to the
    Source."""
    found: list[tuple[object, list | None]] = []
    for source in all_sources():
        try:
            found.append((source, list(source.problems())))
        except Exception:
            logger.debug("Could not ask %s for its problems", source.name, exc_info=True)
            found.append((source, None))
    return found


def source_problems(session: Session, found: list[tuple[object, list | None]]) -> None:
    """A Source that needs you, such as a sign-in that expired or a site that wants cookies, until it no longer says so.

    ``found`` is what ``sources_with_problems()`` returned. What a Source that could not be asked said last time stays
    open, so a Source that does not answer once does not close its alert and open it again, telling you twice.
    """
    unasked = tuple(f"source:{source.id}:" for source, problems in found if problems is None)
    sync_states(session, Happening.SIGN_IN_NEEDED, {
        f"source:{source.id}:{problem.title}"[:128]: Found(
            f"{source.name}: {problem.title}", problem.detail, "/settings?tab=sources",
        )
        for source, problems in found for problem in problems or ()
    }, unknown=lambda subject_key: subject_key.startswith(unasked))


def _version_tuple(text: str) -> tuple[int, int, int] | None:
    found = _VERSION.search(text)
    return tuple(int(part) for part in found.groups()) if found else None  # type: ignore[return-value]


def latest_release() -> dict | None:
    """The newest VODLoft release on GitHub, or None when it could not be asked."""
    try:
        response = requests.get(_RELEASES_URL, timeout=10, headers={"Accept": "application/vnd.github+json"})
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        return None


def update_check(session: Session, release: dict | None) -> bool:
    """A newer VODLoft release, told once per version. ``release`` is what ``latest_release()`` returned."""
    try:
        current = _version_tuple(version("backend"))
    except PackageNotFoundError:
        return False
    if release is None:
        return False
    tag = str(release.get("tag_name") or "")
    latest = _version_tuple(tag)
    if current is None or latest is None or latest <= current or _already(session, Happening.UPDATE_AVAILABLE, tag):
        return False
    emit(
        session, Happening.UPDATE_AVAILABLE, title=f"VODLoft {'.'.join(map(str, latest))} is out",
        body=str(release.get("name") or tag), url=str(release.get("html_url") or "") or None, data={"marker": tag},
    )
    return True


def run_checks(*, now: datetime | None = None, include_sources: bool = False, include_slow: bool = False) -> None:
    """Every check; asking the Sources for their problems and the slow ones, which ask outside services, only when
    asked.

    What a check asks outside VODLoft, it asks before its transaction starts.
    """
    now = now or datetime.now(timezone.utc)
    for home_check in attention_checks.CHECKS:
        try:
            write_when_changed(lambda session: home_check(session, now))
        except Exception:
            logger.exception("A Needs attention check failed")
    asks = [(sources_with_problems, source_problems)] if include_sources or include_slow else []
    if include_slow:
        asks += [
            (lambda: now, failing_tasks), (disk_space, disk_check), (read_only_disks, read_only_check), (latest_release, update_check),
            (lambda: now, remind_open_states),
        ]
    for ask, check in asks:
        try:
            facts = ask()
            write_when_changed(lambda session: check(session, facts))
        except Exception:
            logger.exception("A notification check failed")
