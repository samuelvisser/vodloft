"""Bulk edit in the Library: deleting many videos at once."""
from __future__ import annotations

from sqlalchemy.orm import Session

from backend.api.models.profile_bulk import BulkResultRead, BulkSelectionIn
from backend.db.models import Video

from .service import delete_video


def delete_videos(s: Session, body: BulkSelectionIn) -> BulkResultRead:
    ids = [video_id for (video_id,) in s.query(Video.id).filter(Video.id.in_(body.ids)).all()]
    for video_id in ids:
        delete_video(s, video_id)
    return BulkResultRead(done=len(ids), skipped=[])
