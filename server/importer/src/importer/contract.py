"""What an importer hands the application: neutral descriptions, no database rows.

Every plan names things by the other program's own ids (``external_id``), so a
repeat import can find what an earlier run wrote. Nothing here is VODLoft's
model; the backend decides how each part becomes a Collection, a profile or a
download, and refuses what it can't apply.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from .uploads import UploadFile

Support = Literal["exact", "improved", "close", "unsupported"]
"""How well VODLoft keeps something of the other program: exactly; improved, where VODLoft fills in a value the other
program left empty, so new names differ from the old files without anything being lost; close; or not at all."""
SUPPORT_ORDER: dict[Support, int] = {"exact": 0, "improved": 1, "close": 2, "unsupported": 3}
"""Each support level by how much is lost, the least first: what holds parts of each level is as good as its worst."""


@dataclass(frozen=True)
class ImportWarning:
    """Something the person should know: what it was, and what the import did instead."""

    subject: str
    message: str
    support: Support = "unsupported"


@dataclass(frozen=True)
class ImportLocation:
    """Where the other program's data is, and where VODLoft sees its files."""

    database: Path
    """The other program's database, a private copy the importer may open for writing."""
    extras: Path | None = None
    """Extra files next to the database, such as yt-dlp option files."""
    folder: Path | None = None
    """The uploaded config folder itself, for files the importer reads where they are, such as saved metadata."""
    path_map: tuple[str, str] = ("/downloads", "/downloads")
    """A folder as the other program sees it, and the ``/downloads/…`` folder that is the same folder in VODLoft."""
    download_file: Callable[[str], Path | None] | None = None
    """The file VODLoft sees at a ``/downloads/…`` path, or None when there is none, for an importer that reads
    files in the download folders, such as ytdl-sub's download archives."""


@dataclass(frozen=True)
class CustomIndexPlan:
    key: str
    name: str
    keep_numbers: bool = False
    start: int = 1
    step: int = 1
    """The template reads the n-th number as ``start + (n - 1) * step``."""

    def ordinal(self, value: int) -> int | None:
        """Which number ``value`` is, as VODLoft stores it (1 and up), or None when it can't be one."""
        if self.step == 0:
            return None
        count, rest = divmod(value - self.start, self.step)
        return count + 1 if rest == 0 and count >= 0 else None


@dataclass(frozen=True)
class ProfilePlan:
    external_id: str
    name: str
    output_template: str | None
    """None when no valid VODLoft template could be made; the profile then needs attention."""
    custom_indexes: tuple[CustomIndexPlan, ...] = ()
    settings: dict[str, object] = field(default_factory=dict)
    """Local Media Profile fields by their VODLoft name, such as ``preferred_format``."""
    warnings: tuple[ImportWarning, ...] = ()
    original_template: str | None = None
    """The template as the other program had it."""
    report: tuple[str, ...] = ()
    """How the template and its options were converted, one line per part that is not exact."""
    support: Support = "exact"
    base_name: str | None = None
    """For a variant of another profile, such as a source's own template: that profile's name."""
    merged_from: tuple[str, ...] = ()
    """The other program's own profiles this one was merged from, by name; empty when it was not merged."""
    template_overrides: bool = False
    """Whether it holds Collections whose source overrides its profile's template, each with its own field values."""
    fields: tuple[str, ...] = ()
    """The custom collection fields the merged template reads; each Collection stores its own value."""
    kept_separate: str | None = None
    """Why this variant was not merged with the profile it is a variant of."""


@dataclass(frozen=True)
class PlaylistSeasonPlan:
    """A playlist of the channel a Collection is made from that is one of its seasons."""

    url: str
    title: str | None = None
    """The season's name, as the other program named it."""
    season_number: int | None = None
    """The season's number, as the other program numbered it; None lets VODLoft number it."""


@dataclass(frozen=True)
class CollectionPlan:
    external_id: str
    url: str
    title: str
    profile_external_id: str | None = None
    settings: dict[str, object] = field(default_factory=dict)
    """Collection fields by their VODLoft name, such as ``type``. ``custom_metadata`` holds custom
    collection fields by key, such as the folder a merged profile's template reads."""
    download_profile: dict[str, object] | None = None
    """Download Profile fields by their VODLoft name, or None for no Download Profile."""
    warnings: tuple[ImportWarning, ...] = ()
    assets: tuple[tuple[str, str], ...] = ()
    """Collection artwork and NFO files as (kind, path), such as ("poster", "/downloads/…/poster.jpg")."""
    added_at: datetime | None = None
    """When the other program added the collection, in UTC; None when it doesn't say."""
    link_seasons: tuple[PlaylistSeasonPlan, ...] = ()
    """Links that are seasons of the Collection of the channel at ``url``: its playlists, another channel or one
    video, the one that keeps a video several of them list first. Each adds the videos the channel does not have, so
    the Collection keeps what the other program had."""
    loose_season: PlaylistSeasonPlan | None = None
    """With ``link_seasons``: the season of the channel's videos in none of them, as the other program named and
    numbered it; None lets VODLoft name it."""
    artist_page: bool = False
    """``url`` is an artist's own page, such as a Bandcamp artist: VODLoft adds it as Add Collection does, with every
    album on the page a season of it, the ones to come too."""
    artist: str | None = None
    """For music: the artist it is by, as the other program names them."""
    creator: str | None = None
    """The creator the Collection joins with the other collections of its group, named as the other program names
    them: an artist's albums and music videos, such as albums on Bandcamp and music videos on YouTube, or the
    collections one subscription with links on several Sites becomes, one per Site."""
    links_only: bool = False
    """The Collection holds only what its ``link_seasons`` have and has no link of its own: the other program kept
    only these playlists, of no one channel. ``url`` is the first of them."""


FileKind = Literal["file", "suppressed", "missing"]


@dataclass(frozen=True)
class FilePlan:
    """An item the other program knew, and what VODLoft should record for it.

    ``file`` is a downloaded file to adopt at ``path``. ``suppressed`` is an
    item the other program was told not to download, which VODLoft won't
    download either. ``missing`` is an item whose file was deleted on purpose.
    """

    collection_external_id: str
    media_site_id: str
    path: str | None
    """A ``/downloads/…`` path, as VODLoft sees it."""
    kind: FileKind = "file"
    custom_index_values: dict[str, int] = field(default_factory=dict)
    """VODLoft's numbers (1 and up) for the profile's Custom Indexes."""
    title: str | None = None
    published: str | None = None
    kept: bool = False
    part: int | None = None
    """The file is this chapter of the video, counted from 1, for a collection that splits videos by chapter."""
    episode_values: dict[str, str] = field(default_factory=dict)
    """Template values the other program saved for the item, such as ``episode_uploader``, by VODLoft variable."""
    """The other program was told never to delete this file."""
    """When the item was published, as an ISO date or time."""


@dataclass(frozen=True)
class Reference:
    """Another record of the same plan, or a profile, by its kind and external id."""

    kind: str
    external_id: str


@dataclass(frozen=True)
class RecordPlan:
    """A record the other program keeps the way VODLoft does, such as a Daily Wire episode.

    An importer of a program that VODLoft shares its model with (WireLoft) hands
    over records instead of files to match: ``kind`` names VODLoft's record
    (``collection``, ``season``, ``episode`` …), ``values`` are its fields by
    VODLoft's names, and ``references`` point at other records of the plan,
    which the backend resolves to VODLoft's ids. ``identity`` holds the fields
    that find the same record when VODLoft already has it, such as a Daily
    Wire id, so it is linked instead of added twice.
    """

    kind: str
    external_id: str
    values: dict[str, object] = field(default_factory=dict)
    references: dict[str, Reference] = field(default_factory=dict)
    identity: dict[str, object] = field(default_factory=dict)
    metadata: dict[str, str] = field(default_factory=dict)
    """The record's own metadata rows, by key."""
    profile_metadata: tuple[tuple[str, str, str, str], ...] = ()
    """Metadata whose key names a profile, as (profile external id, key prefix, key suffix, value).

    The key is ``prefix + <VODLoft profile id> + suffix``, such as a Custom Index
    assignment ``custom_index.<id>.day``.
    """
    children: tuple["RecordPlan", ...] = ()
    """Records that only exist with this one, such as a download's history."""


@dataclass(frozen=True)
class SettingPlan:
    key: str
    value: object
    support: Support = "exact"
    note: str | None = None
    secret: bool = False
    """A sign-in or key: only applied when the person asks, and never shown."""


@dataclass(frozen=True)
class ImportPlan:
    importer: str
    profiles: tuple[ProfilePlan, ...] = ()
    collections: tuple[CollectionPlan, ...] = ()
    files: tuple[FilePlan, ...] = ()
    records: tuple[RecordPlan, ...] = ()
    """Records in the order they can be created: everything a record references comes before it."""
    settings: tuple[SettingPlan, ...] = ()
    warnings: tuple[ImportWarning, ...] = ()
    version: str | None = None
    """The other program's database version."""
    download_folder: str = "/downloads"
    """The other program's own download folder, which the path map pairs with a VODLoft folder."""
    probes: tuple[str, ...] = ()
    """Files the importer reads in the download folders, as the other program names them. They find the path
    map before the plan can list any files, such as ytdl-sub's download archives that list them."""


@runtime_checkable
class Importer(Protocol):
    key: str
    name: str
    upload_files: tuple["UploadFile", ...]
    """The files an upload of the other program's config folder takes."""
    database: str
    """The database inside the config folder, such as ``db/pinchflat.db``."""
    extras: str | None
    """The folder of extra files inside the config folder, or None."""
    site_key: str | None
    """The one Site the other program was made for, such as The Daily Wire's for WireLoft, or None for a program of
    many sites. Such an importer is offered only while its Site is added to VODLoft."""

    def read(self, location: ImportLocation) -> ImportPlan:
        """Describe everything at ``location`` that VODLoft can take over."""
        ...
