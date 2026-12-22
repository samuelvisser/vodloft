from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import CustomIndexState, Episode, Collection, CollectionLocalMediaProfile
from backend.db.core import run_write_transaction
from backend.db.models.media_download import EpisodeMediaDownload
from backend.services.custom_indexes import (
    CustomIndexReconciliationResult, apply_custom_index_plan, plan_custom_index_reconciliation,
    profile_collection_scope_filter, reconcile_collection_profile_custom_indexes,
)
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from task_manager.scheduler.operations import (
    OperationTargetSpec, create_operation, queue_operation_target_dispatch,
)
from task_manager.scheduler.results import TaskResult
from task_manager.scheduler.types import OperationSource
from task_manager.tasks.helpers.progress import update_progress
from task_manager.tasks.helpers.custom_index_readiness import custom_index_pair_lock


def _queue_targeted_rename(
    session: Session, *, collection_id: int, local_media_profile_id: int,
    episode_ids: tuple[int, ...],
    expected_sources: tuple[tuple[int, str], ...],
) -> None:
    if not episode_ids:
        return
    target = OperationTargetSpec(
        task_key="rename_collection_profile_files", resource_type="collection",
        resource_id=collection_id,
        task_kwargs={
            "local_media_profile_id": local_media_profile_id,
            "episode_ids": list(episode_ids),
            "expected_sources": {str(id_): path for id_, path in expected_sources},
        },
        slot_key=f"collection:{collection_id}:profile:{local_media_profile_id}",
    )
    operation = create_operation(
        session, kind="local_media_profile.rename_files",
        source=OperationSource.SYSTEM.value,
        resource_type="local_media_profile", resource_id=local_media_profile_id,
        title="Update synchronized file names after indexing",
        targets=[target],
    )
    queue_operation_target_dispatch(session, operation.id, target.resolved_slot_key())


def _queue_profile_rename(session: Session, profile: CollectionLocalMediaProfile) -> bool:
    collection_ids = tuple(session.scalars(
        select(Collection.id)
        .join(Episode, Episode.collection_id == Collection.id)
        .join(EpisodeMediaDownload, EpisodeMediaDownload.media_item_id == Episode.id)
        .where(
            EpisodeMediaDownload.local_media_profile_id == profile.id,
            EpisodeMediaDownload.artifact_status.in_((
                MediaDownloadArtifactStatus.AVAILABLE.value,
                MediaDownloadArtifactStatus.CORRUPTED.value,
            )),
            profile_collection_scope_filter(profile),
        )
        .distinct()
        .order_by(Collection.id)
    ))
    if not collection_ids:
        return False
    targets = [
        OperationTargetSpec(
            task_key="rename_collection_profile_files", resource_type="collection",
            resource_id=collection_id, task_kwargs={"local_media_profile_id": profile.id},
            slot_key=f"collection:{collection_id}",
        ) for collection_id in collection_ids
    ]
    operation = create_operation(
        session, kind="local_media_profile.rename_files",
        source=OperationSource.SYSTEM.value,
        resource_type="local_media_profile", resource_id=profile.id,
        title=profile.name, targets=targets,
    )
    for target in targets:
        queue_operation_target_dispatch(session, operation.id, target.resolved_slot_key())
    return True


_PLAN_ATTEMPTS = 3


def _reconcile(
    session: Session, *, collection_id: int, local_media_profile_id: int, auto_rename: bool,
    then: Callable[[Session, CustomIndexReconciliationResult], None] | None = None,
) -> CustomIndexReconciliationResult:
    """Work the numbers out on the read session, then store them in a short write transaction.

    Whatever changes a collection's episodes or a profile asks for a new generation, which supersedes a plan made
    before it; the numbers are then worked out again. Should they keep changing, the last try works them out inside
    the write transaction, where nothing can supersede them.
    """
    def store(work: Callable[[Session], CustomIndexReconciliationResult]) -> CustomIndexReconciliationResult:
        def transaction(w: Session) -> CustomIndexReconciliationResult:
            result = work(w)
            if then is not None and not result.superseded:
                then(w, result)
            return result
        return run_write_transaction(transaction)

    for _ in range(_PLAN_ATTEMPTS):
        try:
            plan = plan_custom_index_reconciliation(
                session, collection_id=collection_id, local_media_profile_id=local_media_profile_id,
                auto_rename=auto_rename,
            )
        finally:
            session.rollback()
        if plan is None:
            return CustomIndexReconciliationResult(collection_id, local_media_profile_id, 0, 0, ())
        result = store(lambda w: apply_custom_index_plan(w, plan))
        if not result.superseded:
            return result
    return store(lambda w: reconcile_collection_profile_custom_indexes(
        w, collection_id=collection_id, local_media_profile_id=local_media_profile_id, auto_rename=auto_rename,
    ))


def run_manage_custom_indexes(
    session: Session, *, collection_id: int, local_media_profile_id: int, progress=None,
) -> TaskResult:
    update_progress(progress, None, "Calculating Episode index ranks")
    session.rollback()

    def queue_rename(w: Session, result: CustomIndexReconciliationResult) -> None:
        _queue_targeted_rename(
            w, collection_id=collection_id, local_media_profile_id=local_media_profile_id,
            episode_ids=result.synced_episode_ids,
            expected_sources=result.synced_source_paths,
        )

    result = _reconcile(
        session, collection_id=collection_id, local_media_profile_id=local_media_profile_id,
        auto_rename=True, then=queue_rename,
    )
    update_progress(progress, 100, "Episode index ranks reconciled")
    return TaskResult(
        summary="Custom indexes reconciled",
        data={
            "episodes_considered": result.episodes_considered,
            "assignments_changed": result.assignments_changed,
            "files_to_rename": len(result.synced_episode_ids),
        },
    )


async def run_manage_profile_custom_indexes(
    session: Session, *, local_media_profile_id: int, rename_after: bool,
    progress=None,
) -> TaskResult:
    states = list(session.scalars(select(CustomIndexState).where(
        CustomIndexState.local_media_profile_id == local_media_profile_id,
    ).order_by(CustomIndexState.collection_id)))
    collection_ids = [state.collection_id for state in states]
    session.rollback()
    changed = 0
    for index, collection_id in enumerate(collection_ids, start=1):
        async with custom_index_pair_lock(collection_id, local_media_profile_id):
            result = _reconcile(
                session, collection_id=collection_id, local_media_profile_id=local_media_profile_id,
                auto_rename=False,
            )
        changed += result.assignments_changed
        update_progress(progress, round(index / max(len(states), 1) * 100), f"Indexed {index}/{len(states)} collections")

    def queue_rename(w: Session) -> bool:
        profile = w.get(CollectionLocalMediaProfile, local_media_profile_id)
        return profile is not None and _queue_profile_rename(w, profile)

    rename_queued = rename_after and run_write_transaction(queue_rename)
    update_progress(progress, 100, "Custom index maintenance complete")
    return TaskResult(
        summary="Custom index maintenance complete",
        data={"collections_considered": len(states), "assignments_changed": changed,
              "rename_queued": int(rename_queued)},
    )
