"""Writing what VODLoft knows now into files that are already downloaded, by a plan of
``backend.services.metadata_rewrite``, for every task that brings files up to date."""
from __future__ import annotations

import logging
from collections.abc import Sequence

from backend.db.core import get_session
from backend.services.download_options import changes_downloaded_files
from backend.services.download_ownership import refused_change
from backend.services.metadata_rewrite import (
    MetadataRewriteCounts, MetadataRewritePlan, plan_media_files, plan_metadata_rewrites, record_metadata_rewrite,
    rewrite_metadata,
)
from task_manager.scheduler.results import TaskResult
from task_manager.tasks.helpers.progress import update_progress
from task_manager.tasks.media_download_operations import media_downloads_with_an_operation

logger = logging.getLogger(__name__)


def write_planned_files(plan: MetadataRewritePlan, *, progress=None) -> MetadataRewriteCounts:
    """Write each file of the plan outside any transaction and record what it holds now. One file that cannot be
    written leaves the others to go on; it keeps what it had, and the download what it knew of it."""
    rewrites = plan.rewrites
    if not changes_downloaded_files():
        # VODLoft leaves downloaded files as they are. They keep what they were written with, so the files are
        # written once VODLoft may change them again.
        return MetadataRewriteCounts(
            files_considered=len(rewrites) + plan.unchanged, files_skipped=plan.untaggable,
            files_unchanged=plan.unchanged, files_left=len(rewrites),
            # Not written, so they stay marked as outdated.
            failed_downloads=[rewrite.download_id for rewrite in rewrites],
        )
    counts = MetadataRewriteCounts(
        files_considered=len(rewrites) + plan.unchanged, files_skipped=plan.untaggable, files_unchanged=plan.unchanged,
    )
    for done, rewrite in enumerate(rewrites):
        update_progress(
            progress, round(100 * done / len(rewrites)), f"Updating {rewrite.media_path.name}",
            done=done, total=len(rewrites),
        )
        try:
            written = rewrite_metadata(rewrite)
            # Stored only now that everything is written: a file whose update stopped halfway keeps what VODLoft knew
            # of it, and is written again.
            recorded = record_metadata_rewrite(rewrite, written)
        except Exception as exc:
            refusal = refused_change({rewrite.download_id: rewrite.paths}, exc, action="update")
            if refusal is not None:
                counts.refuse(refusal)
            else:
                counts.files_failed += 1
            logger.warning("Could not update the metadata of %s", rewrite.media_path, exc_info=True)
            counts.failed_downloads.append(rewrite.download_id)
            continue
        if recorded:
            counts.add(written)
    return counts


def run_rewrite_collection_profile_metadata(
    *, collection_id: int, local_media_profile_id: int, episode_ids: list[int] | None = None, progress=None,
) -> TaskResult:
    """Bring a collection's files of one Local Media Profile up to date, or only the files of ``episode_ids``, as a
    change of its episode identification or its file names asks. Files that are already right are left as they are. Partly done when VODLoft may not change some."""
    update_progress(progress, 0, "Looking for files to rewrite")
    session = get_session()
    try:
        plan = plan_metadata_rewrites(
            session, collection_id=collection_id, local_media_profile_id=local_media_profile_id,
            episode_ids=episode_ids,
        )
    finally:
        session.rollback()
        session.close()
    counts = write_planned_files(plan, progress=progress)
    summary = counts.summary()
    update_progress(progress, 100, summary, done=len(plan.rewrites), total=len(plan.rewrites))
    return TaskResult(summary=summary, data=counts.as_data(), outcome="partial" if counts.refusal else "succeeded")


def write_media_files(media_item_ids: Sequence[int], *, local_media_profile_id: int | None) -> MetadataRewriteCounts:
    """Bring the downloaded files of these media items up to date, of every Local Media Profile or only of one, as
    Refresh info asks when it writes new metadata into files."""
    session = get_session()
    try:
        plan = plan_media_files(
            session, media_item_ids, local_media_profile_id=local_media_profile_id,
            # A file being downloaded again gets what VODLoft knows from its new download.
            busy=media_downloads_with_an_operation(session),
        )
    finally:
        session.rollback()
        session.close()
    return write_planned_files(plan)
