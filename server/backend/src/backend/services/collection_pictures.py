"""The picture a user gives a custom collection of their own.

A custom collection has no link of its own, so no Site gives it a picture: it shows the picture of its default link
(``Collection.link_image_path``) until the user uploads one. VODLoft keeps the upload as a JPEG beside the thumbnails it
makes for videos, and stores ``thumbnails/<name>.jpg`` as the collection's square picture, which every place that shows
the collection already takes first.
"""
from __future__ import annotations

import logging
import secrets
import subprocess
import tempfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.core import get_session, run_write_transaction
from backend.db.models import Collection
from backend.services.errors import ServiceError
from backend.services.thumbnails import own_thumbnail_file, thumbnail_root
from config import get_settings

logger = logging.getLogger(__name__)

MAX_PICTURE_BYTES = 20 * 1024 * 1024
# Plenty for a podcast app's 3000 pixels square artwork, and it keeps a phone's photo from being kept at full size.
_MAX_SIDE = 3000
_PREFIX = "thumbnails/"


class CollectionNotFound(LookupError):
    pass


def _custom_collection(s: Session, collection_slug: str) -> Collection:
    collection = s.scalar(select(Collection).where(Collection.slug == collection_slug))
    if collection is None:
        raise CollectionNotFound("Collection not found")
    if collection.sharing_url is not None:
        raise ServiceError("Only a custom collection takes a picture of your own; this one shows its Site's", field="picture")
    return collection


def _as_jpeg(data: bytes) -> bytes:
    """The upload as a JPEG no larger than ``_MAX_SIDE`` on either side. ffmpeg reads it, so anything it can't read
    as a picture is refused."""
    if not data:
        raise ServiceError("Choose a picture to upload", field="picture")
    if len(data) > MAX_PICTURE_BYTES:
        raise ServiceError("The picture is larger than 20 MB", field="picture")
    with tempfile.TemporaryDirectory(prefix="vodloft-picture-") as workspace:
        source, target = Path(workspace) / "upload", Path(workspace) / "picture.jpg"
        source.write_bytes(data)
        command = [
            get_settings().download_settings.ffmpeg_path, "-nostdin", "-v", "error", "-protocol_whitelist", "file",
            "-i", str(source), "-frames:v", "1",
            "-vf", f"scale='min({_MAX_SIDE},iw)':'min({_MAX_SIDE},ih)':force_original_aspect_ratio=decrease",
            "-q:v", "2", "-update", "1", "-y", str(target),
        ]
        try:
            subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=45)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            logger.info("Could not read an uploaded collection picture: %s", exc)
            raise ServiceError("VODLoft can't read this file as a picture", field="picture") from exc
        if not target.is_file() or target.stat().st_size == 0:
            raise ServiceError("VODLoft can't read this file as a picture", field="picture")
        return target.read_bytes()


def own_picture_name(collection: Collection) -> str | None:
    """The file name of the picture the user gave a custom collection, which feeds and IPTV apps get at their own
    token's address, as they can't sign in; None when it has none."""
    picture = collection.thumbnail_square_path
    if collection.sharing_url is not None or not picture or not picture.startswith(_PREFIX + "collection-"):
        return None
    return picture.removeprefix(_PREFIX)


def remove_own_picture_file(picture: str | None) -> None:
    """Delete a picture the user uploaded once nothing points at it any more."""
    path = own_thumbnail_file(picture)
    if path is None or not path.name.startswith("collection-"):
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not delete the old collection picture %s: %s", path, exc)


def set_own_picture(collection_slug: str, data: bytes) -> None:
    """Make ``data``, a picture file, the custom collection's picture."""
    with get_session() as s:
        try:
            uuid = _custom_collection(s, collection_slug).uuid
        finally:
            s.rollback()
    jpeg = _as_jpeg(data)
    # A new name each time, so a browser or a podcast app never keeps showing the old picture.
    name = f"collection-{uuid[:36]}-{secrets.token_hex(4)}.jpg"
    root = thumbnail_root()
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_bytes(jpeg)

    def store(s: Session) -> str | None:
        collection = _custom_collection(s, collection_slug)
        old = collection.thumbnail_square_path
        collection.thumbnail_square_path = _PREFIX + name
        return old

    try:
        old = run_write_transaction(store, concurrent=True)
    except BaseException:
        (root / name).unlink(missing_ok=True)
        raise
    if old != _PREFIX + name:
        remove_own_picture_file(old)


def forget_own_picture(collection_slug: str) -> None:
    """The custom collection shows its default link's picture again."""
    def forget(s: Session) -> str | None:
        collection = _custom_collection(s, collection_slug)
        old = collection.thumbnail_square_path
        collection.thumbnail_square_path = None
        return old

    remove_own_picture_file(run_write_transaction(forget, concurrent=True))
