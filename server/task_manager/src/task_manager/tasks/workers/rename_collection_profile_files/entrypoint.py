from __future__ import annotations

from dataclasses import replace

from backend.db.core import run_write_transaction
from backend.services.collection_assets import request_collection_asset_reconciliation
from task_manager.tasks.helpers.custom_index_readiness import (
    custom_index_pair_lock, pair_is_ready, request_missing_index_repair,
    wait_for_custom_index_pair,
)
from backend.services.download_ownership import refused_files
from backend.utils.custom_index import CustomIndexNotReadyError
from task_manager.scheduler.registry import task
from task_manager.scheduler.results import TaskResult

from task_manager.tasks.helpers.metadata_files import run_rewrite_collection_profile_metadata

from .service import run_rename_collection_profile_files


@task(
    key="rename_collection_profile_files",
    title="Rename collection files",
    description="Plan and safely rename one collection's files for one Local Media Profile.",
    allowed_resource_types=("collection",),
    default_max_retries=2,
    tracks_progress=True,
)
async def rename_collection_profile_files(
    *,
    resource_id: int | None = None,
    progress=None,
    local_media_profile_id: int | None = None,
    episode_ids: list[int] | None = None,
    expected_sources: dict[str, str] | None = None,
    season_folders: bool = True,
    rewrite_metadata: bool = False,
) -> TaskResult:
    if resource_id is None or local_media_profile_id is None:
        raise ValueError("Batch File Rename requires a Collection and Local Media Profile")
    try:
        while True:
            await wait_for_custom_index_pair(resource_id, local_media_profile_id)
            async with custom_index_pair_lock(resource_id, local_media_profile_id):
                if not pair_is_ready(resource_id, local_media_profile_id):
                    continue
                result = run_rename_collection_profile_files(
                    collection_id=resource_id,
                    local_media_profile_id=local_media_profile_id,
                    episode_ids=episode_ids,
                    expected_sources=expected_sources,
                    season_folders=season_folders,
                    progress=progress,
                )
                if rewrite_metadata:
                    # Files that were downloaded under an episode's old place also have its old metadata.
                    rewritten = run_rewrite_collection_profile_metadata(
                        collection_id=resource_id, local_media_profile_id=local_media_profile_id, episode_ids=episode_ids,
                    )
                    if refused := rewritten.data["files_refused"]:
                        imported = rewritten.data["files_refused_adopted"]
                        result = replace(
                            result, summary=f"{result.summary}. {refused_files('update', refused, imported)}",
                            data={**result.data, "files_refused": refused, "files_refused_adopted": imported},
                            outcome="partial",
                        )
                run_write_transaction(lambda session: request_collection_asset_reconciliation(session, resource_id))
                return result
    except CustomIndexNotReadyError as exc:
        request_missing_index_repair(exc)
        raise
