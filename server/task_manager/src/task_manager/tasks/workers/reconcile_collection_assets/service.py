from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import os
import tempfile
from typing import Callable

from downloader import DownloadCanceled
from sqlalchemy import String, and_, cast, func, or_, select

from backend.db.models import DownloadProfile, Episode, EpisodeMediaDownload, Collection, CollectionLocalMediaProfile
from backend.db.core import run_write_transaction
from backend.db.models.CollectionLocalAsset import CollectionLocalAsset
from backend.services.download_relocation import remove_folders_left_empty
from backend.services.download_options import effective_filename_mode, file_changes
from backend.services.thumbnails import is_own_thumbnail, own_thumbnail_file
from backend.services.collection_assets import (
    CollectionNfoFile, collection_nfo_files, resolve_collection_media_directory, shared_root_conflict,
    collection_asset_sources, collection_assets_enabled, collection_profile_is_managed, collection_profile_roots,
)
from backend.utils.collection_asset_files import (
    ArtworkConflict, PreparedCollectionAsset, UserArtworkKept, asset_file_hash, asset_file_lock,
    download_collection_asset, publish_collection_asset, safe_asset_path,
)
from config import get_settings
from controller.db_utils import db_session
from task_manager.scheduler.results import TaskResult
from task_manager.tasks.helpers.progress import update_progress

logger = logging.getLogger(__name__)
_REFRESH_AFTER = timedelta(days=1)
_SUPPORTED_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")


def _log_level(exc: ArtworkConflict) -> int:
    """A file the user keeps is expected and comes up on every run; other conflicts need a look."""
    return logging.INFO if isinstance(exc, UserArtworkKept) else logging.WARNING


@dataclass(frozen=True)
class AssetPlan:
    collection_id: int
    profile_id: int
    kind: str
    url: str
    directory: Path
    download_root: Path
    output_template: str
    forced_format: str | None = None


def _fallback_format() -> str:
    value = get_settings().download_settings.collection_artwork_fallback_format
    return str(getattr(value, "value", value))


def _expected_output_format(row: CollectionLocalAsset, plan: AssetPlan) -> str | None:
    if plan.forced_format is not None:
        return plan.forced_format
    if row.source_format in {"jpg", "png"}:
        return row.source_format
    if row.source_format == "other":
        return _fallback_format()
    return None


def _current(session, plan: AssetPlan) -> bool:
    profile = session.get(CollectionLocalMediaProfile, plan.profile_id)
    collection = session.get(Collection, plan.collection_id)
    if profile is None or collection is None or not collection_assets_enabled(profile):
        return False
    if profile.output_template != plan.output_template:
        return False
    if not collection_profile_is_managed(session, plan.collection_id, plan.profile_id):
        return False
    if Path(get_settings().download_settings.download_root).resolve() != plan.download_root:
        return False
    source = next((candidate for candidate in collection_asset_sources(collection) if candidate.kind == plan.kind), None)
    return (
        resolve_collection_media_directory(
            collection, profile.output_template, filename_mode=effective_filename_mode(profile),
        ).path == str(plan.directory)
        and source is not None
        and source.url == plan.url
        and source.forced_format == plan.forced_format
    )


def _path_rows(session, path: Path) -> list[CollectionLocalAsset]:
    return list(session.scalars(select(CollectionLocalAsset).where(CollectionLocalAsset.file_path == str(path))))


def _direct_child_path_filter(column, directory: Path):
    prefix = f"{directory}{os.sep}"
    relative = cast(func.substr(column, len(prefix) + 1), String)
    return and_(
        column.startswith(prefix, autoescape=True),
        ~relative.contains(os.sep, autoescape=True),
    )


def _expected_format_filter(plan: AssetPlan):
    if plan.forced_format is not None:
        return CollectionLocalAsset.file_path.endswith(
            f".{plan.forced_format}",
            autoescape=True,
        )

    fallback = _fallback_format()
    return or_(
        and_(
            CollectionLocalAsset.source_format == "jpg",
            CollectionLocalAsset.file_path.endswith(".jpg", autoescape=True),
        ),
        and_(
            CollectionLocalAsset.source_format == "png",
            CollectionLocalAsset.file_path.endswith(".png", autoescape=True),
        ),
        and_(
            CollectionLocalAsset.source_format == "other",
            CollectionLocalAsset.file_path.endswith(
                f".{fallback}",
                autoescape=True,
            ),
        ),
    )


def _owned_file(session, plan: AssetPlan, target: Path):
    safe_asset_path(plan.download_root, target)
    rows = _path_rows(session, target)
    if any(row.collection_id != plan.collection_id for row in rows):
        raise ArtworkConflict(f"Another collection owns artwork at {target}")

    # Artwork may sit beside the same picture in another format; an NFO file has no other format.
    for suffix in _SUPPORTED_EXTENSIONS if target.suffix.lower() in _SUPPORTED_EXTENSIONS else ():
        alternate = target.with_suffix(suffix)
        if alternate == target or not (alternate.exists() or alternate.is_symlink()):
            continue
        alternate_rows = _path_rows(session, alternate)
        alternate_digest = asset_file_hash(alternate)
        if alternate_digest is None or not any(
            row.collection_id == plan.collection_id
            and alternate_digest in (row.content_hash, row.pending_hash)
            for row in alternate_rows
        ):
            raise UserArtworkKept(f"Existing alternate-format artwork was left untouched: {alternate}")

    digest = asset_file_hash(target)
    if digest is not None and not any(digest in (row.content_hash, row.pending_hash) for row in rows):
        raise UserArtworkKept(f"User-supplied or edited artwork was left untouched: {target}")
    return rows, digest


def _owner(session, rows, plan: AssetPlan, target: Path) -> CollectionLocalAsset:
    owner = next((
        row for row in rows
        if row.local_media_profile_id == plan.profile_id and row.asset_type == plan.kind
    ), None)
    if owner is None:
        owner = CollectionLocalAsset(
            collection_id=plan.collection_id,
            local_media_profile_id=plan.profile_id,
            asset_type=plan.kind,
            file_path=str(target),
        )
        session.add(owner)
        rows.append(owner)
    return owner


def _claim_fresh_asset(
    plan: AssetPlan,
    now: datetime,
    check_canceled: Callable[[], None],
) -> tuple[bool, Path | None]:
    with db_session() as session:
        if not _current(session, plan):
            return False, None
        candidates = [
            Path(path)
            for path in session.scalars(
                select(CollectionLocalAsset.file_path).where(
                    CollectionLocalAsset.collection_id == plan.collection_id,
                    CollectionLocalAsset.asset_type == plan.kind,
                    CollectionLocalAsset.source_url == plan.url,
                    CollectionLocalAsset.pending_hash.is_(None),
                    CollectionLocalAsset.checked_at.is_not(None),
                    CollectionLocalAsset.checked_at > now - _REFRESH_AFTER,
                    _direct_child_path_filter(
                        CollectionLocalAsset.file_path,
                        plan.directory,
                    ),
                    _expected_format_filter(plan),
                )
            )
        ]

    for target in dict.fromkeys(candidates):
        check_canceled()
        with asset_file_lock(plan.download_root, target, check_canceled):
            def work(session):
                if not _current(session, plan):
                    return False, None
                rows = _path_rows(session, target)
                if any(row.collection_id != plan.collection_id for row in rows):
                    raise ArtworkConflict(f"Another collection owns artwork at {target}")
                digest = asset_file_hash(target)
                owned_by_profile = next((
                    row for row in rows
                    if row.collection_id == plan.collection_id
                    and row.local_media_profile_id == plan.profile_id
                    and row.asset_type == plan.kind
                ), None)
                if owned_by_profile is not None and digest not in (
                    owned_by_profile.content_hash,
                    owned_by_profile.pending_hash,
                ):
                    raise UserArtworkKept(f"User-supplied or edited artwork was left untouched: {target}")
                fresh = next((
                    row for row in rows
                    if row.collection_id == plan.collection_id
                    and row.asset_type == plan.kind
                    and digest is not None
                    and row.content_hash == digest
                    and row.pending_hash is None
                    and row.source_url == plan.url
                    and row.checked_at is not None
                    and now - row.checked_at < _REFRESH_AFTER
                    and _expected_output_format(row, plan) is not None
                    and target.suffix.lower() == f".{_expected_output_format(row, plan)}"
                ), None)
                if fresh is None:
                    return None
                owner = _owner(session, rows, plan, target)
                owner.content_hash = digest
                owner.pending_hash = None
                owner.source_url = plan.url
                owner.source_format = fresh.source_format
                owner.checked_at = fresh.checked_at
                return True, target

            found = run_write_transaction(work)
            if found is not None:
                return found
    return True, None


def _cleanup_obsolete_variants(
    plan: AssetPlan,
    current_target: Path,
    check_canceled: Callable[[], None],
) -> None:
    if not file_changes().deletes:
        # The artwork in the format it had stays beside the new one.
        return
    with db_session() as session:
        obsolete = [
            (row_id, Path(file_path))
            for row_id, file_path in session.execute(
                select(CollectionLocalAsset.id, CollectionLocalAsset.file_path).where(
                    CollectionLocalAsset.collection_id == plan.collection_id,
                    CollectionLocalAsset.local_media_profile_id == plan.profile_id,
                    CollectionLocalAsset.asset_type == plan.kind,
                    CollectionLocalAsset.file_path != str(current_target),
                    _direct_child_path_filter(
                        CollectionLocalAsset.file_path,
                        plan.directory,
                    ),
                )
            )
        ]

    for record_id, path in obsolete:
        check_canceled()
        try:
            with asset_file_lock(plan.download_root, path, check_canceled):
                def work(session):
                    row = session.get(CollectionLocalAsset, record_id)
                    if row is None or not _current(session, plan):
                        return None
                    replacement = session.scalar(select(CollectionLocalAsset).where(
                        CollectionLocalAsset.collection_id == plan.collection_id,
                        CollectionLocalAsset.local_media_profile_id == plan.profile_id,
                        CollectionLocalAsset.asset_type == plan.kind,
                        CollectionLocalAsset.file_path == str(current_target),
                    ))
                    if (
                        replacement is None
                        or replacement.content_hash is None
                        or asset_file_hash(current_target) != replacement.content_hash
                    ):
                        return None
                    shared = session.scalar(select(CollectionLocalAsset.id).where(
                        CollectionLocalAsset.file_path == str(path),
                        CollectionLocalAsset.id != record_id,
                    ).limit(1))
                    if shared is None:
                        digest = asset_file_hash(path)
                        if digest is not None and digest in (row.content_hash, row.pending_hash):
                            safe_asset_path(plan.download_root, path).unlink(missing_ok=True)
                    session.delete(row)

                run_write_transaction(work)
        except ArtworkConflict as exc:
            logger.log(_log_level(exc), "Old collection artwork variant was left untouched: %s", exc)


def _own_picture(url: str) -> Path | None:
    """The file of a picture VODLoft keeps itself, such as one the user gave a custom collection."""
    if not is_own_thumbnail(url):
        return None
    path = own_thumbnail_file(url)
    if path is None:
        raise FileNotFoundError(f"The collection's picture {url} is missing")
    return path


def _refresh_asset(plan: AssetPlan, check_canceled: Callable[[], None]) -> bool:
    check_canceled()
    now = datetime.now(timezone.utc)
    current, fresh_target = _claim_fresh_asset(plan, now, check_canceled)
    if not current:
        return False
    if fresh_target is not None:
        _cleanup_obsolete_variants(plan, fresh_target, check_canceled)
        return True

    with tempfile.TemporaryDirectory(prefix="vodloft-show-assets-") as temporary:
        settings = get_settings().download_settings
        prepared: PreparedCollectionAsset = download_collection_asset(
            plan.url,
            Path(temporary),
            ffmpeg_path=settings.ffmpeg_path,
            fallback_format=settings.collection_artwork_fallback_format,
            forced_format=plan.forced_format,
            check_canceled=check_canceled,
            local=_own_picture(plan.url),
        )
        target = plan.directory / f"{plan.kind}.{prepared.output_format}"

        def record(row: CollectionLocalAsset) -> None:
            row.source_url = plan.url
            row.source_format = prepared.source_format
            row.checked_at = now

        if not _publish_owned_file(
            plan, prepared.path, target, current=lambda session: _current(session, plan), record=record,
            check_canceled=check_canceled,
        ):
            return False

    _cleanup_obsolete_variants(plan, target, check_canceled)
    return True


def _publish_owned_file(
    plan: AssetPlan | NfoPlan,
    prepared: Path,
    target: Path,
    *,
    current: Callable[[object], bool],
    record: Callable[[CollectionLocalAsset], None],
    check_canceled: Callable[[], None],
) -> bool:
    """Put a prepared file at ``target`` for the plan's profile, unless someone else's file is there.

    False when the plan stopped being current. ``record`` notes where the file came from on each owner.
    """
    new_hash = asset_file_hash(prepared)
    if new_hash is None:
        raise ValueError("Prepared collection file disappeared before publication")
    if not file_changes().modifies and target.exists():
        raise UserArtworkKept(f"VODLoft doesn't modify downloaded files, so it left {target} as it is")
    check_canceled()
    with asset_file_lock(plan.download_root, target, check_canceled):
        def claim(session) -> tuple[list[int], str | None] | None:
            """Mark the file as being replaced; None when the plan is no longer current."""
            if not current(session):
                return None
            if shared_root_conflict(collection_profile_roots(session), plan.collection_id, str(plan.directory)):
                raise ArtworkConflict("The collection directory became shared by another collection")
            rows, previous_hash = _owned_file(session, plan, target)
            _owner(session, rows, plan, target)
            for row in rows:
                row.pending_hash = new_hash
            session.flush()
            return [row.id for row in rows], previous_hash

        claimed = run_write_transaction(claim)
        if claimed is None:
            return False
        row_ids, previous_hash = claimed
        if new_hash != previous_hash:
            publish_collection_asset(
                prepared,
                target,
                download_root=plan.download_root,
                expected_hash=previous_hash,
                check_canceled=check_canceled,
            )

        def publish(session) -> None:
            for row_id in row_ids:
                row = session.get(CollectionLocalAsset, row_id)
                if row is None:
                    continue
                row.content_hash = new_hash
                row.pending_hash = None
                record(row)

        run_write_transaction(publish)
    return True


@dataclass(frozen=True)
class NfoPlan:
    """A show or season NFO file to write for one collection and profile."""

    collection_id: int
    profile_id: int
    directory: Path
    """The collection's folder."""
    download_root: Path
    file: CollectionNfoFile

    @property
    def kind(self) -> str:
        return self.file.kind


def _wanted_nfos(session, collection_id: int, profile_id: int, roots) -> tuple[Path, tuple[CollectionNfoFile, ...]] | None:
    """The collection's folder and the NFO files the profile wants in it; None when it has no folder of its own."""
    profile = session.get(CollectionLocalMediaProfile, profile_id)
    collection = session.get(Collection, collection_id)
    root = roots.get((collection_id, profile_id))
    if profile is None or collection is None or root is None or root.path is None:
        return None
    if shared_root_conflict(roots, collection_id, root.path):
        return None
    return Path(root.path), collection_nfo_files(session, collection, profile, Path(root.path))


def _current_nfo(session, plan: NfoPlan) -> bool:
    wanted = _wanted_nfos(session, plan.collection_id, plan.profile_id, collection_profile_roots(session))
    return wanted is not None and wanted[0] == plan.directory and plan.file in wanted[1]


def _write_nfo(plan: NfoPlan, check_canceled: Callable[[], None]) -> bool:
    target = plan.file.path
    with tempfile.TemporaryDirectory(prefix="vodloft-show-nfo-") as temporary:
        prepared = Path(temporary) / target.name
        prepared.write_bytes(plan.file.content)
        new_hash = asset_file_hash(prepared)
        with db_session() as session:
            written = session.scalar(select(CollectionLocalAsset.id).where(
                CollectionLocalAsset.local_media_profile_id == plan.profile_id,
                CollectionLocalAsset.asset_type == plan.kind,
                CollectionLocalAsset.file_path == str(target),
                CollectionLocalAsset.content_hash == new_hash,
                CollectionLocalAsset.pending_hash.is_(None),
            ))
        if written is not None and asset_file_hash(target) == new_hash:
            return True
        return _publish_owned_file(
            plan, prepared, target, current=lambda session: _current_nfo(session, plan),
            record=lambda row: None, check_canceled=check_canceled,
        )


def _nfo_asset_filter():
    return or_(CollectionLocalAsset.asset_type == "tvshow", CollectionLocalAsset.asset_type.startswith("season-"))


def _cleanup_unwanted_nfos(
    collection_id: int, profile_id: int, wanted: set[Path], download_root: Path, check_canceled: Callable[[], None],
) -> None:
    """Remove the NFO files VODLoft wrote for the profile that it no longer wants, such as a renamed season's."""
    if not file_changes().modifies:
        # The episodes stay in the folders they are in, and these files with them.
        return
    with db_session() as session:
        unwanted = [
            (row_id, Path(file_path))
            for row_id, file_path in session.execute(
                select(CollectionLocalAsset.id, CollectionLocalAsset.file_path).where(
                    CollectionLocalAsset.collection_id == collection_id,
                    CollectionLocalAsset.local_media_profile_id == profile_id,
                    _nfo_asset_filter(),
                )
            )
            if Path(file_path) not in wanted
        ]
    emptied: set[Path] = set()
    for record_id, path in unwanted:
        check_canceled()
        try:
            with asset_file_lock(download_root, path, check_canceled):
                def work(session):
                    row = session.get(CollectionLocalAsset, record_id)
                    if row is None:
                        return
                    shared = session.scalar(select(CollectionLocalAsset.id).where(
                        CollectionLocalAsset.file_path == str(path), CollectionLocalAsset.id != record_id,
                    ).limit(1))
                    if shared is None:
                        digest = asset_file_hash(path)
                        if digest is not None and digest in (row.content_hash, row.pending_hash):
                            removed = safe_asset_path(download_root, path)
                            removed.unlink(missing_ok=True)
                            emptied.add(removed.parent)
                    session.delete(row)

                run_write_transaction(work)
        except ArtworkConflict as exc:
            logger.log(_log_level(exc), "An old show or season NFO file was left untouched: %s", exc)
    remove_folders_left_empty(emptied)


def _cleanup_old_roots(
    collection_id: int, profile_id: int, current_root: Path, download_root: Path,
    check_canceled: Callable[[], None],
) -> None:
    if not file_changes().modifies:
        # The episodes stay in the folders they are in, and the artwork with them.
        return
    with db_session() as session:
        obsolete = [
            (row_id, Path(file_path))
            for row_id, file_path in session.execute(
                select(CollectionLocalAsset.id, CollectionLocalAsset.file_path).where(
                    CollectionLocalAsset.collection_id == collection_id,
                    CollectionLocalAsset.local_media_profile_id == profile_id,
                    ~_direct_child_path_filter(
                        CollectionLocalAsset.file_path,
                        current_root,
                    ),
                    # NFO files are written again from what VODLoft knows, so they need no replacement first.
                    ~_nfo_asset_filter(),
                )
            )
        ]
        media_paths = [Path(path).resolve() for path in session.scalars(
            select(EpisodeMediaDownload.file_path).join(Episode, Episode.id == EpisodeMediaDownload.media_item_id)
            .where(Episode.collection_id == collection_id, EpisodeMediaDownload.local_media_profile_id == profile_id)
        ) if path]
    emptied: set[Path] = set()
    for record_id, path in obsolete:
        check_canceled()
        if any(media.is_relative_to(path.parent) and not media.is_relative_to(current_root) for media in media_paths):
            continue
        try:
            with asset_file_lock(download_root, path, check_canceled):
                def work(session):
                    row = session.get(CollectionLocalAsset, record_id)
                    profile = session.get(CollectionLocalMediaProfile, profile_id)
                    collection = session.get(Collection, collection_id)
                    if row is None or profile is None or collection is None or not collection_assets_enabled(profile):
                        return None
                    if not collection_profile_is_managed(session, collection_id, profile_id):
                        return None
                    if resolve_collection_media_directory(
                        collection, profile.output_template, filename_mode=effective_filename_mode(profile),
                    ).path != str(current_root):
                        return None
                    replacement = session.scalar(
                        select(CollectionLocalAsset)
                        .where(
                            CollectionLocalAsset.collection_id == collection_id,
                            CollectionLocalAsset.local_media_profile_id == profile_id,
                            CollectionLocalAsset.asset_type == row.asset_type,
                            CollectionLocalAsset.content_hash.is_not(None),
                            _direct_child_path_filter(
                                CollectionLocalAsset.file_path,
                                current_root,
                            ),
                        )
                        .order_by(CollectionLocalAsset.id)
                        .limit(1)
                    )
                    if replacement is None:
                        return None
                    if asset_file_hash(Path(replacement.file_path)) != replacement.content_hash:
                        return None
                    shared = session.scalar(select(CollectionLocalAsset.id).where(
                        CollectionLocalAsset.file_path == str(path), CollectionLocalAsset.id != record_id,
                    ).limit(1))
                    if shared is None:
                        digest = asset_file_hash(path)
                        if digest is not None and digest in (row.content_hash, row.pending_hash):
                            removed = safe_asset_path(download_root, path)
                            removed.unlink(missing_ok=True)
                            emptied.add(removed.parent)
                    session.delete(row)

                run_write_transaction(work)
        except ArtworkConflict as exc:
            logger.log(_log_level(exc), "Old collection artwork was left untouched: %s", exc)
    # The artwork was the last managed file in the folder the Collection's files were renamed out of.
    remove_folders_left_empty(emptied, keep=[current_root])


def run_reconcile_collection_assets(
    *, resource_id=None, resource_type=None, progress=None, check_canceled: Callable[[], None],
) -> TaskResult:
    warnings = []
    user_files = []
    plans = []
    cleanup = []
    nfo_plans: list[NfoPlan] = []
    nfo_cleanup: list[tuple[int, int, set[Path]]] = []
    download_root = Path(get_settings().download_settings.download_root).resolve()
    with db_session() as session:
        if resource_type == "download_profile" and resource_id:
            profile = session.get(DownloadProfile, resource_id)
            if profile is None:
                return TaskResult(summary="Download profile no longer exists", data={"artwork": 0, "nfo_files": 0, "skipped": 0})
            collection_id = profile.collection_id
        else:
            collection_id = resource_id or None
        check_canceled()
        roots = collection_profile_roots(session)
        indexed_collection_ids = set(session.scalars(select(Episode.collection_id).distinct()))
        for (current_collection_id, profile_id), root in roots.items():
            if current_collection_id not in indexed_collection_ids:
                continue
            if collection_id is not None and current_collection_id != collection_id:
                continue
            profile = session.get(CollectionLocalMediaProfile, profile_id)
            collection = session.get(Collection, current_collection_id)
            if profile is None or collection is None:
                continue
            wanted = _wanted_nfos(session, current_collection_id, profile_id, roots)
            if wanted is not None:
                nfo_plans.extend(
                    NfoPlan(current_collection_id, profile_id, wanted[0], download_root, file) for file in wanted[1]
                )
                nfo_cleanup.append((current_collection_id, profile_id, {file.path for file in wanted[1]}))
            if not collection_assets_enabled(profile):
                continue
            if root.path is None or shared_root_conflict(roots, current_collection_id, root.path):
                warnings.append(
                    f"{collection.title} via Local Media Profile '{profile.name}': "
                    f"{root.reason or 'the artwork directory is shared by another collection'}"
                )
                continue
            directory = Path(root.path)
            sources = collection_asset_sources(collection)
            plans.extend(
                AssetPlan(
                    collection.id,
                    profile_id,
                    source.kind,
                    source.url,
                    directory,
                    download_root,
                    profile.output_template,
                    source.forced_format,
                )
                for source in sources
            )
            if sources:
                cleanup.append((collection.id, profile_id, directory))

    errors = []
    failed_pairs = set()
    # Each picture and each NFO file counts as one file written.
    files = max(1, len(plans) + len(nfo_plans))
    for index, plan in enumerate(plans):
        update_progress(progress, index * 100 // files, f"Reconciling collection artwork ({index + 1}/{len(plans)})")
        try:
            if not _refresh_asset(plan, check_canceled):
                failed_pairs.add((plan.collection_id, plan.profile_id))
        except DownloadCanceled:
            raise
        except ArtworkConflict as exc:
            (user_files if isinstance(exc, UserArtworkKept) else warnings).append(str(exc))
            failed_pairs.add((plan.collection_id, plan.profile_id))
        except Exception as exc:
            logger.exception("Collection %s artwork %s could not be refreshed", plan.collection_id, plan.kind)
            errors.append(str(exc))
            failed_pairs.add((plan.collection_id, plan.profile_id))
    for collection_id, profile_id, directory in cleanup:
        if (collection_id, profile_id) not in failed_pairs:
            _cleanup_old_roots(collection_id, profile_id, directory, download_root, check_canceled)
    failed_nfo_pairs = set()
    for index, plan in enumerate(nfo_plans):
        update_progress(progress, (len(plans) + index) * 100 // files, f"Writing show and season NFO files ({index + 1}/{len(nfo_plans)})")
        try:
            if not _write_nfo(plan, check_canceled):
                failed_nfo_pairs.add((plan.collection_id, plan.profile_id))
        except DownloadCanceled:
            raise
        except ArtworkConflict as exc:
            (user_files if isinstance(exc, UserArtworkKept) else warnings).append(str(exc))
            failed_nfo_pairs.add((plan.collection_id, plan.profile_id))
        except Exception as exc:
            logger.exception("Collection %s NFO file %s could not be written", plan.collection_id, plan.file.path)
            errors.append(str(exc))
            failed_nfo_pairs.add((plan.collection_id, plan.profile_id))
    for collection_id, profile_id, wanted_paths in nfo_cleanup:
        if (collection_id, profile_id) not in failed_nfo_pairs:
            _cleanup_unwanted_nfos(collection_id, profile_id, wanted_paths, download_root, check_canceled)
    for warning in warnings:
        logger.warning("Collection artwork: %s", warning)
    for kept in user_files:
        logger.info("Collection artwork: %s", kept)
    if errors:
        raise RuntimeError(f"Could not refresh {len(errors)} collection artwork or NFO file(s): {errors[0]}")
    skipped = len(warnings) + len(user_files)
    summary = f"Reconciled collection artwork; {skipped} skipped or ambiguous destination(s)"
    update_progress(progress, 100, summary)
    return TaskResult(summary=summary, data={"artwork": len(plans), "nfo_files": len(nfo_plans), "skipped": skipped})
