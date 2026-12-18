from __future__ import annotations

import logging
from dataclasses import dataclass

from backend.db.core import get_session
from backend.services.download_chapters import plan_chapter_writes, record_download_chapters, write_download_chapters
from task_manager.scheduler.results import TaskResult
from task_manager.tasks.media_download_operations import media_downloads_with_an_operation

logger = logging.getLogger(__name__)


@dataclass
class ChapterCounts:
    written: int = 0
    failed: int = 0

    def summary(self) -> str:
        if not self.written and not self.failed:
            return "No file needed new chapters"
        summary = f"Wrote new chapters into {self.written} file(s)"
        if self.failed:
            summary += f"; {self.failed} file(s) failed"
        return summary


def run_write_download_chapters() -> TaskResult:
    """Plan from a read, then write each file's new chapters outside any transaction and record what it has now.
    A download an operation is working on is left for the next run, which its video's next refresh starts."""
    session = get_session()
    try:
        writes = plan_chapter_writes(session, busy=media_downloads_with_an_operation(session))
    finally:
        session.rollback()
        session.close()
    counts = ChapterCounts()
    for write in writes:
        try:
            write_download_chapters(write)
            recorded = record_download_chapters(write)
        except Exception:
            # One file that cannot be written leaves the others to go on; it keeps its old chapters.
            logger.warning("Could not write new chapters into %s", write.media_path, exc_info=True)
            counts.failed += 1
            continue
        counts.written += recorded and write.chapters is not None
    return TaskResult(summary=counts.summary(), data={"written": counts.written, "failed": counts.failed})
