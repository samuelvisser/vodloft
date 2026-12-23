from __future__ import annotations

from sqlalchemy.orm import Session

from backend.db.models.media_download import EpisodeMediaDownload
from task_manager.tasks.media_download_operations import (
    cancel_media_download_operation,
    get_active_media_download_operation,
)


def cancel_active_download_attempts(
        s: Session,
        downloads: list[EpisodeMediaDownload] | tuple[EpisodeMediaDownload, ...],
        *,
        reason: str,
        source: str | None = None,
) -> None:
    """Cancel matching active media.download operations before destructive artifact changes."""
    operation_ids = {
        active.id
        for download in downloads
        for active in (get_active_media_download_operation(s, download.id),)
        if active is not None and (source is None or active.source == source)
    }

    # cancel_operation owns its own short transaction. Drop this session's read
    # transaction first so SQLite never has to upgrade an old snapshot afterwards.
    s.rollback()
    for operation_id in operation_ids:
        try:
            cancel_media_download_operation(operation_id, reason=reason, acknowledge=True)
        except ValueError:
            pass
    s.expire_all()
