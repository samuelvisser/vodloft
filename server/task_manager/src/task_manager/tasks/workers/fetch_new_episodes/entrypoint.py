from __future__ import annotations

from typing import Optional

from config import get_settings
from config.settings.cron_validation import MIN_WORKER_CRON_INTERVAL_MS
from controller.db_utils import db_session
from task_manager.scheduler.registry import task, on_cron, on_event
from task_manager.scheduler.results import TaskResult
from .service import run_fetch_new_episodes


@on_event(
    event_name="app.startup",
    resource_type="collection",
)
@on_event(
    event_name="collection.added",
    resource_type="collection",
)
@on_cron(
    cron=get_settings().new_episode_schedule.find_episodes_cron,
    enabled=get_settings().new_episode_schedule.find_episodes_cron_enabled,
    minimum_interval_ms=MIN_WORKER_CRON_INTERVAL_MS,
    resource_type="collection",
    resource_id=None,
    coalesce=True,
)
@task(
    key="fetch_new_episodes",
    title="Find new episodes in all collections",
    description="Finds new episodes in all collections. Collections with quick checks, such as YouTube channels, get a full re-scan once a day instead.",
    allowed_resource_types=("collection",),
    default_max_retries=5,
    tracks_progress=False,
    # Listing a whole channel waits on its Site one lookup at a time, which YouTube can slow down for long.
    stall_patience=3,
    findings=("episodes_found",),
)
async def fetch_new_episodes(
    *,
    resource_id: Optional[int] = None,
    slug: Optional[str] = None,
    dry_run: bool = False,
    initial_index: bool = False,
    by_user: bool = False,
    progress=None,
) -> TaskResult:
    """Delegate episode discovery to the worker service."""
    with db_session() as s:
        result = await run_fetch_new_episodes(
            s,
            collection_id=resource_id,
            collection_slug=slug,
            dry_run=dry_run,
            initial_index=initial_index,
            by_user=by_user,
            # Collections with quick checks get their full re-scan once a day instead.
            quick_checked=False,
            progress=progress,
        )

    return TaskResult(
        summary=result.summary(),
        data=result.as_data(),
    )
