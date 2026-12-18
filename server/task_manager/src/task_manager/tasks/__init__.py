from __future__ import annotations

from importlib import import_module
from typing import Any


# Importing a helper beneath task_manager.tasks must not initialize every worker.
# Backend API services use task helpers during router construction, while some
# workers legitimately import backend services. Eager worker registration here
# therefore creates circular imports purely from package initialization order.
_WORKER_EXPORTS = {
    "background_migration_runner": ".workers.background_migration_runner",
    "debug_ep_details": ".workers.debug_ep_details",
    "download_episode": ".workers.download_episode",
    "download_movie": ".workers.download_movie",
    "refresh_movie_extras": ".workers.refresh_movie_extras",
    "download_profile_worker": ".workers.download_profile_worker",
    "finalize_countdown_downloads": ".workers.finalize_countdown_downloads",
    "reconcile_collection_assets": ".workers.reconcile_collection_assets",
    "check_pending_episodes": ".workers.monitor_pending_episode",
    "refresh_episode_metadata": ".workers.refresh_metadata",
    "refresh_metadata": ".workers.refresh_metadata",
    "rename_file_worker": ".workers.rename_file_worker",
    "rename_collection_profile_files": ".workers.rename_collection_profile_files",
    "rewrite_collection_profile_metadata": ".workers.rewrite_collection_profile_metadata",
    "change_collection_identification": ".workers.change_collection_identification",
    "rename_movie_profile_files": ".workers.rename_movie_profile_files",
    "move_collection_profile_episodes": ".workers.move_collection_profile_episodes",
    "delete_collection_downloads_worker": ".workers.delete_collection_downloads_worker",
    "remove_left_episodes": ".workers.remove_left_episodes",
    "media_download_bulk_action_worker": ".workers.media_download_bulk_action_worker",
    "media_download_attach_retries": ".workers.media_download_attach_retries",
    "fetch_new_episodes": ".workers.fetch_new_episodes",
    "scan_existing_files": ".workers.scan_existing_files",
    "import_run": ".workers.import_run",
    "import_adopt_files": ".workers.import_run",
    "manage_custom_indexes": ".workers.manage_custom_indexes",
    "file_watcher": ".workers.file_watcher",
    "trigger_task_worker": ".workers.trigger_task_worker",
    "update_source_programs": ".workers.update_source_programs",
    "quick_check_new_videos": ".workers.quick_check_new_videos",
    "quick_download": ".workers.quick_download",
    "upgrade_check": ".workers.upgrade_check",
    "write_download_chapters": ".workers.write_download_chapters",
    "check_locked_media": ".workers.check_locked_media",
    "check_collection_health": ".workers.check_collection_health",
    "rescan_quick_checked_collections": ".workers.quick_check_new_videos",
}


def _load_worker(name: str) -> Any:
    module_name = _WORKER_EXPORTS[name]
    worker = getattr(import_module(module_name, __name__), name)
    globals()[name] = worker
    return worker


def load_all_tasks() -> None:
    """Import every worker so its decorators populate the task registry.

    Registration is intentionally explicit. Importing a task helper can load the
    helper (and, for a worker subpackage, that worker) without recursively loading
    unrelated workers. Controller startup and the CLI call this function before
    they rely on the complete registry.
    """
    for name in _WORKER_EXPORTS:
        _load_worker(name)


def __getattr__(name: str) -> Any:
    """Preserve the historical task_manager.tasks.<worker> public imports lazily."""
    if name in _WORKER_EXPORTS:
        return _load_worker(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["load_all_tasks", *_WORKER_EXPORTS]
