"""Moving episode downloads from one Collection Local Media Profile to another.

A move hands each download record over to the target profile, so its history,
quality facts and *kept* flag come along, and moves its files to the path the
target's output template gives them. Nothing is overwritten: an episode the
target already has, a path another file holds, a missing file or a running
download is left where it is and reported.
"""
from __future__ import annotations

from backend.utils.helpers import name_in_text
import logging
import os
from collections import Counter, defaultdict
from collections.abc import Collection as CollectionOf, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.db.core import get_session, run_write_transaction, write_when_changed
from backend.db.models import Collection, CollectionLocalMediaProfile, DownloadProfile, Episode
from backend.db.models.media_download import EpisodeMediaDownload, MediaDownloadAsset
from backend.services.adoption import sidecar_assets
from backend.services.custom_indexes import profile_offered_for_collection_type
from backend.services.download_metadata import build_episode_metadata, select_thumbnail
from backend.services.download_options import (
    effective_metadata_mode, effective_thumbnail_mode, file_changes, may_give_path,
)
from backend.services.local_media_profile_chosen import profile_chosen_for_collection
from backend.services.local_media_profile_sites import profile_offered_for_site
from backend.services.media_paths import media_destination
from backend.services.sites import collection_site_key
from backend.services.download_relocation import (
    DownloadRelocation, filter_relocation_conflicts, plan_download_relocation, relocate_downloads,
)
from backend.services.media_download_history import record_media_download_history
from backend.services.episode_filters import EpisodeSelection, date_line_leaves_out, evaluate, is_date_line, protected
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.local_media_profile_types import EpisodeMoveOutcome
from backend.types.media_download_history_types import MediaDownloadHistoryAction
from backend.utils.custom_index import CustomIndexNotReadyError
from config.settings.submodels import MetadataMode, ThumbnailMode
from downloader.metadata import nfo_fingerprint, render_nfo
from downloader.storage.identity import inspect_artifact
from task_manager.tasks.media_download_operations import get_active_media_download_operation
from task_manager.tasks.workers.file_watcher.service import resolve_media_download_file

logger = logging.getLogger(__name__)

_WITH_FILE = (
    MediaDownloadArtifactStatus.AVAILABLE.value,
    MediaDownloadArtifactStatus.CORRUPTED.value,
)
_CANDIDATES = (*_WITH_FILE, MediaDownloadArtifactStatus.MISSING.value)
_THUMBNAIL_EXTENSIONS = {"image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png", "image/webp": "webp"}
_MAX_THUMBNAIL_BYTES = 20 * 1024 * 1024


class ProfileMoveError(ValueError):
    """The move can't be made as asked; the message says why."""


@dataclass
class EpisodeMove:
    download: EpisodeMediaDownload
    outcome: EpisodeMoveOutcome
    source: Path
    destination: Path | None = None
    """``None`` when the target's Custom Index numbers are not worked out yet."""
    target_download: EpisodeMediaDownload | None = None

    @property
    def episode(self) -> Episode:
        return self.download.media


@dataclass
class CollectionMove:
    collection: Collection
    type_offered: bool
    """Whether the target is for this type of Collection, such as Podcasts."""
    site_offered: bool
    """Whether the target is offered for the Collection's Site."""
    chosen_offered: bool
    """Whether the target's chosen creators and collections let it be offered for the Collection."""
    episodes: list[EpisodeMove] = field(default_factory=list)
    source_download_profiles: list[DownloadProfile] = field(default_factory=list)
    target_download_profiles: list[DownloadProfile] = field(default_factory=list)
    retention_at_risk: int = 0
    """Moved episodes the target's Download Profile would delete as older episodes."""

    @property
    def in_scope(self) -> bool:
        return self.type_offered and self.site_offered and self.chosen_offered

    @property
    def blocked(self) -> bool:
        return any(item.outcome is EpisodeMoveOutcome.SAME_PATH for item in self.episodes)

    @property
    def can_move_download_profile(self) -> bool:
        return bool(self.source_download_profiles) and not self.target_download_profiles

    def count(self, *outcomes: EpisodeMoveOutcome) -> int:
        return sum(item.outcome in outcomes for item in self.episodes)


def plan_profile_move(
    session: Session,
    source: CollectionLocalMediaProfile,
    target: CollectionLocalMediaProfile,
    *,
    collection_ids: CollectionOf[int] | None = None,
) -> list[CollectionMove]:
    """What moving the source's downloads to the target would do, per Collection. Changes nothing."""
    if source.id == target.id:
        raise ProfileMoveError("Choose another Local Media Profile to move to")

    stmt = (
        select(EpisodeMediaDownload)
        .join(Episode, Episode.id == EpisodeMediaDownload.media_item_id)
        .options(
            joinedload(EpisodeMediaDownload.media.of_type(Episode)).joinedload(Episode.collection),
            selectinload(EpisodeMediaDownload.assets),
        )
        .where(
            EpisodeMediaDownload.local_media_profile_id == source.id,
            EpisodeMediaDownload.artifact_status.in_(_CANDIDATES),
        )
        .order_by(Episode.collection_id, Episode.index, EpisodeMediaDownload.id)
    )
    if collection_ids is not None:
        stmt = stmt.where(Episode.collection_id.in_(tuple(collection_ids)))
    downloads = list(session.scalars(stmt).unique())

    episode_ids = [download.media_item_id for download in downloads]
    target_downloads: dict[int, EpisodeMediaDownload] = {
        download.media_item_id: download
        for download in session.scalars(select(EpisodeMediaDownload).where(
            EpisodeMediaDownload.local_media_profile_id == target.id,
            EpisodeMediaDownload.media_item_id.in_(episode_ids),
        ))
    } if episode_ids else {}

    by_collection: dict[int, list[EpisodeMediaDownload]] = defaultdict(list)
    for download in downloads:
        by_collection[download.media.collection_id].append(download)

    plans = []
    for collection_downloads in by_collection.values():
        collection = collection_downloads[0].media.collection
        plan = CollectionMove(
            collection=collection,
            type_offered=profile_offered_for_collection_type(target, collection),
            site_offered=profile_offered_for_site(session, target, collection_site_key(collection)),
            chosen_offered=profile_chosen_for_collection(target, collection),
            source_download_profiles=[dp for dp in collection.download_profiles if dp.local_media_profile_id == source.id],
            target_download_profiles=[dp for dp in collection.download_profiles if dp.local_media_profile_id == target.id],
        )
        plan.episodes = [
            _plan_episode(session, download, target, target_downloads.get(download.media_item_id))
            for download in collection_downloads
        ]
        _mark_shared_destinations(plan.episodes)
        if plan.target_download_profiles:
            plan.retention_at_risk = _retention_at_risk(
                session, plan.target_download_profiles[0],
                [item.download for item in plan.episodes if item.outcome.moves],
            )
        plans.append(plan)
    plans.sort(key=lambda plan: plan.collection.title.casefold())
    return plans


def _plan_episode(
    session: Session,
    download: EpisodeMediaDownload,
    target: CollectionLocalMediaProfile,
    target_download: EpisodeMediaDownload | None,
) -> EpisodeMove:
    source = Path(download.file_path)
    if get_active_media_download_operation(session, download.id) is not None:
        return EpisodeMove(download, EpisodeMoveOutcome.BUSY, source)
    if target_download is not None and target_download.artifact_status in _WITH_FILE:
        return EpisodeMove(download, EpisodeMoveOutcome.TARGET_HAS_FILE, source, target_download=target_download)
    if download.artifact_status == MediaDownloadArtifactStatus.MISSING.value or not source.is_file():
        return EpisodeMove(download, EpisodeMoveOutcome.FILE_MISSING, source)
    if target_download is not None and get_active_media_download_operation(session, target_download.id) is not None:
        return EpisodeMove(download, EpisodeMoveOutcome.BUSY, source)

    outcome = EpisodeMoveOutcome.REPLACE if target_download is not None else EpisodeMoveOutcome.MOVE
    try:
        destination = target_destination(session, download, target, source)
    except CustomIndexNotReadyError:
        return EpisodeMove(download, outcome, source, target_download=target_download)
    if destination != source and not may_give_path(source, destination):
        # It stays with its own profile, which can still forget or delete it as VODLoft may.
        outcome = EpisodeMoveOutcome.NOT_ALLOWED
    elif destination != source and destination.exists():
        outcome = EpisodeMoveOutcome.PATH_TAKEN
    return EpisodeMove(download, outcome, source, destination, target_download)


def target_destination(
    session: Session, download: EpisodeMediaDownload, target: CollectionLocalMediaProfile, source: Path,
) -> Path:
    try:
        return media_destination(session, download, target, source)
    except ValueError as exc:
        raise ProfileMoveError(str(exc)) from exc


def _mark_shared_destinations(items: Sequence[EpisodeMove]) -> None:
    counts = Counter(item.destination for item in items if item.outcome.moves and item.destination is not None)
    for item in items:
        if item.outcome.moves and item.destination is not None and counts[item.destination] > 1:
            item.outcome = EpisodeMoveOutcome.SAME_PATH


def _retention_at_risk(
    session: Session, profile: DownloadProfile, downloads: Sequence[EpisodeMediaDownload],
) -> int:
    """How many of these downloads the Download Profile's retention would delete once they are its own.

    Follows the Download Profile worker's cleanup: only a profile that deletes older
    episodes removes files, and kept downloads or Keep filters protect them.
    """
    if not downloads or not profile.delete_older_episodes or not file_changes().deletes:
        return 0
    if not any(is_date_line(item) for item in profile.filters):
        return 0
    evaluation = evaluate(session, EpisodeSelection.of_profile(profile))
    return sum(
        1 for download in downloads
        if not protected(evaluation, download) and date_line_leaves_out(evaluation, download)
    )


@dataclass(frozen=True)
class CollectionMoveResult:
    moved: int = 0
    skipped: int = 0
    sidecars_added: int = 0
    download_profiles_moved: int = 0

    def as_data(self) -> dict[str, int]:
        return {
            "episodes_moved": self.moved,
            "episodes_skipped": self.skipped,
            "sidecars_added": self.sidecars_added,
            "download_profiles_moved": self.download_profiles_moved,
        }


@dataclass
class _PlannedMove:
    """What planning a Collection's move found, kept as plain values so no transaction stays open."""
    source_id: int
    source_name: str
    target_id: int
    target_name: str
    relocations: list[DownloadRelocation]
    in_place_ids: list[int]
    skipped: int
    managing_profile_id: int | None
    movable_download_profile_ids: list[int]


def move_collection_downloads(
    *,
    source_id: int,
    target_id: int,
    collection_id: int,
    move_download_profile: bool,
    progress=None,
) -> CollectionMoveResult:
    """Move one Collection's downloads from the source profile to the target.

    Files move first, each download's path is recorded, and only then does the
    download change profile. A run that stops halfway leaves files on the source
    profile at their new path, which running the move again picks up. Planning
    and each change are short write transactions; files move and sidecars are
    made between them.
    """
    _progress(progress, 0, "Planning the move")
    planned = write_when_changed(lambda session: _plan_move(
        session, source_id=source_id, target_id=target_id, collection_id=collection_id,
        move_download_profile=move_download_profile,
    ))
    if planned is None:
        return CollectionMoveResult()

    remaining, blocked = filter_relocation_conflicts(planned.relocations)
    skipped = planned.skipped + len(blocked)
    if remaining:
        relocate_downloads(remaining, progress=progress, reason="profile_move")
    moved_items = [move.download_id for move in remaining] + planned.in_place_ids

    moved_ids, stayed = run_write_transaction(lambda session: _record_move(session, planned, moved_items))
    skipped += stayed
    profiles_moved = len(planned.movable_download_profile_ids)

    sidecars = 0
    for index, download_id in enumerate(moved_ids, start=1):
        sidecars += fill_missing_sidecars(download_id)
        _progress(progress, 90 + round(index / len(moved_ids) * 10), "Filling in missing sidecars")

    return CollectionMoveResult(
        moved=len(moved_ids), skipped=skipped,
        sidecars_added=sidecars, download_profiles_moved=profiles_moved,
    )


def _plan_move(
    session: Session, *, source_id: int, target_id: int, collection_id: int, move_download_profile: bool,
) -> _PlannedMove | None:
    """Plan the move. It looks at every file, so it first runs on a read session: finding a file updates its record
    in a transaction of its own, and only recording sidecars it does not track yet makes this run again in a write
    transaction."""
    source = session.get(CollectionLocalMediaProfile, source_id)
    target = session.get(CollectionLocalMediaProfile, target_id)
    if source is None or target is None:
        raise ProfileMoveError("The Local Media Profile no longer exists")
    plans = plan_profile_move(session, source, target, collection_ids=(collection_id,))
    if not plans:
        return None
    plan = plans[0]
    if not plan.in_scope:
        raise ProfileMoveError(f"{target.name} is not offered for {name_in_text(plan.collection.title)}")
    if plan.blocked:
        raise ProfileMoveError(
            f"Several episodes of {name_in_text(plan.collection.title)} would get the same path in {target.name}"
        )

    candidates = [item for item in plan.episodes if item.outcome.moves]
    skipped = len(plan.episodes) - len(candidates)
    moves: list[DownloadRelocation] = []
    in_place: list[int] = []
    for item in candidates:
        download = item.download
        current = resolve_media_download_file(session, download)
        if current is None:
            skipped += 1
            continue
        _record_untracked_sidecars(session, download, current)
        destination = target_destination(session, download, target, current)
        if destination == current:
            in_place.append(download.id)
            continue
        relocation = plan_download_relocation(download, current, destination)
        if not all(may_give_path(path.source, path.destination) for path in relocation.paths):
            # Such as a sidecar VODLoft may not move: the download stays with its own profile, as its preview said
            # of its file.
            skipped += 1
            continue
        moves.append(relocation)

    managing_profile = _managing_download_profile(plan, move_download_profile)
    return _PlannedMove(
        source_id=source.id, source_name=source.name, target_id=target.id, target_name=target.name,
        relocations=moves, in_place_ids=in_place, skipped=skipped,
        managing_profile_id=managing_profile.id if managing_profile is not None else None,
        movable_download_profile_ids=(
            [profile.id for profile in plan.source_download_profiles]
            if move_download_profile and plan.can_move_download_profile else []
        ),
    )


def _record_move(session: Session, planned: _PlannedMove, download_ids: list[int]) -> tuple[list[int], int]:
    """Give the moved downloads their new profile. Returns their ids, and how many stayed behind."""
    moved_ids: list[int] = []
    stayed = 0
    for download_id in download_ids:
        download = session.get(EpisodeMediaDownload, download_id)
        if download is None or download.local_media_profile_id != planned.source_id:
            continue
        existing = session.scalar(select(EpisodeMediaDownload).where(
            EpisodeMediaDownload.local_media_profile_id == planned.target_id,
            EpisodeMediaDownload.media_item_id == download.media_item_id,
        ))
        if existing is not None:
            if existing.artifact_status in _WITH_FILE:
                stayed += 1
                continue
            # The target only had a record without a file; the moved download takes its place.
            session.delete(existing)
            session.flush()
        download.local_media_profile_id = planned.target_id
        download.download_profile_id = planned.managing_profile_id
        record_media_download_history(session, download.id, MediaDownloadHistoryAction.MOVED, metadata={
            "from_profile": planned.source_name, "to_profile": planned.target_name,
            "from_profile_id": planned.source_id, "to_profile_id": planned.target_id,
        })
        moved_ids.append(download.id)
    session.flush()

    for profile_id in planned.movable_download_profile_ids:
        profile = session.get(DownloadProfile, profile_id)
        profile.local_media_profile_id = planned.target_id
        # Downloads that stayed behind no longer belong to a Download Profile of their own profile.
        for download in list(profile.episode_downloads):
            if download.local_media_profile_id == planned.source_id:
                download.download_profile_id = None
    return moved_ids, stayed


def _managing_download_profile(plan: CollectionMove, move_download_profile: bool) -> DownloadProfile | None:
    if plan.target_download_profiles:
        return plan.target_download_profiles[0]
    if move_download_profile and plan.source_download_profiles:
        return plan.source_download_profiles[0]
    return None


def _record_untracked_sidecars(session: Session, download: EpisodeMediaDownload, media_path: Path) -> None:
    """Record sidecars next to the file that VODLoft recognises but doesn't track yet, so they move along."""
    known_keys = {asset.asset_key for asset in download.assets}
    known_paths = {Path(asset.path) for asset in download.assets}
    for asset_key, kind, path in sidecar_assets(media_path):
        if asset_key in known_keys or path in known_paths:
            continue
        try:
            identity = inspect_artifact(path)
        except (OSError, ValueError):
            continue
        download.assets.append(MediaDownloadAsset(
            asset_key=asset_key, kind=kind, path=str(path), suffix=path.name[len(media_path.stem):],
            size_bytes=identity.size_bytes, fingerprint=identity.fingerprint,
        ))
    session.flush()


def fill_missing_sidecars(download_id: int) -> int:
    """Write the NFO and thumbnail the download's profile asks for but the file doesn't have yet.

    Subtitles need the episode's stream looked up again, so a move leaves them to a redownload.
    Returns how many sidecars were added. A sidecar that can't be made is logged and skipped.
    The thumbnail is fetched and the files written outside any transaction; the new
    sidecars are then recorded in a short one.
    """
    session = get_session()
    try:
        download = session.get(EpisodeMediaDownload, download_id)
        if download is None:
            return 0
        profile = download.local_media_profile
        media_path = Path(download.file_path)
        episode = download.media
        kinds = {asset.kind for asset in download.assets}
        wants_nfo = effective_metadata_mode(profile) in (MetadataMode.NFO, MetadataMode.EMBED_AND_NFO) and "nfo" not in kinds
        nfo = render_nfo(build_episode_metadata(episode, episode.collection, profile), kodi_safe=profile.kodi_safe_nfo) if wants_nfo else None
        wants_thumbnail = (
            effective_thumbnail_mode(profile) in (ThumbnailMode.SIDECAR, ThumbnailMode.EMBED_AND_SIDECAR)
            and "thumbnail" not in kinds
        )
        thumbnail = select_thumbnail(episode) if wants_thumbnail else None
    finally:
        session.rollback()
        session.close()

    written: list[tuple[str, str, Path]] = []
    if nfo is not None:
        path = media_path.with_name(media_path.stem + ".nfo")
        if _write_new_file(path, nfo):
            written.append(("nfo", "nfo", path))
    fetched = (
        _own_thumbnail(thumbnail) if isinstance(thumbnail, Path)
        else _fetch_thumbnail(thumbnail) if thumbnail else None
    )
    if fetched is not None:
        extension, content = fetched
        path = media_path.with_name(f"{media_path.stem}.{extension}")
        if _write_new_file(path, content):
            written.append(("artwork", "thumbnail", path))
    if not written:
        return 0
    identities = [inspect_artifact(path) for _, _, path in written]

    def record(session: Session) -> int:
        download = session.get(EpisodeMediaDownload, download_id)
        if download is None:
            return 0
        for (asset_key, kind, path), identity in zip(written, identities):
            download.assets.append(MediaDownloadAsset(
                asset_key=asset_key, kind=kind, path=str(path), suffix=path.name[len(media_path.stem):],
                size_bytes=identity.size_bytes, fingerprint=identity.fingerprint,
            ))
            if kind == "nfo":
                download.nfo_fingerprint = nfo_fingerprint(nfo)
        return len(written)

    return run_write_transaction(record)


def _own_thumbnail(path: Path) -> tuple[str, bytes] | None:
    """A frame VODLoft took from the video, which it keeps as a JPEG."""
    try:
        return "jpg", path.read_bytes()
    except OSError as exc:  # A missing thumbnail never fails the move.
        logger.warning("Could not read the thumbnail %s: %s", path, exc)
        return None


def _fetch_thumbnail(url: str) -> tuple[str, bytes] | None:
    from downloader.http import http_get

    try:
        with http_get(url, retries=1) as response:
            content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            extension = _THUMBNAIL_EXTENSIONS.get(content_type)
            if extension is None:
                logger.warning("Not adding a thumbnail from %s: unexpected type %r", url, content_type)
                return None
            content = response.read()
    except Exception as exc:  # A missing thumbnail never fails the move.
        logger.warning("Could not fetch the thumbnail %s: %s", url, exc)
        return None
    if not content or len(content) > _MAX_THUMBNAIL_BYTES:
        return None
    return extension, content


def _write_new_file(path: Path, content: bytes) -> bool:
    """Write ``content`` to ``path`` unless something is already there."""
    try:
        with path.open("xb") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
    except FileExistsError:
        return False
    except OSError as exc:
        logger.warning("Could not write %s: %s", path, exc)
        path.unlink(missing_ok=True)
        return False
    return True


def _progress(progress, value: int, message: str) -> None:
    if progress is not None:
        from task_manager.tasks.helpers.progress import update_progress

        update_progress(progress, value, message)
