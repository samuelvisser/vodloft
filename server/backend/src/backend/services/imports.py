"""Imports from other programs: preview a plan, apply it, and remember what it wrote.

An importer (``importer``) reads the other program's upload and describes it as
an ``ImportPlan``; this module decides what that becomes in VODLoft. Profiles
and Collections already linked by an earlier run are updated, a Collection
already in the Library is linked instead of added twice, and everything else is
created. Download Profiles come last, and stay off unless the person chose to
switch them on. Files are adopted where they are once their Collection's
episodes are indexed (``ImportStep``), so nothing is downloaded that is already
on disk.

The ledger (``ImportLink``) keeps a hash of each field as the import wrote it.
On a repeat run a field the person changed in VODLoft is kept, one only the
other program changed is updated, and a setting the import couldn't map before
is mapped once this VODLoft can.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.services.local_media_profile_sites import known_site_keys
from backend.services.site_settings import download_profile_defaults, local_media_profile_defaults
from backend.services.sites import CollectionAlreadyAddedError, collection_site, site_record
from backend.services.seasons import collection_indexed

import importer.pinchflat  # noqa: F401  (registers the importer)
import importer.wireloft  # noqa: F401  (registers the importer)
import importer.ytdl_sub  # noqa: F401  (registers the importer)
from config import get_settings
from config.settings.submodels import FilenameRestrictionMode
from importer.contract import CollectionPlan, FilePlan, Importer, ImportPlan, ImportWarning, ProfilePlan, SettingPlan
from importer.profile_merge import merge_profiles
from importer.paths import DEFAULT_PATH_MAP, PathMap, detect_path_map, map_path, path_map_candidates
from importer.registry import all_importers as _all_importers, get_importer as _registered_importer
from sources.ytdlp_options import check_ytdlp_options

from backend.db.core import get_session, run_write_transaction
from backend.db.models import (
    Collection, CollectionLocalMediaProfile, Creator, DownloadProfile, Episode, ExistingFileScan, ImportLink, ImportRun,
    ImportStep, LocalMediaProfileBase, MediaDownloadBase, NotificationEvent, VideoLocalMediaProfile,
)
from backend.db.models.media_download import EpisodeMediaDownload
from backend.services.adoption import AdoptionError, FoundFile, adopt, download_root, find_file, real_path
from backend.services.download_ownership import check_adopted
from backend.services.episode_filters import set_profile_filters
from backend.services.import_filters import filters_from_plan
from backend.services.local_media_profile_changes import (
    create_collection_local_media_profile, create_video_local_media_profile, update_collection_local_media_profile,
)
from backend.services.source_options import ytdlp_call_options
from backend.services.local_media_profile_inputs import (
    CollectionLocalMediaProfileInput, VideoLocalMediaProfileInput, NewCollectionLocalMediaProfile,
)
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.utils.custom_index import (
    INDEX_ASSIGNMENT_PREFIX, get_indexing_value_definitions, remove_episode_index_assignments,
    set_episode_index_assignment,
)
from backend.utils.custom_metadata import CUSTOM_METADATA_DB_PREFIX, custom_metadata_storage_key, get_custom_metadata
from backend.utils.name_length import tracking_output_names
from backend.utils.output_template import (
    COLLECTION_OUTPUT_TEMPLATE_FIELDS, COLLECTION_OUTPUT_TEMPLATE_METADATA_SCOPES, _date_substitutions,
    _sanitize_rendered_path, prepare_output_template, rendering_with_filename_mode, replace_output_extension,
)
from task_manager.events.transactional import queue_event
from task_manager.scheduler.requester import current_requester

from .import_uploads import remove_secrets, uploaded_at, work_location

logger = logging.getLogger(__name__)

RUNNING, WAITING, FINISHED, FAILED = "running", "waiting", "finished", "failed"
STOPPED = "The import stopped before it finished"
CANCELLED = "Cancelled"
STEP_WAITING, STEP_DONE, STEP_FAILED = "waiting", "done", "failed"
_SAMPLES = 40
_PROFILE_FIELDS = (
    "output_template", "preferred_format", "subtitle_mode", "thumbnail_mode", "metadata_mode",
    "collection_scope", "download_collection_assets", "indexing_values",
    "subtitle_languages", "subtitle_language_mode", "quality_goal", "video_codecs", "container", "audio_codec",
    "audio_language", "audio_format", "show_nfo", "kodi_safe_nfo", "save_info_json", "episode_nfo",
    "file_date_from_publish_date",
    "episode_title_template", "episode_description_template",
)
_DOWNLOAD_PROFILE_FIELDS = ("delete_older_episodes",)
_SITE_CHOICE_FIELDS = ("auto_subtitles", "sponsorblock_enabled", "sponsorblock_segments", "keep_chapters", "cut_chapters")
"""What the other program had per Download Profile, which VODLoft keeps on the Local Media Profile per Site."""
_OPTIONAL_DOWNLOAD_PROFILE_FIELDS = ("upgrade_check", "upgrade_after_days", "upgrade_repeat")
"""Download Profile fields an importer only sends when the other program had the setting."""
_COLLECTION_FIELDS = ("cookies_mode", "check_frequency", "check_cron", "genre", "content_rating")
_DEFAULT_SETTINGS = frozenset({
    "downloads.filename_restriction_mode", "ytdlp.youtube_api_key",
    "settings.download_settings.speed_limit_mode", "settings.download_settings.speed_limit_mbps",
})


class ImportServiceError(ValueError):
    """The import can't run as asked."""


def get_importer(key: str) -> Importer:
    try:
        return _registered_importer(key)
    except KeyError as exc:
        raise ImportServiceError(f"VODLoft has no importer called {key}") from exc


def _offered(s: Session, candidate: Importer) -> bool:
    """An importer for a program made for one Site, such as WireLoft for The Daily Wire, is offered only while that
    Site is added to VODLoft."""
    return candidate.site_key is None or candidate.site_key in known_site_keys(s)


def offered_importers(s: Session) -> tuple[Importer, ...]:
    """The importers a person can start an import from."""
    return tuple(candidate for candidate in _all_importers() if _offered(s, candidate))


def get_offered_importer(s: Session, key: str) -> Importer:
    """An importer a person can start an import from; one that is not offered is as unknown as a missing one."""
    candidate = get_importer(key)
    if not _offered(s, candidate):
        raise ImportServiceError(f"VODLoft has no importer called {key}")
    return candidate


@dataclass(frozen=True)
class ImportOptions:
    """What the person chose in the preview."""

    path_map: PathMap | None = None
    """None finds it from sample files."""
    collections: tuple[str, ...] | None = None
    """The external ids of the Collections to import; None imports all of them."""
    settings: tuple[str, ...] | None = None
    """The settings to apply; None applies the recommended ones."""
    enable_download_profiles: bool = False
    """Switch on the Download Profiles of the sources that were on in the other program."""
    match_existing_files: bool = False
    """After the files are adopted, look for the Collection's other files on disk (Match existing files)."""
    rename_existing_files: bool = False
    """Rename the adopted files to the paths the VODLoft templates give them; after the matches when matching."""
    merge_profiles: bool | None = None
    """Merge profiles that name files the same way apart from a folder or name; None decides by the last run."""
    templates: Mapping[str, str] = field(default_factory=dict)
    """Output templates the person edited, by profile external id."""
    feed_base_url: str | None = None
    """VODLoft's own address, from the request that started the run: imported feeds get their URL on it."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "path_map": list(self.path_map) if self.path_map else None,
            "collections": list(self.collections) if self.collections is not None else None,
            "settings": list(self.settings) if self.settings is not None else None,
            "enable_download_profiles": self.enable_download_profiles,
            "match_existing_files": self.match_existing_files,
            "rename_existing_files": self.rename_existing_files,
            "merge_profiles": self.merge_profiles,
            "templates": dict(self.templates),
            "feed_base_url": self.feed_base_url,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ImportOptions":
        path_map = data.get("path_map")
        collections = data.get("collections")
        settings = data.get("settings")
        return cls(
            path_map=(str(path_map[0]), str(path_map[1])) if path_map else None,
            collections=tuple(collections) if collections is not None else None,
            settings=tuple(settings) if settings is not None else None,
            enable_download_profiles=bool(data.get("enable_download_profiles")),
            match_existing_files=bool(data.get("match_existing_files")),
            rename_existing_files=bool(data.get("rename_existing_files")),
            # A run from before merging existed made one profile per variant; later runs keep that.
            merge_profiles=bool(data.get("merge_profiles", False)) if data else None,
            templates=dict(data.get("templates") or {}),
            feed_base_url=data.get("feed_base_url"),
        )


@dataclass(frozen=True)
class LoadedPlan:
    plan: ImportPlan
    path_map: PathMap
    sampled: int
    found: int


# ---------- Reading the upload ----------

def _exists(virtual: str) -> bool:
    try:
        return real_path(virtual).is_file()
    except (AdoptionError, OSError):
        return False


def _vodloft_folders(depth: int = 2, limit: int = 400) -> list[str]:
    root = download_root()
    found: list[str] = []
    frontier = [root]
    for _level in range(depth):
        next_frontier: list[Path] = []
        for folder in frontier:
            try:
                children = sorted(child for child in folder.iterdir() if child.is_dir() and not child.name.startswith("."))
            except OSError:
                continue
            for child in children:
                found.append("/downloads/" + child.relative_to(root).as_posix())
                next_frontier.append(child)
                if len(found) >= limit:
                    return found
        frontier = next_frontier
    return found


def _samples(paths: Sequence[str]) -> list[str]:
    if len(paths) <= _SAMPLES:
        return list(paths)
    step = len(paths) / _SAMPLES
    return [paths[int(index * step)] for index in range(_SAMPLES)]


def _with_checked_options(plan: ImportPlan) -> ImportPlan:
    """Keep the yt-dlp options an importer could not map that pass VODLoft's check, and report the others."""
    collections = []
    for collection in plan.collections:
        text = collection.settings.get("ytdlp_options")
        if not isinstance(text, str):
            collections.append(collection)
            continue
        kept: list[str] = []
        warnings = list(collection.warnings)
        refused = {line.line: line for line in check_ytdlp_options(text) if line.status != "valid"}
        for number, line in enumerate(text.splitlines(), start=1):
            if number in refused:
                warnings.append(ImportWarning("yt-dlp options", f"{line.strip()}: {refused[number].message}"))
            else:
                kept.append(line)
        settings = {**collection.settings, "ytdlp_options": "\n".join(kept)}
        if not kept:
            del settings["ytdlp_options"]
        else:
            warnings.append(ImportWarning(
                "yt-dlp options",
                f"{len(kept)} option line(s) VODLoft has no setting for are kept as this Collection's own yt-dlp options",
                "close",
            ))
        collections.append(replace(collection, settings=settings, warnings=tuple(warnings)))
    return replace(plan, collections=tuple(collections))


def _with_templates(plan: ImportPlan, templates: Mapping[str, str]) -> ImportPlan:
    if not templates:
        return plan
    profiles = tuple(
        replace(profile, output_template=templates[profile.external_id], support="close",
                report=(*profile.report, "The template was edited before the import"))
        if profile.external_id in templates else profile
        for profile in plan.profiles
    )
    return replace(plan, profiles=profiles)


def load_plan(importer: Importer, options: ImportOptions) -> LoadedPlan:
    """The importer's plan for the upload, with its files mapped to the folders VODLoft sees."""
    with work_location(importer, DEFAULT_PATH_MAP) as location:
        plan = importer.read(location)
    original = [file.path for file in plan.files if file.kind == "file" and file.path] + [
        str(record.values["original_path"]) for record in plan.records
        if record.kind == "download" and record.values.get("original_path")
        and record.values.get("artifact_status") == MediaDownloadArtifactStatus.AVAILABLE.value
    ]
    samples = _samples([*original, *plan.probes])
    if options.path_map is not None:
        chosen = options.path_map
    else:
        candidates = path_map_candidates(samples, _vodloft_folders(), root=plan.download_folder)
        chosen, _found = detect_path_map(samples, _exists, candidates)
    if chosen != DEFAULT_PATH_MAP:
        with work_location(importer, chosen) as location:
            plan = importer.read(location)
    found = sum(1 for sample in samples if (mapped := map_path(sample, chosen)) and _exists(mapped))
    if options.merge_profiles and not plan.records:
        plan = merge_profiles(plan, selected=set(options.collections) if options.collections is not None else None)
    return LoadedPlan(_with_templates(_with_checked_options(plan), options.templates), chosen, len(samples), found)


def with_merge_default(session: Session, importer: Importer, options: ImportOptions) -> ImportOptions:
    """Merge profiles on a first import; a later one does what the last run did, so no profile is merged or split."""
    if options.merge_profiles is not None:
        return options
    last = session.scalar(select(ImportRun).where(ImportRun.importer == importer.key, ImportRun.status != FAILED)
                          .order_by(ImportRun.id.desc()).limit(1))
    merge = True if last is None else ImportOptions.from_dict(last.options or {}).merge_profiles
    return replace(options, merge_profiles=bool(merge))


# ---------- Ledger ----------

def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _links(session: Session, importer: str) -> dict[tuple[str, str], ImportLink]:
    return {
        (link.kind, link.external_id): link
        for link in session.scalars(select(ImportLink).where(ImportLink.importer == importer))
    }


@dataclass
class _Changes:
    """What a repeat run did to one VODLoft row, field by field."""

    updated: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    newly_mapped: list[str] = field(default_factory=list)


def _merge_fields(
    current: Mapping[str, object], wanted: Mapping[str, object], link: ImportLink | None,
    unsupported: Iterable[str],
) -> tuple[dict[str, object], dict[str, str], _Changes]:
    """The values to write, the hashes to remember, and what changed.

    Without a link everything is new. With one, a field whose current value no
    longer has the hash the import wrote was changed in VODLoft and is kept.
    """
    changes = _Changes()
    write: dict[str, object] = {}
    hashes: dict[str, str] = dict(link.written) if link is not None else {}
    for name, value in wanted.items():
        if link is None:
            write[name] = value
            hashes[name] = _hash(value)
            continue
        last = link.written.get(name)
        if last is not None and _hash(current.get(name)) != last:
            if _hash(current.get(name)) != _hash(value):
                changes.kept.append(name)
            else:
                hashes[name] = _hash(value)
            continue
        if _hash(current.get(name)) != _hash(value):
            write[name] = value
            changes.updated.append(name)
        hashes[name] = _hash(value)
    if link is not None:
        now = set(unsupported)
        changes.newly_mapped = sorted(set(link.unsupported) - now)
    return write, hashes, changes


def _unsupported(warnings: Iterable[ImportWarning]) -> list[str]:
    return sorted({warning.subject for warning in warnings if warning.support == "unsupported"})


def _remember(
    session: Session, links: dict[tuple[str, str], ImportLink], importer: str, kind: str, external_id: str,
    entity_id: int, hashes: dict[str, str], unsupported: list[str], run_id: int | None,
) -> ImportLink:
    link = links.get((kind, external_id))
    if link is None:
        link = ImportLink(importer=importer, kind=kind, external_id=external_id, written={}, unsupported=[])
        session.add(link)
        links[(kind, external_id)] = link
    link.entity_id, link.written, link.unsupported, link.run_id = entity_id, hashes, unsupported, run_id
    return link


# ---------- What each plan part becomes ----------

def _profile_values(profile: CollectionLocalMediaProfile) -> dict[str, object]:
    return {
        "output_template": profile.output_template,
        "preferred_format": profile.preferred_format,
        "subtitle_mode": profile.subtitle_mode,
        "thumbnail_mode": profile.thumbnail_mode,
        "metadata_mode": profile.metadata_mode,
        "collection_scope": profile.collection_scope,
        "download_collection_assets": profile.download_collection_assets,
        "subtitle_languages": list(profile.subtitle_languages),
        "subtitle_language_mode": profile.subtitle_language_mode,
        "quality_goal": profile.quality_goal,
        "video_codecs": [dict(choice) for choice in profile.video_codecs],
        "container": profile.container,
        "audio_codec": profile.audio_codec,
        "audio_language": profile.audio_language,
        "audio_format": profile.audio_format,
        "show_nfo": profile.show_nfo,
        "kodi_safe_nfo": profile.kodi_safe_nfo,
        "indexing_values": [
            {"key": item.key, "name": item.name, "keep_numbers": item.keep_numbers}
            for item in get_indexing_value_definitions(profile)
        ],
    }


def _profile_wanted(plan: ProfilePlan) -> dict[str, object]:
    wanted = {name: plan.settings[name] for name in _PROFILE_FIELDS if name in plan.settings}
    wanted["output_template"] = plan.output_template
    wanted["indexing_values"] = [
        {"key": index.key, "name": index.name, "keep_numbers": index.keep_numbers} for index in plan.custom_indexes
    ]
    return wanted


def _download_profile_values(profile: DownloadProfile) -> dict[str, object]:
    return {name: getattr(profile, name) for name in (*_DOWNLOAD_PROFILE_FIELDS, *_OPTIONAL_DOWNLOAD_PROFILE_FIELDS)}


def _download_profile_wanted(plan: CollectionPlan) -> dict[str, object]:
    fields = plan.download_profile or {}
    return {
        **{name: fields.get(name) for name in _DOWNLOAD_PROFILE_FIELDS},
        **{name: fields[name] for name in _OPTIONAL_DOWNLOAD_PROFILE_FIELDS if name in fields},
    }


def _normalise_url(url: str) -> str:
    try:
        from sources import sources_for

        url = next((source.collection_link(url) for source in sources_for(url)), url)
    except Exception:  # noqa: BLE001  (a link no Source can read is compared as written)
        pass
    return url.strip().rstrip("/").lower().removeprefix("https://").removeprefix("http://").removeprefix("www.")


def _library_collections(session: Session) -> dict[str, Collection]:
    return {
        _normalise_url(collection.sharing_url): collection
        for collection in session.scalars(select(Collection).where(Collection.sharing_url.is_not(None)))
    }


def _matching_profile(session: Session, plan: ProfilePlan) -> CollectionLocalMediaProfile | None:
    """A VODLoft profile that names files the same way and keeps them the same way, such as in the same audio
    format, to use instead of a copy."""
    if plan.output_template is None:
        return None
    wanted = {name: value for name, value in _profile_wanted(plan).items() if value is not None}
    candidates = session.scalars(select(CollectionLocalMediaProfile).where(
        CollectionLocalMediaProfile.type == plan.settings.get("type", "collection"),
        CollectionLocalMediaProfile.output_template == plan.output_template,
        CollectionLocalMediaProfile.preferred_format == plan.settings.get("preferred_format"),
    ).order_by(CollectionLocalMediaProfile.id))
    return next((
        profile for profile in candidates
        if all(values.get(name, value) == value for values in (_profile_values(profile),) for name, value in wanted.items())
    ), None)


def _published(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class PathDifference:
    path: str
    rendered: str


@dataclass(frozen=True)
class PathProof:
    """How many of a profile's files the converted template renders at their real path."""

    identical: int
    total: int
    differences: list[PathDifference]
    error: str | None = None


def path_proof(
    profile: ProfilePlan, files: Sequence[FilePlan], titles: Mapping[str, str], mode: FilenameRestrictionMode,
    authors: Mapping[str, str] | None = None, fields: Mapping[str, Mapping[str, str]] | None = None,
) -> PathProof:
    """How many of the files' real paths the converted template renders exactly, and every one it doesn't."""
    adopted = [file for file in files if file.kind == "file" and file.path]
    if profile.output_template is None or not adopted:
        return PathProof(0, len(adopted), [])
    try:
        prepared = prepare_output_template(
            profile.output_template, allowed_fields=COLLECTION_OUTPUT_TEMPLATE_FIELDS,
            allowed_metadata_scopes=COLLECTION_OUTPUT_TEMPLATE_METADATA_SCOPES,
        )
    except ValueError as exc:
        return PathProof(0, len(adopted), [], str(exc))
    identical = 0
    differences: list[PathDifference] = []
    for file in adopted:
        published = _published(file.published)
        values: dict[str, object] = {
            "title": file.title or "", "episode_title": file.title or "", "episode_site_id": file.media_site_id,
            "collection_title": titles.get(file.collection_external_id, ""), "collection_author": (authors or {}).get(file.collection_external_id, ""),
            "episode_published_date": published.strftime("%Y-%m-%d") if published else "",
            # VODLoft learns the uploader when it indexes; without the saved metadata the check can't know it.
            "episode_uploader": _UPLOADER,
            **_date_substitutions(published),
            **{f"meta_collection_{key}": value
               for key, value in (fields or {}).get(file.collection_external_id, {}).items()},
            **file.episode_values,
        }
        extension = PurePosixPath(file.path).suffix.removeprefix(".")
        try:
            with rendering_with_filename_mode(mode), tracking_output_names():
                rendered = prepared.render(
                    values, custom_index_resolver=lambda key, _group=(), file=file: file.custom_index_values.get(key, 1),
                )
                rendered = _sanitize_rendered_path(replace_output_extension(rendered, extension), mode=mode, extension=extension)
        except ValueError as exc:
            rendered = f"(could not render: {exc})"
        rendered = rendered.replace(_UPLOADER, "(uploader)")
        if rendered == file.path:
            identical += 1
        else:
            differences.append(PathDifference(file.path, rendered))
    return PathProof(identical, len(adopted), differences)


# Stands in for an uploader the upload has no metadata for; shown as "(uploader)".
_UPLOADER = "Vodloftuploaderunknown"


def _filename_mode(plan: ImportPlan) -> FilenameRestrictionMode:
    setting = next((item for item in plan.settings if item.key == "downloads.filename_restriction_mode"), None)
    try:
        return FilenameRestrictionMode(setting.value) if setting else FilenameRestrictionMode(
            get_settings().download_settings.filename_restriction_mode,
        )
    except ValueError:
        return FilenameRestrictionMode.WINDOWS


def _selected_collections(plan: ImportPlan, options: ImportOptions) -> list[CollectionPlan]:
    if options.collections is None:
        return list(plan.collections)
    chosen = set(options.collections)
    return [collection for collection in plan.collections if collection.external_id in chosen]


def _selected_settings(plan: ImportPlan, options: ImportOptions) -> set[str]:
    supported = {item.key for item in plan.settings if item.support != "unsupported"}
    if options.settings is None:
        return supported & _DEFAULT_SETTINGS
    return supported & set(options.settings)


def _warning(warning: ImportWarning) -> dict[str, str]:
    return {"subject": warning.subject, "message": warning.message, "support": warning.support}


# ---------- Preview ----------

@dataclass(frozen=True)
class CollectionPreview:
    """A Collection the import brings, and what VODLoft knows about it already."""

    plan: CollectionPlan
    profile_name: str | None
    becomes: Literal["new", "linked", "in_library"]
    collection_slug: str | None
    files: int
    files_on_disk: int
    files_adopted: int
    suppressed: int
    missing: int
    download_profile_on: bool
    custom_metadata: dict[str, str]


@dataclass(frozen=True)
class ProfilePreview:
    """A profile the import brings, and the VODLoft profile it becomes."""

    plan: ProfilePlan
    becomes: Literal["new", "linked", "reused"]
    local_media_profile_name: str | None
    path_proof: PathProof
    changes: _Changes | None


@dataclass(frozen=True)
class SettingPreview:
    plan: SettingPlan
    selected: bool

    @property
    def value(self) -> object:
        """Secrets are never shown."""
        return None if self.plan.secret else self.plan.value


@dataclass(frozen=True)
class PathMapPreview:
    source: str
    target: str
    sampled: int
    found: int


@dataclass(frozen=True)
class ImportCounts:
    collections: int
    files: int


@dataclass(frozen=True)
class ImportPreview:
    """Everything the import would do, for the person to check first."""

    importer: str
    version: str | None
    uploaded_at: datetime | None
    path_map: PathMapPreview
    collections: list[CollectionPreview]
    profiles: list[ProfilePreview]
    settings: list[SettingPreview]
    warnings: tuple[ImportWarning, ...]
    records: dict[str, Any] | None
    last_run: ImportRun | None
    merge_profiles: bool
    counts: ImportCounts


def last_run(session: Session, importer: Importer) -> ImportRun | None:
    return session.scalar(select(ImportRun).where(ImportRun.importer == importer.key)
                          .order_by(ImportRun.id.desc()).limit(1))


def preview(session: Session, importer: Importer, options: ImportOptions) -> ImportPreview:
    """Everything the import would do, for the person to check first. Writes nothing."""
    options = with_merge_default(session, importer, options)
    loaded = load_plan(importer, options)
    links = _links(session, importer.key)
    library = _library_collections(session)
    plan = _settle_field_keys(session, loaded.plan, links, library)
    files_by_collection: dict[str, list[FilePlan]] = defaultdict(list)
    for file in plan.files:
        files_by_collection[file.collection_external_id].append(file)
    titles = {collection.external_id: collection.title for collection in plan.collections}
    authors = {collection.external_id: str(collection.settings["author"])
               for collection in plan.collections if collection.settings.get("author")}
    fields = {collection.external_id: _custom_metadata(collection) for collection in plan.collections}
    profiles = {profile.external_id: profile for profile in plan.profiles}
    mode = _filename_mode(plan)

    collections = []
    for collection in plan.collections:
        files = files_by_collection.get(collection.external_id, [])
        kinds = Counter(file.kind for file in files)
        link = links.get(("collection", collection.external_id))
        linked = session.get(Collection, link.entity_id) if link and link.entity_id else None
        existing = linked or library.get(_normalise_url(collection.url))
        adopted = 0
        if existing is not None:
            adopted = session.scalar(select(func.count(MediaDownloadBase.id)).join(
                Episode, Episode.id == MediaDownloadBase.media_item_id,
            ).where(
                Episode.collection_id == existing.id,
                MediaDownloadBase.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
            )) or 0
        profile = profiles.get(collection.profile_external_id) if collection.profile_external_id else None
        collections.append(CollectionPreview(
            plan=collection,
            profile_name=profile.name if profile else None,
            becomes="linked" if linked else "in_library" if existing else "new",
            collection_slug=existing.slug if existing else None,
            files=kinds.get("file", 0),
            files_on_disk=sum(1 for file in files if file.kind == "file" and file.path and _exists(file.path)),
            files_adopted=adopted,
            suppressed=kinds.get("suppressed", 0),
            missing=kinds.get("missing", 0),
            download_profile_on=bool((collection.download_profile or {}).get("enable_profile")),
            custom_metadata=fields[collection.external_id],
        ))

    profile_files: dict[str, list[FilePlan]] = defaultdict(list)
    for collection in plan.collections:
        profile_files[collection.profile_external_id or ""].extend(files_by_collection.get(collection.external_id, []))
    profile_views = []
    for profile in plan.profiles:
        link = links.get(("profile", profile.external_id))
        linked = session.get(CollectionLocalMediaProfile, link.entity_id) if link and link.entity_id else None
        reused = None if linked else _matching_profile(session, profile)
        changes = None
        if linked is not None:
            _write, _hashes, changes = _merge_fields(
                _profile_values(linked), _profile_wanted(profile), link, _unsupported(profile.warnings),
            )
        profile_views.append(ProfilePreview(
            plan=profile,
            becomes="linked" if linked else "reused" if reused else "new",
            local_media_profile_name=(linked or reused).name if (linked or reused) else None,
            path_proof=path_proof(profile, profile_files.get(profile.external_id, []), titles, mode, authors, fields),
            changes=changes,
        ))

    selected = _selected_settings(plan, options)
    records = _record_summary(session, plan, links) if plan.records else None
    return ImportPreview(
        importer=importer.key,
        version=plan.version,
        uploaded_at=uploaded_at(importer),
        path_map=PathMapPreview(source=loaded.path_map[0], target=loaded.path_map[1],
                                sampled=loaded.sampled, found=loaded.found),
        collections=collections,
        profiles=profile_views,
        settings=[SettingPreview(plan=item, selected=item.key in selected) for item in plan.settings],
        warnings=plan.warnings,
        records=records,
        last_run=last_run(session, importer),
        merge_profiles=bool(options.merge_profiles),
        counts=ImportCounts(
            collections=len(records["collections"]) if records else len(plan.collections),
            files=sum(item["files"] for item in records["collections"]) if records
            else sum(1 for file in plan.files if file.kind == "file"),
        ),
    )


def _record_summary(session: Session, plan: ImportPlan, links) -> dict[str, Any]:
    from .import_records import record_summary

    return record_summary(session, plan, links)


# ---------- Running ----------

def _start_operation(session: Session, definition) -> None:
    """Record the operation and queue its task for when the session commits; recording it alone
    leaves it waiting until VODLoft restarts."""
    from task_manager.scheduler.operation_factory import create_operation
    from task_manager.scheduler.operations import queue_operation_target_dispatch

    operation = create_operation(session, definition)
    for target in operation.targets:
        queue_operation_target_dispatch(session, operation.id, target.slot_key)


def start_run(session: Session, importer: Importer, options: ImportOptions) -> ImportRun:
    """Record the run and queue the task that applies it."""
    from backend.operations.imports import ImportRunOperation

    for running in session.scalars(select(ImportRun).where(
        ImportRun.importer == importer.key, ImportRun.status == RUNNING,
    )):
        if _run_operation_ids(session, running.id):
            raise ImportServiceError("An import from this program is already running")
        # Its task is gone, as when VODLoft stopped while it ran: it will never finish.
        _fail(running, STOPPED)
    for waiting in session.scalars(select(ImportRun).where(
        ImportRun.importer == importer.key, ImportRun.status == WAITING,
    )):
        # One whose collections are all done or gone is finished.
        _finish_run_if_done(session, waiting.id)
    stamp = uploaded_at(importer)
    if stamp is None:
        raise ImportServiceError(f"Upload {importer.name}'s config folder first")
    options = with_merge_default(session, importer, options)
    run = ImportRun(importer=importer.key, status=RUNNING, options=options.to_dict(), uploaded_at=stamp,
                    report=[], counts={}, started_by_id=current_requester.get())
    session.add(run)
    session.flush()
    _start_operation(session, ImportRunOperation(run, importer_name=importer.name))
    return run


@dataclass
class _Report:
    entries: list[dict[str, Any]] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)

    def add(self, kind: str, subject: str, message: str, **extra: Any) -> None:
        self.entries.append({"kind": kind, "subject": subject, "message": message, **extra})


def _settings_path(key: str) -> tuple[str, str] | None:
    """``settings.<section>.<field>`` as the section and field of VODLoft's settings, when VODLoft has it."""
    from backend.api.models.settings import SettingsValues

    parts = key.split(".")
    if len(parts) != 3 or parts[0] != "settings":
        return None
    section = SettingsValues.model_fields.get(parts[1])
    model = section.annotation if section is not None else None
    if model is None or not hasattr(model, "model_fields") or parts[2] not in model.model_fields:
        return None
    return parts[1], parts[2]


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part.title() for part in rest)


def _apply_setting(key: str, value: object, session: Session | None = None) -> None:
    """Change one VODLoft setting the way the Settings screen does."""
    if key.startswith("settings."):
        from backend.api.endpoints.settings.service import save_ui_settings
        from backend.api.models.settings import SettingsAPIUpdate, SettingsValues

        path = _settings_path(key)
        if path is None:
            raise ImportServiceError(f"VODLoft has no setting {key.removeprefix('settings.')}")
        values = SettingsValues.from_app_settings(get_settings()).model_dump()
        values[path[0]][path[1]] = value
        save_ui_settings(SettingsAPIUpdate(
            values=SettingsValues.model_validate(values),
            changed_fields=[f"{_camel(path[0])}.{_camel(path[1])}"],
        ))
        return
    if key == "dailywire.sign_in":
        from sources import get_source

        get_source("dailywire").import_sign_in(dict(value))  # type: ignore[call-overload]
        return
    if key == "downloads.filename_restriction_mode":
        from backend.api.endpoints.settings.service import save_ui_settings
        from backend.api.models.settings import SettingsAPIUpdate, SettingsValues

        values = SettingsValues.from_app_settings(get_settings())
        values.download_settings.filename_restriction_mode = FilenameRestrictionMode(str(value))
        save_ui_settings(SettingsAPIUpdate(values=values, changed_fields=["downloadSettings.filenameRestrictionMode"]))
        return
    if key == "notifications.apprise" and session is not None:
        _import_apprise(session, str(value))
        return
    from sources import get_source

    source = get_source("ytdlp")
    if key == "ytdlp.youtube_api_key":
        source.save_api_key(str(value))
    elif key == "ytdlp.cookies" and session is not None:
        _import_cookies(session, Path(str(value)).read_bytes())
    else:
        raise ImportServiceError(f"VODLoft can't apply the setting {key}")


def _import_cookies(session: Session, content: bytes) -> None:
    """Sort the other program's cookies file into VODLoft's Sites, adding the Sites its domains tell."""
    from backend.services.site_cookies import add_sites, sites_for_cookies, sort_cookies

    add_sites(session, sites_for_cookies(session, content))
    session.flush()
    if not sort_cookies(session, content).sites:
        raise ImportServiceError("The cookies file has no cookies for a Site VODLoft knows")


IMPORTED_DESTINATION = "Pinchflat"


def _import_apprise(session: Session, urls: str) -> None:
    """Each Apprise URL as a destination, added to the default rules; one that is already there is left alone."""
    from backend.db.models import NotificationDestination, NotificationRule
    from backend.services.notifications.destinations import Kind, check_config, create_destination
    from backend.services.notifications.rules import restore_default_rules

    known = set(session.scalars(select(NotificationDestination.masked)))
    names = set(session.scalars(select(NotificationDestination.name)))
    added: list[int] = []
    for url in (part for part in re.split(r"[\s,]+", urls) if part):
        if check_config(Kind.APPRISE, {"url": url}).masked[:255] in known:
            continue
        name = next(
            candidate for number in range(1, 100)
            if (candidate := IMPORTED_DESTINATION if number == 1 else f"{IMPORTED_DESTINATION} {number}") not in names
        )
        names.add(name)
        added.append(create_destination(session, kind=Kind.APPRISE, name=name, config={"url": url}).id)
    if added:
        restore_default_rules(session)
        for rule in session.scalars(select(NotificationRule).where(
            NotificationRule.personal.is_(False), NotificationRule.default_key.is_not(None),
        )):
            rule.destination_ids = [*rule.destination_ids, *added]
        session.flush()


def _current_setting(key: str) -> object:
    path = _settings_path(key) if key.startswith("settings.") else None
    if path is not None:
        section = getattr(get_settings(), path[0], None)
        current = getattr(section, path[1], None)
        return getattr(current, "value", current)
    if key == "downloads.filename_restriction_mode":
        return str(get_settings().download_settings.filename_restriction_mode)
    return None


def _apply_settings(session: Session, plan: ImportPlan, options: ImportOptions, links, run: ImportRun, report: _Report) -> None:
    selected = _selected_settings(plan, options)
    for item in plan.settings:
        if item.support == "unsupported":
            report.add("not_supported", item.key, item.note or "Not imported yet")
            continue
        if item.key not in selected:
            continue
        link = links.get(("setting", item.key))
        current = {"value": _current_setting(item.key)}
        # A secret is never compared: it is applied when asked for, and not remembered.
        wanted = {"value": None if item.secret else item.value}
        write, hashes, changes = _merge_fields(current, wanted, link, ())
        if changes.kept:
            report.add("kept", item.key, "You changed this setting in VODLoft since the last import; it was kept")
            continue
        if not item.secret and not write:
            _remember(session, links, run.importer, "setting", item.key, 0, hashes, [], run.id)
            continue
        try:
            _apply_setting(item.key, item.value, session)
        except Exception as exc:  # noqa: BLE001  (a setting that fails is reported, the import goes on)
            report.add("failed", item.key, f"Could not apply: {exc}")
            continue
        _remember(session, links, run.importer, "setting", item.key, 0, hashes, [], run.id)
        report.add("setting", item.key, item.note or "Applied")
        report.counts["settings"] += 1


def _unique_name(session: Session, name: str) -> str:
    from backend.utils.helpers import slugify

    candidate, number = name, 1
    while session.scalar(select(CollectionLocalMediaProfile.id).where(
        CollectionLocalMediaProfile.slug == slugify(candidate),
    ).limit(1)) is not None:
        number += 1
        candidate = f"{name} ({number})"
    return candidate


def _upsert_profile(
    session: Session, plan: ProfilePlan, links, run: ImportRun, report: _Report, filename_mode: FilenameRestrictionMode,
) -> CollectionLocalMediaProfile | None:
    if plan.output_template is None:
        report.add("failed", plan.name, "The output template could not be converted; its sources were not imported",
                   warnings=[_warning(warning) for warning in plan.warnings])
        return None
    link = links.get(("profile", plan.external_id))
    existing = session.get(CollectionLocalMediaProfile, link.entity_id) if link and link.entity_id else None
    unsupported = _unsupported(plan.warnings)
    wanted = _profile_wanted(plan)
    try:
        if existing is None:
            reused = _matching_profile(session, plan)
            if reused is not None:
                write, hashes, _changes = _merge_fields(_profile_values(reused), wanted, None, unsupported)
                _remember(session, links, run.importer, "profile", plan.external_id, reused.id,
                          {name: _hash(value) for name, value in _profile_values(reused).items()}, unsupported, run.id)
                report.add("reused", plan.name, f"Uses the Local Media Profile {reused.name}, which names files the same way")
                return reused
            profile = create_collection_local_media_profile(session, NewCollectionLocalMediaProfile.model_validate({
                **{name: value for name, value in wanted.items() if value is not None},
                "name": _unique_name(session, plan.name),
                "type": plan.settings.get("type", "collection"),
                # The files were named in the other program's mode, as the path proof showed them.
                "filename_restriction_mode": filename_mode,
            }))
            _write, hashes, _changes = _merge_fields(_profile_values(profile), wanted, None, unsupported)
            _remember(session, links, run.importer, "profile", plan.external_id, profile.id, hashes, unsupported, run.id)
            report.add("created", plan.name, f"Local Media Profile {profile.name}", support=plan.support,
                       warnings=[_warning(warning) for warning in plan.warnings])
            report.counts["profiles_created"] += 1
            return profile
        write, hashes, changes = _merge_fields(_profile_values(existing), wanted, link, unsupported)
        if write:
            values = {**_profile_values(existing), **write}
            update_collection_local_media_profile(session, existing.slug, CollectionLocalMediaProfileInput.model_validate({
                **{name: value for name, value in values.items() if value is not None},
                "name": existing.name,
            }))
        _remember(session, links, run.importer, "profile", plan.external_id, existing.id, hashes, unsupported, run.id)
        _report_changes(report, existing.name, changes)
        return existing
    except ValueError as exc:
        # A ServiceError the profile service refused with, or the input's ValidationError.
        report.add("failed", plan.name, f"{exc}; its sources were not imported")
        return None


def _report_changes(report: _Report, subject: str, changes: _Changes) -> None:
    if changes.updated:
        report.add("updated", subject, "Updated: " + ", ".join(changes.updated))
        report.counts["updated"] += 1
    if changes.kept:
        report.add("kept", subject, "Kept your change: " + ", ".join(changes.kept))
    if changes.newly_mapped:
        report.add("newly_mapped", subject, "Now imported: " + ", ".join(changes.newly_mapped))


def _custom_metadata(plan: CollectionPlan) -> dict[str, str]:
    values = plan.settings.get("custom_metadata")
    return {str(key): str(value) for key, value in values.items()} if isinstance(values, Mapping) else {}


def _settle_field_keys(session: Session, plan: ImportPlan, links, library: Mapping[str, Collection]) -> ImportPlan:
    """Give a merged profile's field another key when a Collection already uses that key for something else.

    The import's own earlier value is not something else: the ledger knows it wrote it.
    """
    merged = [profile for profile in plan.profiles if profile.fields]
    if not merged:
        return plan
    existing: dict[str, Collection] = {}
    for collection in plan.collections:
        link = links.get(("collection", collection.external_id))
        found = session.get(Collection, link.entity_id) if link and link.entity_id else None
        found = found or library.get(_normalise_url(collection.url))
        if found is not None:
            existing[collection.external_id] = found
    renames: dict[str, dict[str, str]] = {}
    for profile in merged:
        members = [collection for collection in plan.collections if collection.profile_external_id == profile.external_id]
        taken = {key for collection in members if collection.external_id in existing
                 for key in get_custom_metadata(existing[collection.external_id])}
        for key in profile.fields:
            def clashes(candidate: str) -> bool:
                for collection in members:
                    found = existing.get(collection.external_id)
                    if found is None:
                        continue
                    current = get_custom_metadata(found).get(candidate)
                    link = links.get(("collection", collection.external_id))
                    ours = link is not None and custom_metadata_storage_key(candidate) in (link.written or {})
                    if current is not None and not ours and current != _custom_metadata(collection).get(key):
                        return True
                return False
            chosen, number = key, 1
            while clashes(chosen) or (chosen != key and chosen in taken):
                number += 1
                chosen = f"{key}_{number}"
            if chosen != key:
                renames.setdefault(profile.external_id, {})[key] = chosen
    if not renames:
        return plan

    def renamed_template(template: str | None, names: Mapping[str, str]) -> str | None:
        if template is None:
            return None
        for old, new in names.items():
            template = re.sub(rf"\bmeta_collection_{re.escape(old)}\b", f"meta_collection_{new}", template)
        return template

    profiles = tuple(
        replace(profile, output_template=renamed_template(profile.output_template, renames[profile.external_id]),
                fields=tuple(renames[profile.external_id].get(key, key) for key in profile.fields))
        if profile.external_id in renames else profile
        for profile in plan.profiles
    )
    collections = []
    for collection in plan.collections:
        names = renames.get(collection.profile_external_id or "")
        if not names:
            collections.append(collection)
            continue
        values = {names.get(key, key): value for key, value in _custom_metadata(collection).items()}
        collections.append(replace(collection, settings={**collection.settings, "custom_metadata": values}))
    return replace(plan, profiles=profiles, collections=tuple(collections))


class _SiteLookups:
    """What an import looks up at a Site: a new Collection's details and the creator behind its link.

    A lookup takes seconds, so the import makes them before its write transaction, which every other write waits
    for. A lookup the transaction needs that was not made before, such as for a Collection removed meanwhile, is made
    when it is needed. A failed lookup fails again the same way, without asking the Site twice.
    """

    def __init__(self) -> None:
        self._collections: dict[str, object] = {}
        self._creators: dict[tuple[str, str], object] = {}

    def collection_details(self, source, url: str):
        if url not in self._collections:
            self._collections[url] = _attempt(lambda: source.collection_details(url))
        return _found(self._collections[url])

    def creator_details(self, source, url: str):
        """The details of the creator behind ``url``, or None when it has none."""
        def look_up():
            ref = source.creator_of(url)
            return None if ref is None else source.creator_identity(ref)

        if (source.id, url) not in self._creators:
            self._creators[(source.id, url)] = _attempt(look_up)
        return _found(self._creators[(source.id, url)])


def _attempt(look_up):
    try:
        return look_up()
    except Exception as exc:  # noqa: BLE001  (kept, and raised where the transaction asks for it)
        return exc


def _found(result):
    if isinstance(result, Exception):
        raise result
    return result


def _look_up_before_writing(plan: ImportPlan, options: ImportOptions, importer_key: str) -> _SiteLookups:
    """Look up the Collections the run adds, and their creators, before its write transaction."""
    from sources import Feature, get_source

    lookups = _SiteLookups()
    with get_session() as session:
        links = _links(session, importer_key)
        linked = {key for key, link in links.items() if link.entity_id
                  and key[0] == "collection" and session.get(Collection, link.entity_id) is not None}
        library = set(_library_collections(session))
    source = get_source("ytdlp")
    grouped: set[str] = set()
    for collection_plan in _selected_collections(plan, options):
        if ("collection", collection_plan.external_id) in linked or _normalise_url(collection_plan.url) in library:
            continue
        url = collection_plan.url
        if not collection_plan.links_only:
            try:
                url = lookups.collection_details(source, collection_plan.url).url or url
            except Exception:  # noqa: BLE001  (the transaction reports it)
                continue
        # A group's later collections join the creator its first one found.
        if not source.has(Feature.CREATORS) or collection_plan.creator and collection_plan.creator in grouped:
            continue
        try:
            if lookups.creator_details(source, url) is not None and collection_plan.creator:
                grouped.add(collection_plan.creator)
        except Exception:  # noqa: BLE001  (a collection whose creator can't be looked up stays on its own)
            pass
    return lookups


def _create_collection(
    session: Session, plan: CollectionPlan, creators: dict[str, Creator], lookups: _SiteLookups,
) -> Collection:
    """A new yt-dlp Collection for the plan, looked up the way Add Collection does. ``creators`` are the creators this
    import has already put another collection of a group in, by the name the other program gives the group, such as
    an artist's."""
    from backend.services.collections import add_collection, index_new_collection
    from backend.types.collection_types import CollectionType, EpisodeIdentifier
    from backend.types.link_season_types import LinkSeasons, LooseVideos, RepeatVideos
    from backend.utils.helpers import generate_uuid, slugify
    from sources import get_source

    source = get_source("ytdlp")
    if plan.links_only:
        collection = _create_links_only_collection(session, plan)
        if plan.creator:
            _join_group(session, collection, plan, creators, lookups)
        return collection
    details = lookups.collection_details(source, plan.url)
    # Music is by the artist the other program names, whoever uploaded it.
    author = plan.artist or details.author_name or details.title
    collection = Collection(
        uuid=generate_uuid(), slug=details.slug, source_key=source.id, title=plan.title or details.title,
        description=details.description, sharing_url=details.url, list_type=details.list_type,
        membership_level="FREE", type=CollectionType(plan.settings.get("type", "series")).value,
        episode_identifier=EpisodeIdentifier(plan.settings.get("episode_identifier", "date_based")).value,
        author_name=author, author_slug=slugify(author) or details.slug,
        thumbnail_landscape_path=details.image_url, split_chapters=bool(plan.settings.get("split_chapters", False)),
    )
    if not plan.artist_page:
        # A channel keeps what the other program had: its playlists only where the plan names them, the channel's
        # season of what is in none of them, and a video in one season. A channel collection's own defaults would add
        # every playlist. An artist's page keeps those defaults: every album a season, the ones to come too.
        collection.link_seasons = LinkSeasons.OFF.value
        # Without playlists, a season per upload year; with them, the videos in none of them in one season.
        collection.loose_videos = LooseVideos.BY_YEAR.value
        collection.repeat_videos = RepeatVideos.ONE_SEASON.value
        # A link to one tab of a channel, such as its Videos, lists only that feed, as the other program did.
        feeds = plan.settings.get("feeds")
        collection.feeds = list(feeds) if isinstance(feeds, list) else None
    add_collection(session, collection)
    _add_link_seasons(session, collection, plan)
    if plan.creator:
        _join_group(session, collection, plan, creators, lookups)
    index_new_collection(session, collection)
    return collection


def _join_group(
    session: Session, collection: Collection, plan: CollectionPlan, creators: dict[str, Creator], lookups: _SiteLookups,
) -> None:
    """Group a new Collection with the other collections of its group, such as an artist's albums and music videos,
    or a subscription's links on another Site. It joins the creator the import already put another one of them in,
    also from another Site. Otherwise it joins the creator behind its link, the channel that made a playlist, or for a
    collection of only playlists, behind its first one; a creator the import adds there takes the group's name."""
    from backend.services.creators import can_join, join_creator, rename_creator

    if not can_join(collection):
        return
    creator = creators.get(plan.creator) if plan.creator else None
    if creator is not None:
        join_creator(session, collection, creator)
        return
    creator, made = _join_creator(session, collection, collection.sharing_url or plan.url, lookups)
    if creator is not None and made and plan.creator and creator.title != plan.creator:
        rename_creator(creator, plan.creator)


def _create_links_only_collection(session: Session, plan: CollectionPlan) -> Collection:
    """A Collection without a link of its own, which holds only what the plan's playlists have."""
    from backend.services.collections import add_links_only_collection, reindex_collection
    from backend.types.collection_types import CollectionType, EpisodeIdentifier

    collection = add_links_only_collection(
        session, title=plan.title, collection_type=CollectionType(plan.settings.get("type", "series")),
        episode_identifier=EpisodeIdentifier(plan.settings.get("episode_identifier", "date_based")),
    )
    collection.split_chapters = bool(plan.settings.get("split_chapters", False))
    if plan.artist:
        collection.author_name = plan.artist
    _add_link_seasons(session, collection, plan)
    reindex_collection(session, collection)
    return collection


def _join_creator(
    session: Session, collection: Collection, url: str, lookups: _SiteLookups,
) -> tuple[Creator | None, bool]:
    """Group a new Collection under the creator behind ``url``, as Add to creator does, when it has one. Returns the
    creator, and whether it was added to the library for it."""
    from backend.services.creators import account_of, join_creator, new_creator
    from sources import Feature, get_source

    source = get_source(collection.source_key)
    if not source.has(Feature.CREATORS):
        return None, False
    try:
        details = lookups.creator_details(source, url)
        if details is None:
            return None, False
        with session.begin_nested():
            account = account_of(session, source.id, details)
            creator = account.creator if account is not None else new_creator(session, source.id, details, added_by_id=None)
            join_creator(session, collection, creator)
        return creator, account is None
    except Exception as exc:  # noqa: BLE001  (a creator that can't be looked up leaves a plain collection)
        logger.info("Imported %s without its creator: %s", collection.title, exc)
        return None, False


def _add_link_seasons(session: Session, collection: Collection, plan: CollectionPlan) -> int:
    """Make the plan's playlists seasons of the Collection it does not have yet, each with the season the other
    program gave it, and keep the seasons in the other program's numbering. Returns how many it added."""
    from urllib.parse import parse_qs, urlsplit

    from backend.db.models import CollectionList
    from backend.services.seasons import create_season_record
    from backend.types.link_season_types import LinkSeasons, ListStatus, LooseVideos, OutsideVideos
    from backend.types.season_types import SeasonOrigin
    from backend.utils.helpers import slugify
    from sources import get_source

    if not plan.link_seasons:
        return 0
    session.flush()
    have = {playlist.ref for playlist in collection.lists}
    seasons = {season.season_number: season for season in collection.seasons}

    def season_of(number: int | None, title: str | None, origin: SeasonOrigin):
        """The season with the other program's number, made when the Collection has none yet."""
        if number is None:
            return None
        if number not in seasons:
            name = title or f"Season {number}"
            slug = slugify(name) or str(number)
            if any(existing.slug == slug for existing in seasons.values()):
                slug = f"{slug}-{number}"
            seasons[number] = create_season_record(
                session, collection_id=collection.id, index=max((x.index for x in seasons.values()), default=0) + 1,
                slug=slug, name=name, season_number=number, origin=origin,
            )
        return seasons[number]

    loose = plan.loose_season
    if loose is not None and not any(season.loose for season in seasons.values()):
        # The channel's videos in none of the playlists keep the season the other program had them in.
        if (season := season_of(loose.season_number, loose.title, SeasonOrigin.VODLOFT)) is not None:
            season.loose = True
    added = 0
    for position, wanted in enumerate(sorted(plan.link_seasons, key=lambda p: (p.season_number is None, p.season_number or 0))):
        # A playlist is known by its id, as its Site lists it; another link, such as one video, by the link itself.
        ref = next(iter(parse_qs(urlsplit(wanted.url).query).get("list") or []), None) or wanted.url
        if ref in have:
            continue
        site = get_source(collection.source_key).site_for(wanted.url)
        collection.lists.append(CollectionList(
            ref=ref, url=wanted.url, title=wanted.title or ref, site_position=position, enabled=True,
            # A collection without a link of its own lists no playlists: every link is one the user gave it, which
            # they see and can remove under their links.
            added_by_user=collection.sharing_url is None,
            status=ListStatus.KNOWN.value, season=season_of(wanted.season_number, wanted.title, SeasonOrigin.LIST),
            source_key=collection.source_key, site_key=site_record(session, site).key if site is not None else None,
        ))
        have.add(ref)
        added += 1
    if added:
        collection.keep_a_default_link()
        if collection.link_seasons == LinkSeasons.OFF.value:
            collection.link_seasons = LinkSeasons.ON.value
            if collection.loose_videos == LooseVideos.BY_YEAR.value:
                collection.loose_videos = LooseVideos.ONE_SEASON.value
        # The other program kept every video of these links, also another channel's.
        if collection.outside_videos != OutsideVideos.ONLY.value:
            collection.outside_videos = OutsideVideos.ADD.value
        # The other program's season numbers stay, as its files are named by them.
        collection.custom_season_order = True
    session.flush()
    return added


def _upsert_collection(
    session: Session, plan: CollectionPlan, library, links, run: ImportRun, report: _Report,
    creators: dict[str, Creator], lookups: _SiteLookups,
) -> tuple[Collection | None, bool]:
    """The Collection, and whether it was just created (and so is being indexed)."""
    link = links.get(("collection", plan.external_id))
    existing = session.get(Collection, link.entity_id) if link and link.entity_id else None
    created = False
    if existing is None:
        existing = library.get(_normalise_url(plan.url))
        if existing is not None:
            report.add("linked", plan.title, f"Already in the Library as {existing.title}; linked, not added twice")
            report.counts["collections_linked"] += 1
    if existing is None:
        try:
            with session.begin_nested():
                existing = _create_collection(session, plan, creators, lookups)
        except CollectionAlreadyAddedError as exc:
            # The same collection, through another Source or under another link.
            existing = exc.existing
            report.add("linked", plan.title, f"Already in the Library as {existing.title}; linked, not added twice")
            report.counts["collections_linked"] += 1
        except Exception as exc:  # noqa: BLE001  (one source that can't be looked up doesn't stop the rest)
            report.add("failed", plan.title, f"Could not add it: {exc}")
            return None, False
        else:
            created = True
            if existing.sharing_url is not None:
                library[_normalise_url(existing.sharing_url)] = existing
            report.add("created", plan.title, "Added to the Library", warnings=[_warning(warning) for warning in plan.warnings])
            report.counts["collections_created"] += 1
    if plan.creator and existing.creator is not None:
        # The group's other collections, such as an artist's music videos, join this creator.
        creators.setdefault(plan.creator, existing.creator)
    if plan.added_at is not None and (existing.created_at is None or plan.added_at < existing.created_at):
        # The Collection has been in your library since the other program added it.
        existing.created_at = plan.added_at
    options = plan.settings.get("ytdlp_options")
    if isinstance(options, str) and options and not existing.ytdlp_options:
        # Added once; after that, the Collection's yt-dlp options are yours to change.
        existing.ytdlp_options = options
    # Cookies and check frequency follow the other program until you change them in VODLoft.
    wanted = {name: plan.settings[name] for name in _COLLECTION_FIELDS if name in plan.settings}
    if wanted.get("check_frequency") is not None and "check_cron" not in wanted:
        wanted["check_cron"] = None
    current = {name: getattr(existing, name) for name in wanted}
    # A merged profile's fields, such as the folder its template reads, follow the same rule.
    for key, value in _custom_metadata(plan).items():
        storage = custom_metadata_storage_key(key)
        wanted[storage] = value
        current[storage] = existing.get_meta(storage)
    write, hashes, changes = _merge_fields(current, wanted, link if not created else None, ())
    for name, value in write.items():
        if name.startswith(CUSTOM_METADATA_DB_PREFIX):
            existing.set_meta(name, value)
        else:
            setattr(existing, name, value)
    if not created:
        _report_changes(report, plan.title, changes)
        if added := _add_link_seasons(session, existing, plan):
            from backend.operations.collections import CollectionIndexOperation
            from backend.services.link_seasons import section_list_names
            from task_manager.scheduler.operation_factory import create_operation

            names = section_list_names(existing)
            report.add("updated", plan.title, f"Updated: {added} {names.singular if added == 1 else names.plural} added as seasons")
            create_operation(session, CollectionIndexOperation(existing))
    if "check_frequency" in write or "check_cron" in write:
        session.flush()
        queue_event(session, "collection.updated", {"resource_id": existing.id, "id": existing.id, "slug": existing.slug})
    _remember(session, links, run.importer, "collection", plan.external_id, existing.id,
              {**(link.written if link else {}), **hashes}, _unsupported(plan.warnings), run.id)
    return existing, created


def _upsert_download_profile(
    session: Session, plan: CollectionPlan, collection: Collection, profile: CollectionLocalMediaProfile,
    links, run: ImportRun, report: _Report,
) -> DownloadProfile | None:
    if plan.download_profile is None:
        return None
    _keep_site_choices(profile, plan.download_profile)
    external_id = f"{plan.external_id}:{plan.profile_external_id}"
    link = links.get(("download_profile", external_id))
    existing = session.get(DownloadProfile, link.entity_id) if link and link.entity_id else None
    if existing is None:
        existing = session.scalar(select(DownloadProfile).where(
            DownloadProfile.collection_id == collection.id, DownloadProfile.local_media_profile_id == profile.id,
        ).limit(1))
        link = None if existing is None else link
    wanted = _download_profile_wanted(plan)
    unsupported = _unsupported(plan.warnings)
    if existing is None:
        # What the other program had, over what a new Download Profile on the Site starts with.
        existing = DownloadProfile(
            collection_id=collection.id, local_media_profile_id=profile.id, enable_profile=False,
            **{**download_profile_defaults(collection_site(collection)), "download_with_countdown": False,
               "redownload_final": False, **wanted},
        )
        set_profile_filters(existing, filters_from_plan(plan.download_profile, seasons=False))
        session.add(existing)
        session.flush()
        _write, hashes, _changes = _merge_fields(_download_profile_values(existing), wanted, None, unsupported)
        report.counts["download_profiles_created"] += 1
    else:
        write, hashes, changes = _merge_fields(_download_profile_values(existing), wanted, link, unsupported)
        for name, value in write.items():
            setattr(existing, name, value)
        if not existing.filters:
            # Filters are added once; after that, Which episodes is yours to change.
            set_profile_filters(existing, filters_from_plan(plan.download_profile, seasons=False))
        _report_changes(report, f"{collection.title} Download Profile", changes)
    _remember(session, links, run.importer, "download_profile", external_id, existing.id, hashes, unsupported, run.id)
    return existing


def _keep_site_choices(profile: CollectionLocalMediaProfile, fields: dict) -> None:
    """Keep what the other program had for auto-generated subtitles, SponsorBlock and chapters on the profile, unless the
    profile already downloads a collection: the first collection it gets decides."""
    had = {name: fields[name] for name in _SITE_CHOICE_FIELDS if fields.get(name) is not None}
    if not had or profile.download_profiles:
        return
    for name, value in had.items():
        setattr(profile, name, value)
    if "sponsorblock_segments" in had:
        segments = local_media_profile_defaults()["sponsorblock_segments"]
        profile.sponsorblock_segments = {**segments, **dict(had["sponsorblock_segments"])}


def _index_running(session: Session, collection_id: int) -> bool:
    from backend.services.existing_files import _index_running as running

    return running(session, collection_id)


def apply_run(run_id: int) -> dict[str, int]:
    """Apply a run's plan: settings, profiles, Collections, Download Profiles, then the files.

    The upload is read before the write transaction, which only applies what it found.
    """
    # The collections and creators it looks up are on yt-dlp's Sites.
    with ytdlp_call_options("ytdlp"):
        return _apply_run(run_id)


def _apply_run(run_id: int) -> dict[str, int]:
    from .import_records import RecordFiles

    with get_session() as session:
        run = session.get(ImportRun, run_id)
        if run is None:
            return {}
        importer = get_importer(run.importer)
        options = ImportOptions.from_dict(run.options or {})
    loaded = load_plan(importer, options)
    lookups = _look_up_before_writing(loaded.plan, options, importer.key)
    files = RecordFiles.read(loaded.plan)
    # Applying a setting writes the settings file, and a second run would report it as already there.
    counts, cookies_imported = run_write_transaction(
        lambda session: _apply_loaded_plan(session, run_id, options, loaded, lookups, files), reserve=True,
    )
    files.rename_markers()
    check_adopted(files.identities)
    if cookies_imported:
        remove_secrets(importer)
    _picture_links(run_id)
    return counts


def _picture_links(run_id: int) -> None:
    """Look up the picture of each link season the run gave a collection of links, which shows it in the Library
    and on media servers. The other program keeps none, and the lookups are slow, so they come after the run's
    write. A link that can't be looked up keeps no picture."""
    from sources import get_source

    from backend.db.models import CollectionList

    with get_session() as session:
        links = session.execute(
            select(CollectionList.id, CollectionList.url, CollectionList.source_key)
            .join(Collection, Collection.id == CollectionList.collection_id)
            .join(ImportStep, ImportStep.collection_id == Collection.id)
            .where(ImportStep.run_id == run_id, Collection.sharing_url.is_(None), CollectionList.image_path.is_(None))
        ).all()
    pictures: dict[int, str] = {}
    for link_id, url, source_key in links:
        try:
            image = get_source(source_key).collection_details(url).image_url
        except Exception as exc:  # noqa: BLE001  (a picture is not worth failing the import for)
            logger.info("No picture for the imported link %s: %s", url, exc)
            continue
        if image:
            pictures[link_id] = image
    if not pictures:
        return

    def store(session: Session) -> None:
        for link in session.scalars(select(CollectionList).where(CollectionList.id.in_(pictures))):
            link.image_path = link.image_path or pictures[link.id]

    run_write_transaction(store, concurrent=True)


def _apply_loaded_plan(
    session: Session, run_id: int, options: ImportOptions, loaded: LoadedPlan, lookups: _SiteLookups, files,
) -> tuple[dict[str, int], bool]:
    run = session.get(ImportRun, run_id)
    if run is None or run.status != RUNNING:
        # Cancelled while it waited for its turn to write.
        return {}, False
    importer = get_importer(run.importer)
    report = _Report()
    links = _links(session, importer.key)
    plan = _settle_field_keys(session, loaded.plan, links, _library_collections(session))
    run.version = plan.version
    for warning in plan.warnings:
        report.add("warning", warning.subject, warning.message)

    _apply_settings(session, plan, options, links, run, report)
    session.flush()
    if plan.records:
        _apply_record_plan(session, plan, options, links, run, report, files)

    selected = _selected_collections(plan, options)
    profile_plans = {profile.external_id: profile for profile in plan.profiles}
    needed = {collection.profile_external_id for collection in selected}
    profiles: dict[str, CollectionLocalMediaProfile | None] = {}
    for external_id in sorted(needed, key=lambda key: (key.count(":"), key)):
        if external_id in profile_plans:
            profile_plan = profile_plans[external_id]
            profiles[external_id] = _upsert_profile(session, profile_plan, links, run, report, _filename_mode(plan))
            if profile_plan.merged_from:
                report.add("merged", profile_plan.name, profile_plan.report[-1])
            elif profile_plan.kept_separate:
                report.add("kept_separate", profile_plan.name,
                           f"Not kept on {profile_plan.base_name}: {profile_plan.kept_separate}")
    session.flush()

    files_by_collection: dict[str, list[FilePlan]] = defaultdict(list)
    for file in plan.files:
        files_by_collection[file.collection_external_id].append(file)
    library = _library_collections(session)
    steps: list[ImportStep] = []
    # The creators of the groups the import made, by the name the other program gives the group, such as an artist's.
    creators: dict[str, Creator] = {}
    for collection_plan in selected:
        profile = profiles.get(collection_plan.profile_external_id or "")
        if profile is None:
            continue
        collection, created = _upsert_collection(
            session, collection_plan, library, links, run, report, creators, lookups,
        )
        if collection is None:
            continue
        download_profile = _upsert_download_profile(session, collection_plan, collection, profile, links, run, report)
        wanted_on = bool((collection_plan.download_profile or {}).get("enable_profile"))
        enable = bool(options.enable_download_profiles and wanted_on)
        if download_profile is not None and download_profile.enable_profile:
            # Already on (by the person, or an earlier run): hold it until the files are adopted.
            enable = wanted_on = True
            download_profile.enable_profile = False
        if download_profile is not None and wanted_on:
            run.download_profiles_on = sorted({*run.download_profiles_on, download_profile.id})
        step = ImportStep(
            run_id=run.id, collection_id=collection.id, local_media_profile_id=profile.id,
            download_profile_id=download_profile.id if download_profile else None,
            enable_download_profile=enable, status=STEP_WAITING,
            files=[asdict(file) for file in files_by_collection.get(collection_plan.external_id, [])],
            result={},
        )
        session.add(step)
        steps.append(step)
        session.flush()
        if not created:
            known = set(session.scalars(select(Episode.video_slug).where(Episode.collection_id == collection.id)))
            missing = {file["media_site_id"] for file in step.files} - known
            if missing and not _index_running(session, collection.id):
                from backend.operations.collections import CollectionSyncOperation

                _start_operation(session, CollectionSyncOperation(collection))
            elif not missing and not _index_running(session, collection.id):
                _queue_step(session, step)
    run.report = report.entries
    run.counts = dict(report.counts)
    run.status = WAITING if steps else FINISHED
    if not steps:
        run.finished_at = datetime.now(timezone.utc)
    return dict(report.counts), any(item.key == "ytdlp.cookies" for item in plan.settings)


def _upsert_movie_profile(session: Session, plan: ProfilePlan, links, run: ImportRun, report: _Report) -> LocalMediaProfileBase | None:
    """A movie profile becomes a Video Local Media Profile: one that names files the same way is used instead of a
    copy."""
    link = links.get(("profile", plan.external_id))
    existing = session.get(VideoLocalMediaProfile, link.entity_id) if link and link.entity_id else None
    if existing is not None:
        return existing
    reused = session.scalar(select(VideoLocalMediaProfile).where(
        VideoLocalMediaProfile.output_template == plan.output_template,
        VideoLocalMediaProfile.preferred_format == plan.settings.get("preferred_format"),
    ).limit(1))
    if reused is not None:
        _remember(session, links, run.importer, "profile", plan.external_id, reused.id, {}, [], run.id)
        report.add("reused", plan.name, f"Uses the Local Media Profile {reused.name}, which names files the same way")
        return reused
    fields = ("preferred_format", "download_mode", "thumbnail_mode", "metadata_mode", "subtitle_mode")
    try:
        profile = create_video_local_media_profile(session, VideoLocalMediaProfileInput.model_validate({
            **{name: plan.settings[name] for name in fields if plan.settings.get(name) is not None},
            "name": _unique_name(session, plan.name), "output_template": plan.output_template,
        }))
    except ValueError as exc:
        report.add("failed", plan.name, f"{exc}; its movies' downloads were not imported")
        return None
    _remember(session, links, run.importer, "profile", plan.external_id, profile.id, {}, [], run.id)
    report.add("created", plan.name, f"Local Media Profile {profile.name}")
    report.counts["profiles_created"] += 1
    return profile


def _apply_record_plan(
    session: Session, plan: ImportPlan, options: ImportOptions, links, run: ImportRun, report: _Report, files,
) -> None:
    """Records (WireLoft's): every profile, then the records in order, then the Download Profiles."""
    from .import_records import apply_records

    profiles: dict[str, LocalMediaProfileBase | None] = {}
    for profile_plan in plan.profiles:
        if profile_plan.settings.get("type") == "movie":
            profiles[profile_plan.external_id] = _upsert_movie_profile(session, profile_plan, links, run, report)
        else:
            profiles[profile_plan.external_id] = _upsert_profile(session, profile_plan, links, run, report, _filename_mode(plan))
    session.flush()
    chosen = set(options.collections) if options.collections is not None else None
    skip = {record.external_id for record in plan.records
            if record.kind == "collection" and chosen is not None and record.external_id not in chosen}
    result = apply_records(session, plan, profiles, links, run, skip_collections=skip,
                           feed_base_url=options.feed_base_url, files=files)
    report.entries.extend(result.entries)
    report.counts.update(result.counts)
    # Every download is adopted now, so a Download Profile that should be on can be.
    run.download_profiles_on = sorted({
        *run.download_profiles_on, *(profile_id for profile_id, wanted_on in result.download_profiles if wanted_on),
    })
    for profile_id, wanted_on in result.download_profiles:
        profile = session.get(DownloadProfile, profile_id)
        if profile is not None:
            profile.enable_profile = bool(wanted_on and options.enable_download_profiles)
    session.flush()


def _queue_step(session: Session, step: ImportStep) -> None:
    from backend.operations.imports import ImportStepOperation

    collection = session.get(Collection, step.collection_id)
    _start_operation(session, ImportStepOperation(collection, step_id=step.id))


def start_waiting_import_steps(session: Session, collection: Collection) -> int:
    """After an index: adopt the files of every import that waited for the Collection's episodes."""
    started = 0
    for step in session.scalars(select(ImportStep).where(
        ImportStep.collection_id == collection.id, ImportStep.status == STEP_WAITING,
    )):
        _queue_step(session, step)
        started += 1
    return started


def _seed_indexes(session: Session, step: ImportStep, profile: CollectionLocalMediaProfile, episodes: dict[str, Episode]) -> int:
    """Give the imported episodes the numbers the other program gave them, before any file is adopted.

    Episodes the import has no number for lose theirs, so they are numbered
    after the highest imported one and never repeat an imported number.
    """
    keys = {definition.key for definition in get_indexing_value_definitions(profile) if definition.keep_numbers}
    seeded = 0
    numbered: dict[int, dict[str, int]] = {}
    for file in step.files:
        episode = episodes.get(_file_key(file))
        values = {key: value for key, value in (file.get("custom_index_values") or {}).items() if key in keys}
        if episode is not None and values:
            numbered[episode.id] = values
    if not numbered:
        return 0
    prefix = f"{INDEX_ASSIGNMENT_PREFIX}{profile.id}."
    for episode in episodes.values():
        if episode.id in numbered:
            for key, value in numbered[episode.id].items():
                set_episode_index_assignment(episode, profile.id, key, value)
                seeded += 1
        elif any(item.key.startswith(prefix) for item in episode.meta_items):
            remove_episode_index_assignments(episode, profile.id, keys=keys)
    session.flush()
    from backend.services.custom_indexes import request_custom_index_reconciliation

    request_custom_index_reconciliation(session, collection_id=step.collection_id, local_media_profile_id=profile.id)
    return seeded


def _suppress(session: Session, episode: Episode, profile: CollectionLocalMediaProfile) -> bool:
    existing = session.scalar(select(MediaDownloadBase).where(
        MediaDownloadBase.media_item_id == episode.id, MediaDownloadBase.local_media_profile_id == profile.id,
    ))
    if existing is not None:
        if existing.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value:
            return False
        existing.automatic_retry_suppressed = True
        return True
    session.add(EpisodeMediaDownload(
        type="episode", media_item_id=episode.id, local_media_profile_id=profile.id, file_path="",
        artifact_status=MediaDownloadArtifactStatus.ABSENT.value, automatic_retry_suppressed=True,
    ))
    return True


@dataclass(frozen=True)
class _StepFiles:
    """What adopting a step's files needs from the step that started it."""

    local_media_profile_id: int
    episode_ids: dict[str, int]
    files: list[dict[str, Any]]
    importer: str | None
    numbers: int


def _file_key(file: Mapping[str, Any]) -> str:
    """Which episode a recorded file is: its video, or the numbered part of its video."""
    part = file.get("part")
    return file["media_site_id"] if part is None else f"{file['media_site_id']}#{part}"


def _episodes_by_file_key(session: Session, collection_id: int) -> dict[str, Episode]:
    """The Collection's episodes by the key ``_file_key`` gives their files. The parts of a split video are numbered
    from 1 in the order they play in."""
    episodes: dict[str, Episode] = {}
    parts: dict[str, list[Episode]] = {}
    for episode in session.scalars(select(Episode).where(Episode.collection_id == collection_id)):
        if episode.part_of is not None:
            parts.setdefault(episode.part_of, []).append(episode)
        elif episode.source_slug:
            episodes[episode.source_slug] = episode
    for video, of_video in parts.items():
        for number, episode in enumerate(sorted(of_video, key=lambda part: part.part_start or 0.0), start=1):
            episodes[f"{video}#{number}"] = episode
    return episodes


def _start_step(session: Session, step_id: int) -> _StepFiles | None:
    step = session.get(ImportStep, step_id)
    if step is None or step.status != STEP_WAITING:
        return None
    profile = session.get(CollectionLocalMediaProfile, step.local_media_profile_id)
    run = session.get(ImportRun, step.run_id)
    episodes = _episodes_by_file_key(session, step.collection_id)
    return _StepFiles(
        local_media_profile_id=profile.id,
        episode_ids={slug: episode.id for slug, episode in episodes.items()},
        files=list(step.files),
        importer=run.importer if run else None,
        numbers=_seed_indexes(session, step, profile, episodes),
    )


def _adopt_step_file(
    session: Session, started: _StepFiles, episode_id: int, file: Mapping[str, Any], found: FoundFile,
) -> tuple[str, str | None]:
    """Adopt one recorded file: the count it adds to, and the error when it could not be adopted."""
    episode = session.get(Episode, episode_id)
    profile = session.get(CollectionLocalMediaProfile, started.local_media_profile_id)
    try:
        with session.begin_nested():
            adopted = adopt(session, media=episode, local_media_profile=profile, found=found,
                            matched_by="Recorded path", metadata={"importer": started.importer})
    except (AdoptionError, OSError, ValueError) as exc:
        return "not_adopted", str(exc)
    if file.get("kept") and isinstance(adopted.download, EpisodeMediaDownload):
        adopted.download.kept = True
    return ("adopted" if adopted.created else "already_adopted"), None


def _finish_step(
    session: Session, step_id: int, counts: Counter, problems: list[dict[str, str]], folder: str | None,
) -> dict[str, int]:
    # Copies, so a transaction that runs again starts from the same counts and problems.
    counts, problems = Counter(counts), list(problems)
    step = session.get(ImportStep, step_id)
    if step is None or step.status != STEP_WAITING:
        return dict(counts)
    profile = session.get(CollectionLocalMediaProfile, step.local_media_profile_id)
    run = session.get(ImportRun, step.run_id)
    download_profile = session.get(DownloadProfile, step.download_profile_id) if step.download_profile_id else None
    if download_profile is not None:
        counts["would_download"] = _would_download(session, download_profile)
    run_options = ImportOptions.from_dict(run.options or {}) if run else ImportOptions()
    matching = run_options.match_existing_files
    if matching and not _match_existing_files(session, step, profile, download_profile, problems, folder):
        matching = False
    renaming = run_options.rename_existing_files
    if renaming and not matching:
        # With matching on, the rename waits until the matches are done, so it renames those files too.
        rename_collection_files(session, step.collection_id, profile.id)
    if download_profile is not None and step.enable_download_profile and not matching:
        download_profile.enable_profile = True
        queue_event(session, "download_profile.updated", {
            "resource_id": download_profile.id, "id": download_profile.id,
            "collection_id": download_profile.collection_id,
        })
    step.result = {"counts": dict(counts), "problems": problems, "matching": matching, "renaming": renaming}
    step.status = STEP_DONE
    session.flush()
    _finish_run_if_done(session, step.run_id)
    return dict(counts)


def run_step(step_id: int) -> dict[str, int]:
    """Number, adopt and hold back the episodes of one imported Collection."""
    started = run_write_transaction(lambda session: _start_step(session, step_id))
    if started is None:
        return {}
    counts: Counter = Counter(numbers=started.numbers)
    # Each file gets a short transaction of its own that only records it; reading the file from disk comes first.
    # Adopting again is a no-op, so a step that stops halfway picks up where it was.
    problems: list[dict[str, str]] = []
    adopted: list[Path] = []

    def problem(path: str, error: str) -> None:
        if len(problems) < 50:
            problems.append({"path": path, "error": error})

    for file in started.files:
        episode_id = started.episode_ids.get(_file_key(file))
        if episode_id is None:
            if file["kind"] == "file":
                counts["not_indexed"] += 1
                problem(file["path"], "The video is not in the Collection (removed or private)")
            continue
        if file["kind"] == "suppressed":
            counts["suppressed"] += int(run_write_transaction(lambda session: _suppress(
                session,
                session.get(Episode, episode_id),
                session.get(CollectionLocalMediaProfile, started.local_media_profile_id),
            )))
        elif file["kind"] == "file":
            # The file is read before the transaction, which only records it.
            try:
                found = find_file(real_path(file["path"]))
            except (AdoptionError, OSError, ValueError) as exc:
                outcome, error = "not_adopted", str(exc)
            else:
                outcome, error = run_write_transaction(
                    lambda session: _adopt_step_file(session, started, episode_id, file, found),
                )
                adopted.append(found.path)
            counts[outcome] += 1
            if error is not None:
                problem(file["path"], error)
    check_adopted(adopted)
    folder = _scan_folder(step_id)
    return run_write_transaction(lambda session: _finish_step(session, step_id, counts, problems, folder))


def _fail(run: ImportRun, error: str) -> None:
    run.status, run.error, run.finished_at = FAILED, error, datetime.now(timezone.utc)


def fail_run(run_id: int, error: str) -> None:
    """Record that a run stopped before it applied its plan, so it does not stay running."""

    def fail(session: Session) -> None:
        run = session.get(ImportRun, run_id)
        if run is not None and run.status == RUNNING:
            _fail(run, error)

    run_write_transaction(fail)


def _run_operation_ids(session: Session, run_id: int) -> tuple[str, ...]:
    """The run's operations that are still active."""
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.operation_control import active_operation_ids

    from backend.operations.imports import ImportRunOperation

    operations = session.execute(select(TaskOperation.id, TaskOperation.context).where(
        TaskOperation.kind == ImportRunOperation.kind,
    ))
    return active_operation_ids(session, [
        operation_id for operation_id, context in operations if (context or {}).get("import_run_id") == run_id
    ])


def _step_operation_ids(session: Session, run_id: int) -> tuple[str, ...]:
    """The operations still adopting the files of the run's collections."""
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.operation_control import active_operation_ids

    from backend.operations.imports import ImportStepOperation

    step_ids = set(session.scalars(select(ImportStep.id).where(ImportStep.run_id == run_id)))
    operations = session.execute(select(TaskOperation.id, TaskOperation.context).where(
        TaskOperation.kind == ImportStepOperation.kind,
    ))
    return active_operation_ids(session, [
        operation_id for operation_id, context in operations if (context or {}).get("import_step_id") in step_ids
    ])


def cancel_run(run_id: int) -> None:
    """Stop a run that is still starting, or still waiting to adopt the files of its collections. The collections
    it added stay, as does each one's indexing, which is cancelled in Downloads like any other; the files it did not
    adopt yet stay where they are, and the Download Profiles it held off stay off."""
    from task_manager.scheduler.operation_control import cancel_operation

    with get_session() as session:
        run = session.get(ImportRun, run_id)
        if run is None or run.status not in (RUNNING, WAITING):
            raise ImportServiceError("Only an import that has not finished can be cancelled")
        operation_ids = (*_run_operation_ids(session, run_id), *_step_operation_ids(session, run_id))
    for operation_id in operation_ids:
        cancel_operation(operation_id)

    def cancel(session: Session) -> None:
        cancelled = session.get(ImportRun, run_id)
        if cancelled is None or cancelled.status not in (RUNNING, WAITING):
            raise ImportServiceError("The import finished before it could be cancelled")
        for step in session.scalars(select(ImportStep).where(
            ImportStep.run_id == run_id, ImportStep.status == STEP_WAITING,
        )):
            step.result = {"counts": {}, "problems": [{"path": None, "error": CANCELLED}]}
            step.status = STEP_FAILED
        _fail(cancelled, CANCELLED)

    run_write_transaction(cancel)


def let_go_of_collection(session: Session, collection_id: int) -> None:
    """Before a Collection is deleted: the imports that waited to adopt its files stop waiting for it, and finish
    when it was the last one they waited for.

    ``session`` is a write transaction's session."""
    run_ids = set(session.scalars(select(ImportStep.run_id).where(ImportStep.collection_id == collection_id)))
    session.execute(delete(ImportStep).where(ImportStep.collection_id == collection_id))
    session.flush()
    for run_id in run_ids:
        _finish_run_if_done(session, run_id)


def fail_step(step_id: int, error: str) -> None:
    """Record that adopting a Collection's files stopped with an error, so the import does not wait for it."""

    def fail(session: Session) -> None:
        step = session.get(ImportStep, step_id)
        if step is None or step.status != STEP_WAITING:
            return
        step.result = {"counts": {}, "problems": [{"path": None, "error": error}]}
        step.status = STEP_FAILED
        session.flush()
        _finish_run_if_done(session, step.run_id)

    run_write_transaction(fail)


def rename_collection_files(session: Session, collection_id: int, local_media_profile_id: int) -> None:
    """Queue renaming the Collection's files with this profile to the paths its template gives them."""
    from task_manager.scheduler.operation_factory import create_operation
    from task_manager.scheduler.operations import queue_operation_target_dispatch

    from backend.operations.collections import CollectionFileRenameOperation

    collection = session.get(Collection, collection_id)
    if collection is None:
        return
    operation = create_operation(session, CollectionFileRenameOperation(
        collection, local_media_profile_ids=(local_media_profile_id,),
    ))
    queue_operation_target_dispatch(session, operation.id, f"profile:{local_media_profile_id}")


def rename_after_matching(session: Session, scan: ExistingFileScan) -> bool:
    """Once its matches are done, rename the files of an import that asked for it; whether it did."""
    steps = session.scalars(select(ImportStep).where(
        ImportStep.collection_id == scan.collection_id,
        ImportStep.local_media_profile_id == scan.local_media_profile_id,
        ImportStep.status == STEP_DONE,
    ).order_by(ImportStep.id.desc()).limit(1))
    step = next(iter(steps), None)
    if step is None or not (step.result or {}).get("renaming") or (step.result or {}).get("renamed"):
        return False
    rename_collection_files(session, scan.collection_id, scan.local_media_profile_id)
    step.result = {**step.result, "renamed": True}
    return True


def _scan_folder(step_id: int) -> str | None:
    """The folder Match existing files looks in for the step's Collection. Seeing whether the Collection
    has a folder of its own reads the disk, so this runs before the transaction that finishes the step."""
    from backend.services.existing_files import scan_folder_for

    session = get_session()
    try:
        step = session.get(ImportStep, step_id)
        collection = session.get(Collection, step.collection_id) if step else None
        profile = session.get(CollectionLocalMediaProfile, step.local_media_profile_id) if step else None
        return scan_folder_for(collection, profile) if collection and profile else None
    finally:
        session.rollback()
        session.close()


def _match_existing_files(
    session: Session, step: ImportStep, profile: CollectionLocalMediaProfile,
    download_profile: DownloadProfile | None, problems: list[dict[str, str]], folder: str | None,
) -> bool:
    """Scan the profile's folder for the Collection's files the import did not name.

    The files the import adopted are skipped by the scan. A Download Profile to
    switch on waits for the scan instead, until the matches are reviewed.
    """
    from backend.services.existing_files import ExistingFilesError, default_folder, request_scan

    collection = session.get(Collection, step.collection_id)
    hold: list[DownloadProfile] = []
    if download_profile is not None and step.enable_download_profile:
        download_profile.enable_profile = True
        hold.append(download_profile)
    folder = folder or default_folder(profile.output_template)
    try:
        with session.begin_nested():
            request_scan(session, collection, profile, folder=folder, hold=hold, indexed=True)
    except (ExistingFilesError, AdoptionError, OSError) as exc:
        if download_profile is not None:
            download_profile.enable_profile = False
        problems.append({"path": folder, "error": f"Match existing files could not start: {exc}"})
        return False
    return True


def _would_download(session: Session, profile: DownloadProfile) -> int:
    """What the Download Profile's first sweep would download: its episodes that have no file."""
    from task_manager.tasks.workers.download_profile_worker._helpers import get_download_profile_episodes

    wanted = {episode.id for episode in get_download_profile_episodes(session, profile)}
    if not wanted:
        return 0
    have = set(session.scalars(select(MediaDownloadBase.media_item_id).where(
        MediaDownloadBase.media_item_id.in_(wanted),
        MediaDownloadBase.local_media_profile_id == profile.local_media_profile_id,
        (MediaDownloadBase.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value)
        | MediaDownloadBase.automatic_retry_suppressed.is_(True),
    )))
    return len(wanted - have)


def _finish_run_if_done(session: Session, run_id: int) -> None:
    run = session.get(ImportRun, run_id)
    if run is None or run.status != WAITING:
        return
    steps = list(session.scalars(select(ImportStep).where(ImportStep.run_id == run_id)))
    if any(step.status == STEP_WAITING for step in steps):
        return
    counts = Counter(run.counts or {})
    for step in steps:
        counts.update((step.result or {}).get("counts", {}))
    run.counts = dict(counts)
    run.status = FINISHED
    run.finished_at = datetime.now(timezone.utc)
    _tell_if_scans_done(session, run)


def scan_settled(session: Session, scan: ExistingFileScan) -> None:
    """A Match existing files scan is ready or failed: the imports that started it may now be done scanning."""
    run_ids = {
        step.run_id
        for step in session.scalars(select(ImportStep).where(
            ImportStep.collection_id == scan.collection_id,
            ImportStep.local_media_profile_id == scan.local_media_profile_id,
        ))
        if (step.result or {}).get("matching")
    }
    for run_id in sorted(run_ids):
        run = session.get(ImportRun, run_id)
        if run is not None:
            _tell_if_scans_done(session, run)


def _tell_if_scans_done(session: Session, run: ImportRun) -> None:
    """Tell whoever started a finished import once all its Match existing files scans are done, with what they found.

    It tells them once: a scan the user runs again later from Existing files is not the import's any more.
    """
    from backend.services.notifications import emit
    from backend.types.happenings import Happening

    if run.status != FINISHED:
        return
    steps = list(session.scalars(select(ImportStep).where(ImportStep.run_id == run.id).order_by(ImportStep.id)))
    views = [view for view in (_matching_view(session, step) for step in steps) if view is not None]
    if not views or any(view.status in ("waiting", "scanning") for view in views):
        return
    key = f"import-scans-done:{run.id}"
    if session.scalar(select(NotificationEvent.id).where(NotificationEvent.dedupe_key == key).limit(1)) is not None:
        return
    found = sum(view.found for view in views)
    collections = sum(1 for view in views if view.found > 0)
    failed = sum(1 for view in views if view.status == "failed")
    parts = [
        f"Match existing files found {found} file{'' if found == 1 else 's'} "
        f"in {collections} collection{'' if collections == 1 else 's'}."
        if found else "Match existing files found no other files."
    ]
    if failed:
        parts.append(f"{failed} scan{'' if failed == 1 else 's'} failed.")
    if any(view.status == "ready" for view in views):
        parts.append("Review them to adopt the files and start the downloads.")
    emit(
        session, Happening.IMPORT_SCANS_DONE, title="Your import's file scans are done", body=" ".join(parts),
        user_id=run.started_by_id, url="/existing-files", data={"runId": run.id, "importer": run.importer},
        dedupe_key=key,
    )


@dataclass(frozen=True)
class MatchingView:
    status: str
    found: int


def _matching_view(session: Session, step: ImportStep) -> MatchingView | None:
    """The Match existing files scan the step started, if it did."""
    if not (step.result or {}).get("matching"):
        return None
    scan = session.scalar(select(ExistingFileScan).where(
        ExistingFileScan.collection_id == step.collection_id,
        ExistingFileScan.local_media_profile_id == step.local_media_profile_id,
    ))
    if scan is None:
        return None
    found = sum(1 for item in scan.results if item.get("confidence") and not item.get("adopted"))
    return MatchingView(scan.status, found)


def _run_download_profiles(session: Session, run: ImportRun) -> list[DownloadProfile]:
    """The Download Profiles the run brought over that were on in the other program.

    The ones a Match existing files review still holds are left out.
    """
    ids = set(run.download_profiles_on)
    held: set[int] = set()
    for step in session.scalars(select(ImportStep).where(ImportStep.run_id == run.id)):
        if step.download_profile_id not in ids:
            continue
        matching = _matching_view(session, step)
        if matching is not None and matching.status != "finished":
            held.add(step.download_profile_id)
    if not ids - held:
        return []
    return list(session.scalars(select(DownloadProfile).where(DownloadProfile.id.in_(ids - held)).order_by(DownloadProfile.id)))


def enable_run_download_profiles(session: Session, run: ImportRun) -> int:
    """Turn on the Download Profiles a finished run brought over that were on in the other program; how many were off."""
    if run.status != FINISHED:
        raise ImportServiceError("The import is not finished yet")
    enabled = 0
    for download_profile in _run_download_profiles(session, run):
        if download_profile.enable_profile:
            continue
        download_profile.enable_profile = True
        enabled += 1
        queue_event(session, "download_profile.updated", {
            "resource_id": download_profile.id, "id": download_profile.id,
            "collection_id": download_profile.collection_id,
        })
    return enabled


@dataclass(frozen=True)
class DownloadProfilesView:
    total: int
    on: int


@dataclass(frozen=True)
class StepView:
    """What happened to one Collection of a run, and to its files."""

    collection_id: int | None
    collection_slug: str | None
    collection_title: str | None
    status: str
    indexed: bool
    files: int
    counts: dict[str, int]
    problems: list[dict[str, Any]]
    download_profile_on: bool
    matching: MatchingView | None


@dataclass(frozen=True)
class RunView:
    """A run, and what happened to each of its Collections."""

    run: ImportRun
    steps: list[StepView]
    download_profiles: DownloadProfilesView


def run_view(session: Session, run: ImportRun) -> RunView:
    """A run with its report and what happened to each Collection's files."""
    steps = []
    for step in session.scalars(select(ImportStep).where(ImportStep.run_id == run.id).order_by(ImportStep.id)):
        collection = session.get(Collection, step.collection_id)
        result = step.result or {}
        steps.append(StepView(
            collection_id=step.collection_id,
            collection_slug=collection.slug if collection else None,
            collection_title=collection.title if collection else None,
            status=step.status,
            indexed=step.status != STEP_WAITING or collection_indexed(session, step.collection_id),
            files=sum(1 for file in step.files if file.get("kind") == "file"),
            counts=result.get("counts", {}),
            problems=result.get("problems", []),
            download_profile_on=step.enable_download_profile and step.status == STEP_DONE and not result.get("matching"),
            matching=_matching_view(session, step),
        ))
    download_profiles = _run_download_profiles(session, run)
    return RunView(run=run, steps=steps, download_profiles=DownloadProfilesView(
        total=len(download_profiles), on=sum(1 for item in download_profiles if item.enable_profile),
    ))
