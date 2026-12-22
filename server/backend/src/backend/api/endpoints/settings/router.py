from fastapi import APIRouter, HTTPException, status

from backend.api.models.operations import TaskOperationAccepted
from backend.api.models.settings import (
    LibraryDefaultsAPIRead, SettingsAPIRead, SettingsAPIUpdate, SpeedLimitStatusRead,
)
from backend.api.models.site_settings import SiteSettingSpecAPIRead, SiteSettingsAPIRead, SitesSettingsAPIRead
from backend.services import speed_limit
from backend.services.site_settings import list_sites_settings
from config.settings.site_settings import SITE_SETTINGS
from config import get_settings
from config.settings.submodels import DownloadMode
from backend.app import db_session
from backend.services.collection_assets import request_collection_asset_reconciliation
from backend.services.download_ownership import files_left_alone_changed
from .service import (
    SettingsManagedByEnvironmentError,
    SettingsPersistenceError,
    get_ui_settings,
    save_ui_settings,
    run_cron_job_now,
)
from backend.security.access import Area, Level
from backend.security.deps import requires, requires_any
from backend.db.core import run_write_transaction


router = APIRouter(prefix="/settings", tags=["Settings"])


@router.get("", dependencies=[requires(Area.SETTINGS, Level.MANAGE)], response_model=SettingsAPIRead)
def settings_get():
    """Return all settings intentionally exposed by the VODLoft UI."""
    return get_ui_settings()


@router.get(
    "/library-defaults",
    dependencies=[requires_any((Area.LIBRARY, Level.VIEW), (Area.LOCAL_MEDIA_PROFILES, Level.VIEW))],
    response_model=LibraryDefaultsAPIRead,
)
def library_defaults():
    """What Local Media Profiles fall back to."""
    settings = get_settings()
    return LibraryDefaultsAPIRead(
        # Where VODLoft leaves downloaded files alone, every download goes through the temporary folder.
        download_mode=(
            settings.download_settings.download_mode if settings.download_settings.change_downloaded_files
            else DownloadMode.TEMPORARY
        ),
        change_downloaded_files=settings.download_settings.change_downloaded_files,
        thumbnail_mode=settings.download_settings.thumbnail_mode,
        metadata_mode=settings.download_settings.metadata_mode,
        download_collection_assets=settings.download_settings.download_collection_assets,
        filename_restriction_mode=settings.download_settings.filename_restriction_mode,
    )


@router.get("/speed-limit", dependencies=[requires(Area.SETTINGS, Level.MANAGE)], response_model=SpeedLimitStatusRead)
def settings_speed_limit():
    """The download speed limit as it applies right now, and the connection speed VODLoft measured."""
    return SpeedLimitStatusRead.model_validate(speed_limit.status())


@router.get("/sites", dependencies=[requires(Area.SETTINGS, Level.MANAGE)], response_model=SitesSettingsAPIRead)
def sites_settings():
    """The settings a Site can have of its own, and every Site VODLoft has seen with the ones it shows."""
    with db_session() as s:
        return SitesSettingsAPIRead(
            specs=[SiteSettingSpecAPIRead.model_validate(spec) for spec in SITE_SETTINGS.values()],
            sites=[SiteSettingsAPIRead.model_validate(listing) for listing in list_sites_settings(s)],
        )


@router.put("", dependencies=[requires(Area.SETTINGS, Level.MANAGE)], response_model=SettingsAPIRead)
def settings_update(body: SettingsAPIUpdate):
    """Persist only explicitly changed UI fields into config.yml."""
    try:
        result = save_ui_settings(body)
    except SettingsManagedByEnvironmentError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SettingsPersistenceError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    if "downloadSettings.changeDownloadedFiles" in body.changed_fields:
        run_write_transaction(files_left_alone_changed)
    if set(body.changed_fields) & {
        "downloadSettings.downloadCollectionAssets", "downloadSettings.collectionArtworkFallbackFormat",
        "downloadSettings.downloadRoot", "downloadSettings.filenameRestrictionMode",
        "downloadSettings.ffmpegPath",
    }:
        def work(session):
            request_collection_asset_reconciliation(session)

        run_write_transaction(work)
    return result


@router.post(
    "/leave-downloaded-files", dependencies=[requires(Area.SETTINGS, Level.MANAGE)], response_model=SettingsAPIRead,
)
def settings_leave_downloaded_files():
    """Stop changing files once they are downloaded, for a download folder where VODLoft may add files but not change
    them, as the button on what Home and errors say about such files asks."""
    current = get_ui_settings()
    values = current.values.model_copy(update={
        "download_settings": current.values.download_settings.model_copy(update={"change_downloaded_files": False}),
    })
    return settings_update(SettingsAPIUpdate(
        values=values, changed_fields=["downloadSettings.changeDownloadedFiles"],
    ))


@router.post(
    "/cron/{job}/run",
    dependencies=[requires(Area.SETTINGS, Level.MANAGE)],
    response_model=TaskOperationAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def settings_cron_run(job: str):
    """Run one configured cron job immediately as a TaskOperation."""
    try:
        return run_write_transaction(lambda session: run_cron_job_now(session, job))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
