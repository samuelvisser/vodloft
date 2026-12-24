"""Bounded image downloads and non-destructive, atomic artwork publication."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Callable

import requests

from downloader import budget

from backend.utils.file_locks import file_lock, lock_file_path

MAX_ASSET_BYTES = 20 * 1024 * 1024
_NATIVE_FORMATS = {"jpg", "png"}


class ArtworkConflict(ValueError):
    """An unsafe path or user-owned file must be left untouched."""


class UserArtworkKept(ArtworkConflict):
    """A file the user put there or changed, which VODLoft keeps as it is.

    Nothing is wrong: the artwork task meets the same file on every run, so this is only worth an info line.
    """


@dataclass(frozen=True)
class PreparedCollectionAsset:
    path: Path
    source_format: str
    output_format: str


def safe_asset_path(download_root: Path, target: Path) -> Path:
    root = download_root.resolve()
    if target.is_symlink():
        raise UserArtworkKept(f"Artwork is a symlink and was left untouched: {target}")
    resolved = target.resolve()
    if resolved == root or not resolved.is_relative_to(root):
        raise ArtworkConflict("Artwork must remain inside the configured download root.")
    return resolved


def asset_file_hash(path: Path) -> str | None:
    if path.is_symlink():
        raise UserArtworkKept(f"Artwork is a symlink and was left untouched: {path}")
    try:
        if not path.is_file() or path.stat().st_size > MAX_ASSET_BYTES:
            if path.exists():
                raise ArtworkConflict(f"Existing artwork is not a supported image file: {path}")
            return None
        with path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest()
    except FileNotFoundError:
        return None


@contextmanager
def asset_file_lock(download_root: Path, target: Path, check_canceled: Callable[[], None]):
    """Serialize cooperating workers/processes without stale crash-time leases.

    Waits for as long as the other writer holds the file: it only holds it for a few short steps,
    but one of them can be waiting for its turn to write to the database. Two reconciliations of
    the same collection, such as one for an update and one for a sync, then take turns instead
    of the second one giving up."""
    target = safe_asset_path(download_root, target)
    lock_path = lock_file_path("assets", hashlib.sha256(str(target).encode()).hexdigest())
    with file_lock(lock_path, while_waiting=check_canceled):
        yield target


def _source_image_format(path: Path) -> str:
    with path.open("rb") as source:
        header = source.read(8)
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header.startswith(b"\xff\xd8\xff"):
        return "jpg"
    return "other"


def _output_format(value) -> str:
    value = getattr(value, "value", value)
    if value not in _NATIVE_FORMATS:
        raise ValueError("Collection artwork output format must be jpg or png")
    return str(value)


def download_collection_asset(
    url: str,
    workspace: Path,
    *,
    ffmpeg_path: str,
    fallback_format,
    forced_format: str | None = None,
    check_canceled: Callable[[], None],
    local: Path | None = None,
) -> PreparedCollectionAsset:
    """Preserve JPEG/PNG sources and convert other image formats as configured. ``local`` is the file of a picture
    VODLoft keeps itself, which ``url`` names, such as one the user gave a custom collection."""
    if local is None and not url.startswith(("http://", "https://")):
        raise ValueError("Collection artwork requires an HTTP(S) URL")
    check_canceled()
    workspace.mkdir(parents=True, exist_ok=True)
    source = workspace / "source.image"
    if local is not None:
        if local.stat().st_size > MAX_ASSET_BYTES:
            raise ValueError("Collection artwork exceeds the 20 MiB limit")
        shutil.copyfile(local, source)
    else:
        _fetch(url, source, check_canceled)
    return _prepared(
        source, workspace, ffmpeg_path=ffmpeg_path, fallback_format=fallback_format, forced_format=forced_format,
        check_canceled=check_canceled,
    )


def _fetch(url: str, source: Path, check_canceled: Callable[[], None]) -> None:
    with requests.get(url, stream=True, timeout=(5, 30)) as response:
        response.raise_for_status()
        if not response.headers.get("Content-Type", "").lower().startswith("image/"):
            raise ValueError("The collection artwork response was not an image")
        if int(response.headers.get("Content-Length", "0")) > MAX_ASSET_BYTES:
            raise ValueError("Collection artwork exceeds the 20 MiB limit")
        size = 0
        with source.open("wb") as output:
            for chunk in response.iter_content(64 * 1024):
                check_canceled()
                size += len(chunk)
                budget.spend(len(chunk))
                if size > MAX_ASSET_BYTES:
                    raise ValueError("Collection artwork exceeds the 20 MiB limit")
                output.write(chunk)


def _prepared(
    source: Path, workspace: Path, *, ffmpeg_path: str, fallback_format, forced_format: str | None,
    check_canceled: Callable[[], None],
) -> PreparedCollectionAsset:
    check_canceled()
    source_format = _source_image_format(source)
    output_format = _output_format(
        forced_format
        or (source_format if source_format in _NATIVE_FORMATS else fallback_format)
    )
    destination = workspace / f"asset.{output_format}"
    command = [
        ffmpeg_path,
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        str(source),
        "-frames:v",
        "1",
    ]
    if output_format == "jpg":
        command.extend(("-q:v", "2"))
    else:
        command.extend(("-c:v", "png"))
    command.extend(("-update", "1", "-y", str(destination)))
    subprocess.run(
        command,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=45,
    )
    check_canceled()
    if not destination.is_file() or not 0 < destination.stat().st_size <= MAX_ASSET_BYTES:
        raise ValueError(f"Collection artwork could not be converted to a bounded {output_format.upper()} image")
    return PreparedCollectionAsset(destination, source_format, output_format)


def publish_collection_asset(
    source: Path, target: Path, *, download_root: Path, expected_hash: str | None,
    check_canceled: Callable[[], None],
) -> None:
    """Copy to the target filesystem, then replace only the observed version."""
    target = safe_asset_path(download_root, target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".vodloft-artwork-", suffix=".tmp", dir=target.parent, delete=False) as output:
            temporary = Path(output.name)
            with source.open("rb") as incoming:
                shutil.copyfileobj(incoming, output)
            output.flush()
            os.fsync(output.fileno())
        check_canceled()
        safe_asset_path(download_root, target)
        if asset_file_hash(target) != expected_hash:
            raise ArtworkConflict(f"Artwork changed during download and was left untouched: {target}")
        if expected_hash is None:
            try:
                os.link(temporary, target)
            except FileExistsError as exc:
                raise ArtworkConflict(f"Artwork appeared during download: {target}") from exc
            except OSError:
                # Some network shares and exFAT have no hard links: create the file only if it is not there, and copy.
                _copy_new(temporary, target)
            temporary.unlink()
        else:
            os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _copy_new(source: Path, target: Path) -> None:
    """Copy ``source`` to ``target``, which must not exist yet, so a file that appeared meanwhile is never overwritten."""
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as exc:
        raise ArtworkConflict(f"Artwork appeared during download: {target}") from exc
    try:
        with os.fdopen(descriptor, "wb") as output, source.open("rb") as incoming:
            shutil.copyfileobj(incoming, output)
            output.flush()
            os.fsync(output.fileno())
    except BaseException:
        target.unlink(missing_ok=True)
        raise
