from __future__ import annotations

from backend.services.download_recovery import STARTUP_RECOVERY_PAUSE_OWNER, recover_download_filesystem
from backend.db.core import run_write_transaction, write_priority
from backend.services.retired_folders import retire_changed_folders

import logging
import sys
import threading
from contextlib import asynccontextmanager, contextmanager

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from sqlalchemy.exc import IntegrityError

from backend.api.demo_refusals import demo_refusal
from backend.api.versions import CURRENT_API_PREFIX, api_version_of
from backend.api.errors import (
    collection_already_added_handler, files_refused_handler, integrity_error_handler, source_request_error_handler,
    validation_error_handler,
)
from backend.services.download_ownership import FilesRefusedError
from backend.services.sites import CollectionAlreadyAddedError
from backend.services.source_requests import SourceRequestError
from backend.utils.custom_index import CustomIndexNotReadyError
from backend.db import get_session
from backend.security.auth import resolve_access
from backend.security.access import LinkNotAllowed
from backend.services.errors import ServiceError
from task_manager.scheduler.requester import current_requester
from config import get_settings
from config.demo import FETCH_LIMIT_BYTES, FETCH_LIMIT_MESSAGE, demo_mode
from downloader.budget import limit_fetched_bytes
from config.network import NO_INTERNET_CONNECTION_MESSAGE, is_no_internet_error


logger = logging.getLogger(__name__)

# Paths within each API version that anyone may call, signed in or not.
PUBLIC_API_PATHS = frozenset({
    "/auth/status",
    "/auth/login",
    "/auth/logout",
    # Signing in through the OpenID Connect provider, and coming back from it.
    "/auth/oidc/start",
    "/auth/oidc/callback",
    "/config/public",
    # For Prometheus; it only reports counts.
    "/metrics",
})


@contextmanager
def db_session():
    s = get_session()
    try:
        yield s
    finally:
        s.close()


def _recover_download_filesystem(download_settings, scheduled_work_pause) -> None:
    """Reconcile crash leftovers without delaying API readiness.

    The caller acquires a scheduled-work pause before controller startup and
    hands that lease to this background thread. Other critical work may hold its
    own lease at the same time; normal work resumes only after the final lease is
    released.
    """
    try:
        logger.info("Starting background download filesystem recovery")
        try:
            retired = retire_changed_folders(download_settings)
            if retired:
                logger.info("Removed %s folder(s) VODLoft no longer uses after a folder setting changed", retired)
        except Exception:
            # Leaving an old folder behind must not keep crash leftovers from being cleaned up.
            logger.exception("Could not remove the folders of changed folder settings")
        recovery = recover_download_filesystem(download_settings)
        logger.info(
            "Download filesystem recovery complete: reconciled %s replacement(s) and %s interrupted rename(s), cleaned %s stale path claim(s), %s temporary workspace(s), %s expired Stream Video Cache file(s) and %s quick download(s)",
            recovery.replacements,
            recovery.relocations,
            recovery.reservations,
            recovery.temporary_workspaces,
            recovery.stream_cache_files,
            recovery.quick_downloads,
        )
    except Exception:
        # Filesystem recovery is best-effort crash cleanup. A transient mount or
        # permissions problem must not leave every background task paused forever.
        logger.exception(
            "Download filesystem recovery failed; releasing its scheduled-work pause without complete cleanup"
        )
    finally:
        scheduled_work_pause.release()


# API requests and task threads share Python's interpreter lock. A request gives it up
# for every row it reads from SQLite, every file it reads and every answer it sends, and
# beside a task thread that is computing it then waits a whole switch interval to get it
# back. With Python's default of 5 ms a request reading 5,000 rows took half a minute
# beside four busy task threads; at 0.5 ms it takes a few seconds, for about a tenth less
# throughput on threads that only compute.
_THREAD_SWITCH_INTERVAL_SECONDS = 0.0005


@asynccontextmanager
async def application_lifespan(app: FastAPI):
    """Own the background controller for exactly one ASGI app lifespan."""
    import controller
    from task_manager.scheduler.scheduler import (
        pause_scheduled_work,
        start_scheduler,
    )

    settings = get_settings()
    sys.setswitchinterval(_THREAD_SWITCH_INTERVAL_SECONDS)
    # A secret key file that holds no generated key stops VODLoft here, not at the first sign-in.
    from backend.security.crypto import get_fernet
    get_fernet()

    # Snapshot file/environment metadata and run settings diagnostics once at
    # startup. Settings GET requests then serve this in-memory state; config.yml
    # and environment changes intentionally take effect only after restart.
    from backend.api.endpoints.settings.service import initialize_settings_runtime_state
    initialize_settings_runtime_state()

    # Acquire the filesystem-recovery lease before controller startup so no
    # normal job can slip through while durable work is being restored. Critical
    # tasks (for example background migrations) use their own scheduler lane and
    # may start while this lease is active.
    start_scheduler()
    filesystem_pause = pause_scheduled_work(
        "download filesystem recovery",
        owner_key=STARTUP_RECOVERY_PAUSE_OWNER,
    )

    started = False
    recovery_started = False
    notification_worker = None
    try:
        controller.start_controller()
        started = True

        recovery_thread = threading.Thread(
            target=_recover_download_filesystem,
            args=(settings.download_settings, filesystem_pause),
            name="vodloft-startup-download-recovery",
            daemon=True,
        )
        recovery_thread.start()
        recovery_started = True

        from backend.services.speed_limit import start_speed_limit
        from backend.services.notifications.worker import start_notification_worker

        start_speed_limit()
        notification_worker = start_notification_worker()
        yield
    finally:
        if notification_worker is not None:
            stop_event, worker_thread = notification_worker
            stop_event.set()
            worker_thread.join(timeout=10)
        if not recovery_started:
            filesystem_pause.release()
        if started:
            controller.stop_controller()


async def _network_aware_http_exception_handler(
    request: Request,
    exc: StarletteHTTPException,
):
    """Normalize HTTP errors whose underlying cause is a local internet outage."""
    if is_no_internet_error(exc):
        logger.warning(NO_INTERNET_CONNECTION_MESSAGE)
        return JSONResponse(
            {"detail": NO_INTERNET_CONNECTION_MESSAGE},
            status_code=503,
        )
    return await http_exception_handler(request, exc)


def create_app() -> FastAPI:
    from backend.log_file import configure_log_file
    from backend.logging_buffer import install_application_log_handler
    settings = get_settings()
    install_application_log_handler(settings.log_level)
    configure_log_file(settings)
    if demo_mode():
        # The demo restarts on every reset, which starts the count again.
        limit_fetched_bytes(FETCH_LIMIT_BYTES, FETCH_LIMIT_MESSAGE)

    app = FastAPI(
        title="VODLoft API",
        summary="The VODLoft API",
        version=settings.app_version,
        lifespan=application_lifespan,
    )

    # Exception handlers
    app.add_exception_handler(IntegrityError, integrity_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(SourceRequestError, source_request_error_handler)
    app.add_exception_handler(FilesRefusedError, files_refused_handler)
    app.add_exception_handler(CollectionAlreadyAddedError, collection_already_added_handler)
    app.add_exception_handler(StarletteHTTPException, _network_aware_http_exception_handler)

    @app.exception_handler(CustomIndexNotReadyError)
    async def _custom_index_waiting(_request: Request, error: CustomIndexNotReadyError):
        if error.repair_collection_id is not None and error.repair_profile_id is not None:
            from backend.services.custom_indexes import request_custom_index_reconciliation
            def work(session):
                request_custom_index_reconciliation(
                    session, collection_id=error.repair_collection_id,
                    local_media_profile_id=error.repair_profile_id,
                )

            # Off the event loop: the write may wait for its turn.
            await run_in_threadpool(run_write_transaction, work)
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(LinkNotAllowed)
    async def _link_not_allowed(_request: Request, error: LinkNotAllowed):
        return JSONResponse({"detail": str(error)}, status_code=403)

    @app.exception_handler(ServiceError)
    async def _service_error(_request: Request, error: ServiceError):
        if error.field is None:
            return JSONResponse({"detail": str(error)}, status_code=error.status_code)
        return JSONResponse(
            {"detail": [
                {"loc": ["body", *(field if isinstance(field, tuple) else (field,))], "msg": message, "type": error.kind}
                for field, message in {error.field: str(error), **error.other_fields}.items()
            ]},
            status_code=error.status_code,
        )

    # Auth middleware: every /api/<version>/* call needs someone signed in, except signing
    # in itself and the public config the login page reads. Who it is, and what
    # they may do, travels on request.state.access to the routes' requires(...).
    @app.middleware("http")
    async def _auth_guard(request: Request, call_next):
        try:
            # Allow CORS preflight requests to pass through without auth
            if request.method == "OPTIONS":
                return await call_next(request)

            # Outside every API version are only the health check, the list of versions and the answer that
            # tells a client its version is not one of them, which anyone may read.
            version, path = api_version_of(request.url.path)
            if version is not None and path not in PUBLIC_API_PATHS:
                access = await run_in_threadpool(resolve_access, request)
                if access is None:
                    return JSONResponse({"detail": "Not authenticated"}, status_code=401)
                if access.must_change_password and not path.startswith("/auth/"):
                    return JSONResponse({"detail": "Choose a new password first."}, status_code=403)
                if demo_mode() and (refusal := demo_refusal(request.method, path)) is not None:
                    return JSONResponse({"detail": refusal}, status_code=403)
                request.state.access = access
                # Operations created while handling this request remember who asked.
                current_requester.set(access.user_id)
            return await call_next(request)
        except Exception as exc:
            # External HTTP clients use several libraries. Normalize only strong
            # local-connectivity signals here so ordinary upstream/API failures keep
            # their existing diagnostics and status handling.
            if not is_no_internet_error(exc):
                raise
            logger.warning(NO_INTERNET_CONNECTION_MESSAGE)
            return JSONResponse(
                {"detail": NO_INTERNET_CONNECTION_MESSAGE},
                status_code=503,
            )

    # Someone waits for every request's answer, so its writes go before the scheduler's background
    # writes. Added after the auth guard so it wraps it, and signing in counts as well.
    @app.middleware("http")
    async def _interactive_writes(request: Request, call_next):
        with write_priority("interactive"):
            return await call_next(request)

    # Added after the auth guard so it wraps it: its 401 and 403 answers get CORS headers too.
    # The pages that may call the API with the user's sign-in from another address.
    from backend.security.origins import allowed_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Background tasks wait at their queries while a request is answered, also while it is signed in.
    from backend.requests_first import RequestsFirstMiddleware
    app.add_middleware(RequestsFirstMiddleware)

    # Outermost, so a slow request's time includes every middleware above.
    from backend.slow_requests import SlowRequestMiddleware
    app.add_middleware(SlowRequestMiddleware)

    # Import routers lazily to avoid circular imports during app module import
    from backend.api.endpoints import (
        dailywire_router,
        download_profile_router,
        media_download_router,
        collection_router,
        creator_router,
        movie_router,
        video_router,
        library_router,
        onboarding_router,
        operation_router,
        source_router,
        puller_router,
        quick_download_router,
        episode_router,
        season_router,
        setting_router,
        local_media_profile_router,
        collection_local_media_profile_router,
        video_local_media_profile_router,
        config_router,
        rss_stream_profile_router,
        iptv_stream_profile_router,
        webdav_stream_profile_router,
        stream_profile_router,
        task_router,
        feeds_router,
        iptv_router,
        webdav_router,
        xtream_router,
        custom_metadata_router,
        logs_router,
        user_router,
        import_router,
        assets_router,
        health_router,
        health_check_router,
        attention_router,
        regex_router,
        notification_router,
        account_notification_router,
        push_router,
        api_versions_router,
        browser_extension_router,
    )
    from backend.api.endpoints.auth.router import router as auth_router

    # Signing in, and who is signed in
    app.include_router(auth_router, prefix=CURRENT_API_PREFIX)

    # Keep podcast feed, IPTV and WebDAV endpoints outside of /api to prevent authentication
    app.include_router(feeds_router)
    app.include_router(iptv_router)
    app.include_router(webdav_router)
    # IPTV apps look for an Xtream Codes server's addresses at the root.
    app.include_router(xtream_router)
    app.include_router(health_check_router)
    app.include_router(health_router, prefix=CURRENT_API_PREFIX)
    app.include_router(attention_router, prefix=CURRENT_API_PREFIX)

    # Protected API endpoints (shielded by middleware above)
    app.include_router(dailywire_router, prefix=CURRENT_API_PREFIX)
    app.include_router(download_profile_router, prefix=CURRENT_API_PREFIX)
    app.include_router(episode_router, prefix=CURRENT_API_PREFIX)
    app.include_router(season_router, prefix=CURRENT_API_PREFIX)
    app.include_router(media_download_router, prefix=CURRENT_API_PREFIX)
    app.include_router(collection_router, prefix=CURRENT_API_PREFIX)
    app.include_router(creator_router, prefix=CURRENT_API_PREFIX)
    app.include_router(movie_router, prefix=CURRENT_API_PREFIX)
    app.include_router(video_router, prefix=CURRENT_API_PREFIX)
    app.include_router(library_router, prefix=CURRENT_API_PREFIX)
    app.include_router(onboarding_router, prefix=CURRENT_API_PREFIX)
    app.include_router(source_router, prefix=CURRENT_API_PREFIX)
    app.include_router(operation_router, prefix=CURRENT_API_PREFIX)
    app.include_router(puller_router, prefix=CURRENT_API_PREFIX)
    app.include_router(quick_download_router, prefix=CURRENT_API_PREFIX)
    app.include_router(setting_router, prefix=CURRENT_API_PREFIX)
    app.include_router(import_router, prefix=CURRENT_API_PREFIX)
    app.include_router(regex_router, prefix=CURRENT_API_PREFIX)
    app.include_router(local_media_profile_router, prefix=CURRENT_API_PREFIX)
    app.include_router(collection_local_media_profile_router, prefix=CURRENT_API_PREFIX)
    app.include_router(video_local_media_profile_router, prefix=CURRENT_API_PREFIX)
    app.include_router(custom_metadata_router, prefix=CURRENT_API_PREFIX)
    app.include_router(config_router, prefix=CURRENT_API_PREFIX)
    app.include_router(rss_stream_profile_router, prefix=CURRENT_API_PREFIX)
    app.include_router(iptv_stream_profile_router, prefix=CURRENT_API_PREFIX)
    app.include_router(webdav_stream_profile_router, prefix=CURRENT_API_PREFIX)
    app.include_router(stream_profile_router, prefix=CURRENT_API_PREFIX)
    app.include_router(task_router, prefix=CURRENT_API_PREFIX)
    app.include_router(logs_router, prefix=CURRENT_API_PREFIX)
    app.include_router(user_router, prefix=CURRENT_API_PREFIX)
    app.include_router(assets_router, prefix=CURRENT_API_PREFIX)
    app.include_router(notification_router, prefix=CURRENT_API_PREFIX)
    app.include_router(account_notification_router, prefix=CURRENT_API_PREFIX)
    app.include_router(push_router, prefix=CURRENT_API_PREFIX)
    app.include_router(browser_extension_router, prefix=CURRENT_API_PREFIX)

    # Last, so its catch-all for paths outside every API version comes after every real route.
    app.include_router(api_versions_router)

    # Last, so every route above wins over the UI's pages.
    ui_directory = get_settings().ui_directory
    if ui_directory is not None:
        from backend.web_ui import add_web_ui
        add_web_ui(app, ui_directory)

    return app
