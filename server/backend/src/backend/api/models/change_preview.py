"""What a change would do before it is made, as every preview answers it (``backend.services.change_preview``)."""
from __future__ import annotations

from typing import Optional

from pydantic import Field

from backend.api.models.base import ResponseBase
from backend.api.models.source import NamesAPIRead
from backend.types.move_cause_types import MoveCauseOrigin, MoveCauseValue


class BusyAPIRead(ResponseBase):
    """What a preview waits for before it can say what the change does."""

    text: str
    operation_id: Optional[str] = None
    """The task it waits for, when it waits for one, so the form can show its steps."""


class VideosAPIRead(ResponseBase):
    count: int = 0
    examples: list[str] = Field(default_factory=list)
    """Their titles, newest first."""


class DeletedFileAPIRead(ResponseBase):
    """A downloaded file that a change deletes."""

    title: str
    path: str


class FilesDeletedAPIRead(VideosAPIRead):
    profiles: list[str] = Field(default_factory=list)
    """The Local Media Profiles their files are in."""
    files: list[DeletedFileAPIRead] = Field(default_factory=list)
    """Every file, newest first."""


class MovedFileAPIRead(ResponseBase):
    """A downloaded file that gets another path."""

    title: str
    from_path: str
    to_path: Optional[str] = None
    """None when only doing it tells, such as with a custom index."""


class MovedPartAPIRead(ResponseBase):
    """The videos of one list that move to another season of their collection."""

    label: str
    """What they are of, such as the list that holds them in their new season."""
    names: NamesAPIRead
    count: int
    to_season: str
    examples: list[str]
    """The titles of the videos, newest first."""
    files_moved: int = 0
    """Downloaded files that get another path in their new season."""
    files: list[MovedFileAPIRead] = Field(default_factory=list)
    """Those files, with the path each has now and gets, newest first."""


class RenamedFilesAPIRead(ResponseBase):
    """The downloaded files of one collection that get another path where they are."""

    collection: str
    count: int
    files: list[MovedFileAPIRead] = Field(default_factory=list)


class IdentificationChangeAPIRead(ResponseBase):
    """One episode that gets a new number."""

    title: str
    before: str
    after: str


class ProfileFilesChangeAPIRead(ResponseBase):
    name: str
    files_renamed: int
    metadata_rewritten: int


class DownloadProfileChangeAPIRead(ResponseBase):
    name: str
    removed: int = 0
    """Downloads on disk the profile's cleanup would delete, which it would not have before."""
    removed_titles: list[str] = Field(default_factory=list)
    """Their episodes' titles, newest first."""
    no_longer_wanted: int = 0
    """Other downloads on disk the profile's filters would leave out; they stay until someone deletes them."""
    newly_wanted: int = 0


class EffectsAPIRead(ResponseBase):
    """What a change does, by category, in the order the UI shows them. A category it does not touch is empty."""

    new_seasons: list[str] = Field(default_factory=list)
    deleted_seasons: list[str] = Field(default_factory=list)
    moved: list[MovedPartAPIRead] = Field(default_factory=list)
    already_waiting: VideosAPIRead = Field(default_factory=VideosAPIRead)
    renumbered: list[IdentificationChangeAPIRead] = Field(default_factory=list)
    """Every episode that gets a new number, newest first."""
    renamed: list[RenamedFilesAPIRead] = Field(default_factory=list)
    profile_files: list[ProfileFilesChangeAPIRead] = Field(default_factory=list)
    downloads: list[DownloadProfileChangeAPIRead] = Field(default_factory=list)
    joining: int = 0
    joining_unknown: int = 0
    leaving: VideosAPIRead = Field(default_factory=VideosAPIRead)
    extra: VideosAPIRead = Field(default_factory=VideosAPIRead)
    deleted_files: FilesDeletedAPIRead = Field(default_factory=FilesDeletedAPIRead)


class MoveCauseAPIRead(ResponseBase):
    """One setting change that causes the change, as it was and is now. The UI shows it in the words of its origin,
    such as the options of the Seasons dialog."""

    origin: MoveCauseOrigin
    setting: str
    before: MoveCauseValue
    after: MoveCauseValue
    subject_id: Optional[int] = None
    """For a setting of one thing in the collection, such as one of its lists: that thing."""
    subject_title: Optional[str] = None


class ChangePreviewAPIRead(ResponseBase):
    """What a change would do. Each kind of change adds what only it says; saving it sends ``fingerprint`` back, and is
    refused with 409 when the change would now do something else."""

    effects: EffectsAPIRead = Field(default_factory=EffectsAPIRead)
    causes: list[MoveCauseAPIRead] = Field(default_factory=list)
    busy: Optional[BusyAPIRead] = None
    """What the preview waits for; the effects are empty meanwhile."""
    replaces: list[str] = Field(default_factory=list)
    """The ids of the work saving stops, and starts again with what the change needs."""
    no_room: Optional[str] = None
    """Why saving is refused: the files moving to another disk do not fit there."""
    fingerprint: str = ""
