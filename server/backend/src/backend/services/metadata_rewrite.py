"""Bringing files that are already downloaded up to date with what VODLoft knows now, without downloading them again.

Several things start it, and each writes what the files' Local Media Profile asks for now, and removes what it no
longer asks for. A change of a collection's episode identification or its file names goes through every file of one
profile. Refresh info on an episode or a collection, when it writes new metadata into files, goes through the files
of the episodes it looked up. And a refresh in the background that finds a video's title, description, picture or
chapters changed at its Site marks the video (``files_outdated``), and so do chapters set by hand, and a background
task then updates its files. Each
writes a file once, with everything that changed: its tags, its chapters (``backend.services.download_chapters``) and
its artwork, and writes its NFO and the thumbnail beside it.

A Local Media Profile embeds tags in a file, writes an NFO next to it, or both, when the episode downloads. What they
say can change afterwards: a new title or description, a genre or content rating set on the collection, or another
episode identification, which changes the season and episode numbers. Rewriting the metadata brings the files up to
date: the tags are rewritten by copying every stream of the file as it is (ffmpeg's stream copy, not a re-encode),
and the NFO is written again.

Each download remembers fingerprints of the metadata VODLoft last wrote to it completely: of the tags in the file and
of its NFO, or that it wrote none (``NO_METADATA``), or nothing when VODLoft does not know. A rewrite works out what
the file's profile asks for now and compares it with that: tags the profile wants that the file does not have, or has
otherwise, are written; tags it no longer wants are cleared; the same for the NFO, which is removed when the profile
no longer writes one. What matches is left alone, so a file the profile wants no tags in that has none is never
copied. The fingerprints are stored only once everything of the rewrite is written, so a file whose rewrite stopped
halfway still counts as not up to date.

A download without a fingerprint, such as one from before VODLoft kept them or a file it adopted, may still have what
the profile asks for: before copying the file, the rewrite reads its tags (only its header), and compares its NFO, and
when they are what it would write it only stores the fingerprints.
"""
from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.db.core import run_write_transaction
from backend.db.models import CollectionLocalMediaProfile, Episode, MediaItemBase, Video
from backend.db.models.media_download import EpisodeMediaDownload, MediaDownloadAsset, MediaDownloadBase
from backend.services.download_chapters import chapter_update
from backend.services.download_metadata import (
    build_episode_metadata, build_track_metadata, build_video_metadata, thumbnail_location, thumbnail_source,
)
from backend.services.download_ownership import FilesRefusedError, refused_files
from backend.services.download_options import (
    effective_metadata_mode, effective_thumbnail_mode, ensure_allowed, file_changes,
)
from backend.services.unplayable_formats import downloads_unplayable_formats
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.local_media_profile_types import keeps_tracks
from config import get_settings
from config.settings.submodels import MetadataMode, ThumbnailMode
from downloader.ffmpeg import convert_picture, embed_media, has_embedded_tags, picture_streams
from downloader.hls_bundle import replace_hls_chapters
from downloader.metadata import NO_METADATA, REWRITTEN_FFMPEG_TAGS, nfo_fingerprint, render_nfo, tags_fingerprint
from downloader.models import Chapter
from downloader.plan import EMBEDS_ARTWORK, EMBEDS_METADATA
from downloader.storage.identity import inspect_artifact
from sources import UnknownSourceError, get_source

logger = logging.getLogger(__name__)

_EMBEDS = (MetadataMode.EMBED, MetadataMode.EMBED_AND_NFO)
_NFOS = (MetadataMode.NFO, MetadataMode.EMBED_AND_NFO)
_EMBEDDED_ARTWORK = (ThumbnailMode.EMBED, ThumbnailMode.EMBED_AND_SIDECAR)
_ARTWORK_BESIDE = (ThumbnailMode.SIDECAR, ThumbnailMode.EMBED_AND_SIDECAR)
_HLS = ".m3u8"


@dataclass(frozen=True)
class MetadataRewrite:
    """What to write for one download: its tags, chapters and artwork, its NFO and the thumbnail beside it."""

    download_id: int
    media_path: Path
    tags: dict[str, str] | None
    """None when the file's tags stay as they are. Empty when they are cleared, as the profile embeds none now."""
    cleared_tags: tuple[str, ...]
    nfo: bytes | None
    nfo_path: Path | None
    """``nfo`` is None when the NFO stays as it is, or is removed."""
    removed_nfo: Path | None = None
    """The NFO to remove, as the profile writes none now."""
    tags_unknown: bool = False
    """VODLoft does not know which tags the file has: it looks before it writes ``tags``."""
    nfo_unknown: bool = False
    """VODLoft does not know what the NFO says: it compares it before it writes ``nfo``."""
    chapters: tuple[Chapter, ...] | None = None
    """New chapters for the media; None when its chapters stay."""
    video_chapters: list[dict] | None = None
    """The video's chapters the media has once this is written, which the download remembers."""
    artwork: str | None = None
    """The picture (``thumbnail_source``) to make new artwork from; None when the artwork stays."""
    embed_artwork: bool = False
    artwork_sidecar: Path | None = None
    """The thumbnail beside the media that gets the new picture."""
    artwork_source: str | None = None
    """The picture the artwork is made from once this is written, which the download remembers."""
    square_artwork: bool = False
    artifact_fingerprint: str | None = None
    """What the media was when this was planned: a file replaced since then is left to its own download."""

    @property
    def paths(self) -> tuple[Path, ...]:
        """The files this may write."""
        return tuple(
            path for path in (self.media_path, self.nfo_path, self.removed_nfo, self.artwork_sidecar) if path is not None
        )

    @property
    def writes_media(self) -> bool:
        """Whether the media file itself gets anything new."""
        return self.tags is not None or self.chapters is not None or (self.artwork is not None and self.embed_artwork)


@dataclass(frozen=True)
class MetadataWritten:
    """What ``rewrite_metadata`` changed on disk. A part it found already right is stored, but not written."""

    tags: bool = False
    nfo: bool = False
    removed_nfo: bool = False
    chapters: bool = False
    artwork: bool = False
    media: bool = False
    """Whether the media file itself was written."""

    @property
    def anything(self) -> bool:
        return self.tags or self.nfo or self.removed_nfo or self.chapters or self.artwork


@dataclass(frozen=True)
class MetadataRewritePlan:
    rewrites: list[MetadataRewrite]
    """The files whose metadata changes."""
    untaggable: int = 0
    """Files whose format takes no tags, while the profile embeds them."""
    unchanged: int = 0
    """Files whose metadata is already what VODLoft would write."""


@dataclass
class MetadataRewriteCounts:
    files_considered: int = 0
    files_retagged: int = 0
    nfos_written: int = 0
    nfos_removed: int = 0
    """NFOs removed, as their profile writes none now."""
    chapters_written: int = 0
    artwork_written: int = 0
    files_unchanged: int = 0
    """Files whose metadata was already right."""
    files_skipped: int = 0
    """Files whose format takes no tags, while the profile embeds them."""
    files_failed: int = 0
    files_left: int = 0
    """Files left as they are, as VODLoft does not modify downloaded files."""
    files_refused: int = 0
    """Files VODLoft may not change; not among the ones that failed."""
    files_refused_adopted: int = 0
    """Of those, the files it adopted."""
    files_updated: int = 0
    """Files that got anything new."""
    failed_downloads: list[int] = field(default_factory=list)

    def refuse(self, refusal: FilesRefusedError) -> None:
        self.files_refused += 1
        self.files_refused_adopted += bool(refusal.adopted)

    @property
    def refusal(self) -> str | None:
        """What to tell the user of the files VODLoft may not change."""
        return refused_files("update", self.files_refused, self.files_refused_adopted) if self.files_refused else None

    def add(self, written: MetadataWritten) -> None:
        self.files_updated += written.anything
        self.files_retagged += written.tags
        self.nfos_written += written.nfo
        self.nfos_removed += written.removed_nfo
        self.chapters_written += written.chapters
        self.artwork_written += written.artwork
        # A file VODLoft knew nothing of that already had its metadata.
        self.files_unchanged += not written.anything

    def summary(self, title: str = "Metadata rewrite") -> str:
        parts = []
        if self.files_retagged:
            parts.append(f"updated the tags of {self.files_retagged} file(s)")
        if self.chapters_written:
            parts.append(f"wrote new chapters into {self.chapters_written} file(s)")
        if self.artwork_written:
            parts.append(f"gave {self.artwork_written} file(s) new artwork")
        if self.nfos_written:
            parts.append(f"wrote {self.nfos_written} NFO file(s)")
        if self.nfos_removed:
            parts.append(f"removed {self.nfos_removed} NFO file(s)")
        if self.files_left:
            return f"{title}: VODLoft doesn't modify downloaded files, so it left {self.files_left} file(s) as they are"
        if not parts:
            parts.append("nothing to rewrite")
        summary = f"{title}: " + " and ".join(parts)
        if self.files_unchanged:
            summary += f"; {self.files_unchanged} file(s) were already up to date"
        if self.files_skipped:
            summary += f"; {self.files_skipped} file(s) take no tags"
        if self.files_failed:
            summary += f"; {self.files_failed} file(s) failed"
        if self.files_refused:
            summary += f". {self.refusal}"
        return summary

    def as_data(self) -> dict[str, int]:
        return {
            "files_considered": self.files_considered, "files_retagged": self.files_retagged,
            "nfos_written": self.nfos_written, "nfos_removed": self.nfos_removed,
            "chapters_written": self.chapters_written, "artwork_written": self.artwork_written,
            "files_unchanged": self.files_unchanged, "files_skipped": self.files_skipped,
            "files_failed": self.files_failed, "files_left": self.files_left, "files_refused": self.files_refused,
            "files_refused_adopted": self.files_refused_adopted, "files_updated": self.files_updated,
        }


def plan_metadata_rewrites(
        s: Session, *, collection_id: int, local_media_profile_id: int, episode_ids: Sequence[int] | None = None,
) -> MetadataRewritePlan:
    """The rewrites a collection's files of one Local Media Profile need, or only the files of ``episode_ids``: the
    files whose metadata would change, including what the profile no longer asks for. Reading only."""
    profile = s.get(CollectionLocalMediaProfile, local_media_profile_id)
    if profile is None:
        return MetadataRewritePlan([])
    downloads = s.scalars(
        select(EpisodeMediaDownload)
        .options(joinedload(EpisodeMediaDownload.assets))
        .join(Episode, Episode.id == EpisodeMediaDownload.media_item_id)
        .where(
            Episode.collection_id == collection_id,
            EpisodeMediaDownload.local_media_profile_id == local_media_profile_id,
            EpisodeMediaDownload.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
            EpisodeMediaDownload.file_path.is_not(None),
            *([Episode.id.in_(episode_ids)] if episode_ids is not None else []),
        )
        .order_by(Episode.index, EpisodeMediaDownload.id)
    ).unique()
    return _plan(downloads)


def plan_media_files(
        s: Session, media_item_ids: Sequence[int], *, local_media_profile_id: int | None = None,
        busy: set[int] = frozenset(),
) -> MetadataRewritePlan:
    """The updates the downloaded files of these media items need, of every Local Media Profile or only of one, apart
    from the ``busy`` downloads, which an operation is working on. Reading only."""
    downloads = s.scalars(
        select(MediaDownloadBase)
        .options(joinedload(MediaDownloadBase.assets))
        .where(
            MediaDownloadBase.media_item_id.in_(media_item_ids),
            MediaDownloadBase.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value,
            MediaDownloadBase.file_path.is_not(None),
            *([MediaDownloadBase.local_media_profile_id == local_media_profile_id]
              if local_media_profile_id is not None else []),
            *([MediaDownloadBase.id.not_in(busy)] if busy else []),
        )
        .order_by(MediaDownloadBase.media_item_id, MediaDownloadBase.id)
    ).unique()
    return _plan(downloads)


def plan_outdated_files(
        s: Session, *, busy: set[int] = frozenset(),
) -> tuple[MetadataRewritePlan, dict[int, list[int]]]:
    """The updates the files of every media item marked ``files_outdated`` need, apart from the ``busy`` downloads,
    which an operation is working on. Returns them with the media items whose files are all planned, each with its
    downloads: an item is up to date once the updates of its downloads are written. Reading only."""
    items = s.scalars(select(MediaItemBase).where(MediaItemBase.files_outdated.is_(True)).order_by(MediaItemBase.id))
    downloads: list[MediaDownloadBase] = []
    done: dict[int, list[int]] = {}
    for item in items:
        available = [
            download for download in item.downloads
            if download.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value and download.file_path
        ]
        if any(download.id in busy for download in available):
            continue
        downloads += available
        done[item.id] = [download.id for download in available]
    return _plan(downloads), done


def _plan(downloads: Iterable[MediaDownloadBase]) -> MetadataRewritePlan:
    rewrites: list[MetadataRewrite] = []
    untaggable = unchanged = 0
    for download in downloads:
        rewrite, takes_no_tags = _rewrite(download)
        untaggable += takes_no_tags
        if rewrite is None:
            unchanged += 1
        else:
            rewrites.append(rewrite)
    return MetadataRewritePlan(rewrites, untaggable=untaggable, unchanged=unchanged)


def _rewrite(download: MediaDownloadBase) -> tuple[MetadataRewrite | None, bool]:
    """What one download's files need, by what its Local Media Profile asks for now, including what the profile no
    longer asks for, and whether its media takes no tags while the profile embeds them."""
    media, profile = download.media, download.local_media_profile
    metadata = _metadata(download)
    if metadata is None:
        return None, False
    mode = effective_metadata_mode(profile)
    media_path = Path(download.file_path)
    suffix = media_path.suffix.lower().removeprefix(".")
    # A file of unplayable formats is kept just as yt-dlp saved it, so nothing is embedded in it.
    unplayable = downloads_unplayable_formats(media)
    takes_tags = suffix in EMBEDS_METADATA and not unplayable
    # What the profile asks for now: the tags, when it embeds them and the file can take them, and the NFO.
    wanted_tags = None
    takes_no_tags = False
    if mode in _EMBEDS:
        if takes_tags:
            wanted_tags = metadata.ffmpeg_tags()
        else:
            takes_no_tags = True
    wanted_nfo = render_nfo(metadata, kodi_safe=profile.kodi_safe_nfo) if mode in _NFOS else None
    tags = cleared = None
    if wanted_tags is not None:
        if tags_fingerprint(wanted_tags) != download.tags_fingerprint:
            tags, cleared = wanted_tags, metadata.cleared_ffmpeg_tags()
    elif download.tags_fingerprint not in (None, NO_METADATA):
        # VODLoft embedded tags the profile no longer wants: clear them.
        tags, cleared = {}, REWRITTEN_FFMPEG_TAGS
    nfo = nfo_path = removed_nfo = None
    if wanted_nfo is not None:
        if nfo_fingerprint(wanted_nfo) != download.nfo_fingerprint or not download.nfo_path:
            nfo = wanted_nfo
            nfo_path = Path(download.nfo_path) if download.nfo_path else media_path.with_name(media_path.stem + ".nfo")
    elif download.nfo_path and download.nfo_fingerprint not in (None, NO_METADATA):
        # VODLoft wrote an NFO the profile no longer wants: remove it.
        removed_nfo = Path(download.nfo_path)
    chapters = chapter_update(download)
    artwork = _artwork(download, embeddable=suffix in EMBEDS_ARTWORK and not unplayable)
    if tags is None and nfo is None and removed_nfo is None and chapters is None and artwork is None:
        return None, takes_no_tags
    return MetadataRewrite(
        download_id=download.id, media_path=media_path, tags=tags, cleared_tags=cleared or (),
        nfo=nfo, nfo_path=nfo_path, removed_nfo=removed_nfo,
        tags_unknown=download.tags_fingerprint is None, nfo_unknown=download.nfo_fingerprint is None,
        chapters=chapters.chapters if chapters is not None else None,
        video_chapters=chapters.video_chapters if chapters is not None else None,
        artifact_fingerprint=download.artifact_fingerprint,
        **(artwork or {}),
    ), takes_no_tags


def _metadata(download: MediaDownloadBase):
    """What VODLoft writes about the download's media now, or None for media it does not rewrite."""
    media, profile = download.media, download.local_media_profile
    if isinstance(media, Episode):
        build = build_track_metadata if keeps_tracks(profile) else build_episode_metadata
        return build(media, media.collection, profile)
    if isinstance(media, Video):
        try:
            source_name = get_source(media.source_key).name
        except UnknownSourceError:
            return None
        return build_video_metadata(media, source_name=source_name)
    return None


def _artwork(download: MediaDownloadBase, *, embeddable: bool) -> dict | None:
    """The new artwork a download needs, when its media's picture is not the one its artwork was made from: embedded,
    beside the media, or both, as its profile asks."""
    mode = effective_thumbnail_mode(download.local_media_profile)
    wanted = thumbnail_source(download.media)
    if mode is ThumbnailMode.NO_THUMBNAIL or wanted is None or download.artwork_source == wanted:
        return None
    if download.artwork_source is None:
        # VODLoft does not know which picture the artwork was made from: it takes it as the one the media has now.
        return {"artwork_source": wanted}
    embed = mode in _EMBEDDED_ARTWORK and embeddable and Path(download.file_path).suffix.lower() != _HLS
    sidecar = None
    if mode in _ARTWORK_BESIDE:
        existing = next((asset for asset in download.assets if asset.kind == "thumbnail"), None)
        media_path = Path(download.file_path)
        sidecar = Path(existing.path) if existing is not None else media_path.with_name(media_path.stem + ".jpg")
    if not embed and sidecar is None:
        return None
    return {
        "artwork": wanted, "embed_artwork": embed, "artwork_sidecar": sidecar, "artwork_source": wanted,
        "square_artwork": keeps_tracks(download.local_media_profile),
    }


def rewrite_metadata(rewrite: MetadataRewrite, *, should_cancel=None) -> MetadataWritten:
    """Write one download's media, NFO and thumbnail, apart from what a file VODLoft knew nothing of has already. Runs
    outside any transaction: writing the media copies the whole file."""
    ensure_allowed(file_changes().rewrites, "write new metadata into", rewrite.media_path)
    ffmpeg_path = get_settings().download_settings.ffmpeg_path
    hls = rewrite.media_path.suffix.lower() == _HLS
    tags = rewrite.tags is not None and not (
        rewrite.tags_unknown and rewrite.tags
        and has_embedded_tags(str(rewrite.media_path), rewrite.tags, cleared_metadata=rewrite.cleared_tags)
    )
    with tempfile.TemporaryDirectory(prefix="vodloft-artwork-") as work:
        picture = None
        if rewrite.artwork is not None and (rewrite.embed_artwork or rewrite.artwork_sidecar is not None):
            picture = Path(work) / "artwork.jpg"
            convert_picture(
                str(thumbnail_location(rewrite.artwork)), str(picture), ffmpeg_path=ffmpeg_path,
                should_cancel=should_cancel,
            )
        embed_picture = picture if rewrite.embed_artwork else None
        if hls:
            if rewrite.chapters is not None:
                replace_hls_chapters(rewrite.media_path, rewrite.chapters)
        elif tags or rewrite.chapters is not None or embed_picture is not None:
            embed_media(
                str(rewrite.media_path), metadata=rewrite.tags if tags else None,
                cleared_metadata=rewrite.cleared_tags if tags else (),
                thumbnail_path=str(embed_picture) if embed_picture is not None else None,
                audio_only=embed_picture is not None and not picture_streams(str(rewrite.media_path), ffmpeg_path=ffmpeg_path)[1],
                square_artwork=rewrite.square_artwork, chapters=rewrite.chapters,
                ffmpeg_path=ffmpeg_path, should_cancel=should_cancel,
            )
        if picture is not None and rewrite.artwork_sidecar is not None:
            sidecar = rewrite.artwork_sidecar
            if sidecar.suffix.lower() in (".jpg", ".jpeg"):
                _replace_file(sidecar, picture.read_bytes())
            else:
                convert_picture(str(picture), str(sidecar), ffmpeg_path=ffmpeg_path, should_cancel=should_cancel)
    nfo = rewrite.nfo is not None and rewrite.nfo_path is not None and not (
        rewrite.nfo_unknown and _has_content(rewrite.nfo_path, rewrite.nfo)
    )
    if nfo:
        _replace_file(rewrite.nfo_path, rewrite.nfo)
    removed_nfo = rewrite.removed_nfo is not None and rewrite.removed_nfo.exists()
    if removed_nfo:
        rewrite.removed_nfo.unlink(missing_ok=True)
    return MetadataWritten(
        tags=tags, nfo=nfo, removed_nfo=removed_nfo, chapters=rewrite.chapters is not None,
        artwork=picture is not None, media=tags or rewrite.chapters is not None or embed_picture is not None,
    )


def record_metadata_rewrite(rewrite: MetadataRewrite, written: MetadataWritten) -> bool:
    """Remember what the rewritten files are now, so VODLoft still knows them as its own, and what they hold. Only
    call it once ``rewrite_metadata`` wrote everything of the rewrite. Returns whether the download still had the
    file the rewrite was planned for."""
    media = inspect_artifact(rewrite.media_path) if written.media else None
    nfo = inspect_artifact(rewrite.nfo_path) if rewrite.nfo is not None and rewrite.nfo_path is not None else None
    sidecar = inspect_artifact(rewrite.artwork_sidecar) if written.artwork and rewrite.artwork_sidecar else None

    def record(w: Session) -> bool:
        download = w.get(MediaDownloadBase, rewrite.download_id)
        if download is None or download.file_path != str(rewrite.media_path):
            return False
        if rewrite.artifact_fingerprint is not None and download.artifact_fingerprint != rewrite.artifact_fingerprint:
            return False
        if media is not None:
            download.artifact_stat_dev, download.artifact_stat_ino = media.stat_dev, media.stat_ino
            download.artifact_size_bytes, download.artifact_fingerprint = media.size_bytes, media.fingerprint
        if rewrite.tags is not None:
            download.tags_fingerprint = tags_fingerprint(rewrite.tags) if rewrite.tags else NO_METADATA
        if nfo is not None:
            _record_asset(download, rewrite.media_path, rewrite.nfo_path, "nfo", "nfo", nfo)
            download.nfo_fingerprint = nfo_fingerprint(rewrite.nfo)
        if rewrite.removed_nfo is not None:
            for asset in [asset for asset in download.assets if asset.kind == "nfo"]:
                download.assets.remove(asset)
            download.nfo_fingerprint = NO_METADATA
        if rewrite.video_chapters is not None:
            download.video_chapters = rewrite.video_chapters
        if rewrite.chapters is not None:
            download.chapters = [chapter._asdict() for chapter in rewrite.chapters]
        if sidecar is not None:
            _record_asset(download, rewrite.media_path, rewrite.artwork_sidecar, "artwork", "thumbnail", sidecar)
        if rewrite.artwork_source is not None:
            download.artwork_source = rewrite.artwork_source
        return True

    return run_write_transaction(record)


def _record_asset(download, media_path: Path, path: Path, key: str, kind: str, identity) -> None:
    asset = next((asset for asset in download.assets if asset.kind == kind), None)
    if asset is None:
        asset = MediaDownloadAsset(asset_key=key, kind=kind, path=str(path), suffix=path.name[len(media_path.stem):])
        download.assets.append(asset)
    asset.size_bytes, asset.fingerprint = identity.size_bytes, identity.fingerprint


def mark_files_up_to_date(media_item_ids: Sequence[int]) -> None:
    """The files of these media items have what VODLoft knows now."""
    if not media_item_ids:
        return

    def record(w: Session) -> None:
        for item in w.scalars(select(MediaItemBase).where(MediaItemBase.id.in_(media_item_ids))):
            item.files_outdated = False

    run_write_transaction(record)


def _has_content(path: Path, content: bytes) -> bool:
    try:
        return path.stat().st_size == len(content) and path.read_bytes() == content
    except OSError:
        return False


def _replace_file(path: Path, content: bytes) -> None:
    part = path.with_name(path.name + ".part")
    try:
        with part.open("wb") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
