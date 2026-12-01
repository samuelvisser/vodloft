from __future__ import annotations

from dataclasses import dataclass

from backend.utils.helpers import name_in_text
from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.api.models.local_media_profile_move import (
    LocalMediaProfileMoveAPIRequest,
    LocalMediaProfileMovePreviewAPIRead,
)
from backend.db.models import CollectionLocalMediaProfile
from backend.services.change_preview import ChangePreview, Effects, MovedFile, RenamedFiles, check_unchanged
from backend.services.download_relocation import move_room_problem
from backend.services.profile_moves import CollectionMove, ProfileMoveError, plan_profile_move
from task_manager.scheduler.operation_factory import create_operation
from task_manager.scheduler.operations import queue_operation_target_dispatch

from backend.operations.local_media_profiles import LocalMediaProfileMoveEpisodesOperation


def _collection_profile(s: Session, slug: str) -> CollectionLocalMediaProfile:
    profile = s.query(CollectionLocalMediaProfile).filter_by(slug=slug).one_or_none()
    if profile is None:
        raise HTTPException(status_code=404, detail="Collection Local Media Profile not found")
    return profile


def _no_room(plans) -> str | None:
    """Whether the files that move fit on the disks they go to; ``plans`` are the ``CollectionMove``s that move."""
    return move_room_problem(
        (item.source, item.destination)
        for plan in plans for item in plan.episodes if item.outcome.moves and item.destination is not None
    )


@dataclass(frozen=True, kw_only=True)
class ProfileMovePreview(ChangePreview):
    """What moving a profile's episodes to another profile does: its effects are the files that get another path, by
    collection; ``collections`` says what happens to each episode."""

    target: CollectionLocalMediaProfile
    collections: list[CollectionMove]


def _move_preview(s: Session, source_slug: str, target_slug: str) -> ProfileMovePreview:
    source = _collection_profile(s, source_slug)
    target = _collection_profile(s, target_slug)
    try:
        plans = plan_profile_move(s, source, target)
    except ProfileMoveError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    renamed = []
    for plan in plans:
        files = [
            MovedFile(item.download.media.title, str(item.source), str(item.destination) if item.destination else None)
            for item in plan.episodes if item.outcome.moves
        ]
        if files:
            renamed.append(RenamedFiles(plan.collection.title, len(files), files))
    return ProfileMovePreview(
        target=target, collections=plans, effects=Effects(renamed=renamed), no_room=_no_room(plans),
    )


def get_move_preview(s: Session, source_slug: str, target_slug: str) -> LocalMediaProfileMovePreviewAPIRead:
    return LocalMediaProfileMovePreviewAPIRead.model_validate(_move_preview(s, source_slug, target_slug))


def check_move(s: Session, source_slug: str, request: LocalMediaProfileMoveAPIRequest) -> None:
    """Refuse the move when it would now do something else than the preview the user agreed to showed. Reading
    only."""
    check_unchanged(request.fingerprint, _move_preview(s, source_slug, request.target_slug))


def request_move(s: Session, source_slug: str, request: LocalMediaProfileMoveAPIRequest) -> dict[str, bool | int | str]:
    source = _collection_profile(s, source_slug)
    target = _collection_profile(s, request.target_slug)
    chosen = {collection.collection_id: collection.move_download_profile for collection in request.collections}
    try:
        plans = {plan.collection.id: plan for plan in plan_profile_move(s, source, target, collection_ids=chosen)}
    except ProfileMoveError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    collections: list[tuple[int, bool, list[int]]] = []
    episodes = paused = 0
    for collection_id, move_download_profile in chosen.items():
        plan = plans.get(collection_id)
        if plan is None:
            raise HTTPException(status_code=422, detail=f"{source.name} has no episodes of Collection {collection_id} to move")
        if not plan.in_scope:
            raise HTTPException(status_code=422, detail=f"{target.name} is not offered for {name_in_text(plan.collection.title)}")
        if plan.blocked:
            raise HTTPException(
                status_code=422,
                detail=f"Several episodes of {name_in_text(plan.collection.title)} would get the same path in {target.name}",
            )
        moving = sum(item.outcome.moves for item in plan.episodes)
        if not moving:
            continue
        # Keep both sides' Download Profiles from downloading this Collection while its files move.
        held = []
        for profile in (*plan.source_download_profiles, *plan.target_download_profiles):
            if profile.enable_profile:
                profile.enable_profile = False
                held.append(profile.id)
        paused += len(held)
        episodes += moving
        collections.append((collection_id, move_download_profile and plan.can_move_download_profile, held))

    if not collections:
        raise HTTPException(status_code=422, detail="None of the chosen episodes can be moved")
    if (problem := _no_room(plans[collection_id] for collection_id, _, _ in collections)) is not None:
        raise HTTPException(status_code=422, detail=problem)

    operation = create_operation(
        s,
        LocalMediaProfileMoveEpisodesOperation(
            source, target=target, collections=collections, episodes_requested=episodes,
        ),
    )
    for collection_id, _, _ in collections:
        queue_operation_target_dispatch(s, operation.id, f"collection:{collection_id}")
    s.flush()
    return {
        "queued": True,
        "operation_id": operation.id,
        "episodes_queued": episodes,
        "collections_queued": len(collections),
        "download_profiles_paused": paused,
    }
