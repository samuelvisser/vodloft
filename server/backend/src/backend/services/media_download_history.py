from __future__ import annotations

from datetime import datetime, timedelta, timezone
from collections.abc import Iterable
from typing import Any, Mapping

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db.models.media_download import MediaDownloadBase, MediaDownloadHistory
from backend.types.media_download_history_types import MediaDownloadHistoryAction


# How long a download that keeps failing waits before a Download Profile tries it again by itself, by the attempts that
# failed since it last worked or the user asked to try it again: from 3 an hour, from 6 six hours, from 9 a day. With
# the default of three attempts per try, that is an hour after the first failed try, six after the second, then daily,
# until it has failed for a week (_GIVE_UP_AFTER).
_RETRY_WAITS = ((6, timedelta(hours=1)), (9, timedelta(hours=6)))
_LONGEST_RETRY_WAIT = timedelta(days=1)
# A download that failed every time for this long is no longer tried by itself.
_GIVE_UP_AFTER = timedelta(days=7)
_FRESH_START = (
    MediaDownloadHistoryAction.CREATED.value,
    MediaDownloadHistoryAction.COMPLETED.value,
    MediaDownloadHistoryAction.RETRY_REQUESTED.value,
    MediaDownloadHistoryAction.ACCESS_CHECK_REQUESTED.value,
)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _failures(session: Session, media_download_id: int) -> tuple[int, datetime | None, datetime | None]:
    """How many attempts failed since the download last worked or the user asked for it again, the first and the last."""
    since = session.scalar(
        select(func.max(MediaDownloadHistory.occurred_at)).where(
            MediaDownloadHistory.media_download_id == media_download_id,
            MediaDownloadHistory.action.in_(_FRESH_START),
        )
    )
    failed = select(
        func.count(), func.min(MediaDownloadHistory.occurred_at), func.max(MediaDownloadHistory.occurred_at),
    ).where(
        MediaDownloadHistory.media_download_id == media_download_id,
        MediaDownloadHistory.action == MediaDownloadHistoryAction.FAILED.value,
    )
    if since is not None:
        failed = failed.where(MediaDownloadHistory.occurred_at > since)
    count, first, last = session.execute(failed).one()
    return count, first and _aware(first), last and _aware(last)


def gives_up_retrying(session: Session, media_download_id: int, *, now: datetime | None = None) -> bool:
    """Whether a download has failed every time for a week, so Download Profiles stop trying it by themselves."""
    count, first, _last = _failures(session, media_download_id)
    return count >= 3 and first is not None and first + _GIVE_UP_AFTER <= (now or datetime.now(timezone.utc))


def automatic_retry_at(session: Session, media_download_id: int, *, now: datetime | None = None) -> datetime | None:
    """When a Download Profile may try a download that keeps failing again by itself, or None when it may now. So a
    video that fails every time, such as one blocked in the user's country, is not asked for dozens of times a day.
    Retry and the other ways the user asks for it again do not wait."""
    count, _first, last = _failures(session, media_download_id)
    if count < 3 or last is None:
        return None
    wait = next((wait for below, wait in _RETRY_WAITS if count < below), _LONGEST_RETRY_WAIT)
    retry_at = last + wait
    return retry_at if retry_at > (now or datetime.now(timezone.utc)) else None


def record_media_download_history(
    session: Session,
    media_download_id: int,
    action: MediaDownloadHistoryAction | str,
    *,
    metadata: Mapping[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> MediaDownloadHistory:
    """Append one durable history event inside the caller's transaction."""
    action_value = action.value if isinstance(action, MediaDownloadHistoryAction) else str(action)
    entry = MediaDownloadHistory(
        media_download_id=media_download_id,
        action=action_value,
        event_metadata=dict(metadata or {}),
        occurred_at=occurred_at or datetime.now(timezone.utc),
    )
    session.add(entry)
    return entry


def record_media_download_history_if_exists(
    session: Session,
    media_download_id: int,
    action: MediaDownloadHistoryAction | str,
    *,
    metadata: Mapping[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> MediaDownloadHistory | None:
    """Append a history event only while the owning MediaDownload still exists."""
    existing_id = session.scalar(
        select(MediaDownloadBase.id).where(MediaDownloadBase.id == media_download_id)
    )
    if existing_id is None:
        return None
    return record_media_download_history(
        session,
        media_download_id,
        action,
        metadata=metadata,
        occurred_at=occurred_at,
    )


def _history_operation_ids(metadata: Mapping[str, Any] | None) -> set[str]:
    values = metadata or {}
    operation_ids: set[str] = set()
    operation_id = values.get("operation_id")
    if isinstance(operation_id, str) and operation_id:
        operation_ids.add(operation_id)
    multiple = values.get("operation_ids")
    if isinstance(multiple, (list, tuple, set)):
        operation_ids.update(
            str(value) for value in multiple
            if isinstance(value, str) and value
        )
    return operation_ids


def _history_task_run_id(metadata: Mapping[str, Any] | None) -> int | None:
    value = (metadata or {}).get("task_run_id")
    return value if isinstance(value, int) else None


def record_media_download_operation_history_once(
    session: Session,
    media_download_id: int,
    action: MediaDownloadHistoryAction | str,
    *,
    operation_ids: Iterable[str],
    metadata: Mapping[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> MediaDownloadHistory | None:
    """Record one operation-correlated action, suppressing concurrent duplicates."""
    if session.scalar(
        select(MediaDownloadBase.id).where(MediaDownloadBase.id == media_download_id)
    ) is None:
        return None

    correlated_ids = {
        str(operation_id) for operation_id in operation_ids if operation_id
    }
    action_value = action.value if isinstance(action, MediaDownloadHistoryAction) else str(action)
    task_run_id = _history_task_run_id(metadata)
    if task_run_id is not None:
        existing = session.scalar(
            select(MediaDownloadHistory)
            .where(
                MediaDownloadHistory.media_download_id == media_download_id,
                MediaDownloadHistory.action == action_value,
                MediaDownloadHistory.event_metadata["task_run_id"].as_integer() == task_run_id,
            )
            .order_by(MediaDownloadHistory.id.desc())
            .limit(1)
        )
        if existing is not None:
            return existing

    merged_metadata = dict(metadata or {})
    if correlated_ids and not _history_operation_ids(merged_metadata):
        if len(correlated_ids) == 1:
            merged_metadata["operation_id"] = next(iter(correlated_ids))
        else:
            merged_metadata["operation_ids"] = sorted(correlated_ids)

    return record_media_download_history(
        session,
        media_download_id,
        action_value,
        metadata=merged_metadata,
        occurred_at=occurred_at,
    )


def download_attempt_metadata(
    *,
    started_at: datetime,
    finished_at: datetime,
    is_redownload: bool,
    error: BaseException | str | None = None,
    **values: Any,
) -> dict[str, Any]:
    """Build JSON-safe metadata shared by terminal download history events."""
    duration_ms = max(0, int((finished_at - started_at).total_seconds() * 1000))
    metadata: dict[str, Any] = {
        "duration_ms": duration_ms,
        "is_redownload": bool(is_redownload),
    }

    if error is not None:
        metadata["error"] = str(error)
        if isinstance(error, BaseException):
            metadata["error_type"] = type(error).__name__

    for key, value in values.items():
        if value is not None:
            metadata[key] = value
    return metadata
