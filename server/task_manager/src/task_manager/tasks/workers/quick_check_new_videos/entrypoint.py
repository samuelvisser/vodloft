from __future__ import annotations

from config import get_settings
from controller.db_utils import db_session
from task_manager.scheduler.registry import on_cron, on_event, task
from task_manager.scheduler.results import TaskResult
from ..fetch_new_episodes.quick_check import run_quick_check
from ..fetch_new_episodes.refresh import run_catalogue_refresh
from ..fetch_new_episodes.service import run_fetch_new_episodes


@on_event(
    event_name="app.startup",
    resource_type="system",
)
@on_cron(
    # Wakes up often; the Source decides how often each collection is actually checked.
    cron=get_settings().new_episode_schedule.quick_check_cron,
    enabled=get_settings().new_episode_schedule.quick_check_cron_enabled,
    resource_type="system",
    resource_id=0,
    coalesce=True,
)
@task(
    key="quick_check_new_videos",
    title="Quick check for new videos",
    description=(
        "Checks YouTube channels and other collections with quick checks for new videos, as often as the "
        "YouTube API quota allows, and adds only what is new."
    ),
    allowed_resource_types=("system",),
    default_max_retries=0,
    tracks_progress=False,
    # Listing a whole channel waits on its Site one lookup at a time, which YouTube can slow down for long.
    stall_patience=3,
    findings=("found", "failed"),
)
async def quick_check_new_videos(*, resource_id: int | None = None, progress=None) -> TaskResult:
    with db_session() as s:
        result = run_quick_check(s, progress=progress)
    return TaskResult(
        summary=result.summary(),
        data={
            "checked": result.checked,
            "found": result.found,
            "failed": list(result.failed),
            # Each collection this check looked at, so its Sync log can list the check.
            "collections": [collection.as_dict() for collection in result.collections],
        },
    )


@on_cron(
    cron=get_settings().new_episode_schedule.full_rescan_cron,
    enabled=get_settings().new_episode_schedule.full_rescan_cron_enabled,
    resource_type="collection",
    resource_id=None,
    coalesce=True,
)
@task(
    key="rescan_quick_checked_collections",
    title="Re-scan collections with quick checks",
    description=(
        "Lists YouTube channels and other collections with quick checks in full, to catch anything a quick check "
        "missed, and refreshes their episodes' titles and thumbnails and which ones the Source no longer has."
    ),
    allowed_resource_types=("collection",),
    default_max_retries=3,
    tracks_progress=False,
    # Listing a whole channel waits on its Site one lookup at a time, which YouTube can slow down for long.
    stall_patience=3,
    findings=("episodes_found", "refresh.updated", "refresh.removed", "refresh.returned", "refresh.failed"),
)
async def rescan_quick_checked_collections(*, resource_id: int | None = None, by_user: bool = False, progress=None) -> TaskResult:
    with db_session() as s:
        result = await run_fetch_new_episodes(
            s, collection_id=resource_id, quick_checked=True, by_user=by_user, progress=progress,
        )
        refreshed = run_catalogue_refresh(s, collection_id=resource_id)
    return TaskResult(
        summary=f"{result.summary()}. {refreshed.summary()}",
        data={**result.as_data(), "refresh": refreshed.as_data()},
    )
