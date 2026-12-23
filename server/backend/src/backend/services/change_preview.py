"""What a change would do before it is made, in one shape for every preview.

Each form that changes the library asks for a preview before it saves: the Seasons dialog, the Move dialog, a change
of identification, a Local Media Profile's new output template, moving downloads to another profile. Each works out
its change its own way, on its own copy of what it changes, because those calculations differ wildly. What it finds,
it says in the same categories (``Effects``): seasons made and removed, videos that move to another season, episodes
that get a new number, files renamed and rewritten, Download Profiles that download or delete more or less, videos that
join or leave, and files deleted. The UI shows each category the same way wherever it comes from.

A preview also says what it waits for (``Busy``), the work saving stops (``replaces``) and the setting changes that
caused it (``causes``). Its ``fingerprint`` sums up what matters in the change: saving sends it back, and the save
refuses (``check_unchanged``) when it would now delete something else than the user saw, or do far more or less, so
the form shows the new preview and asks again. Small changes that lose nothing, such as a new video that moves along,
never refuse a save, so a collection that keeps changing can still be saved.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace

from backend.services.download_options import file_changes, may_give_path
from backend.services.errors import ServiceError
from config.settings.submodels import FileChanges
from backend.types.move_cause_types import MoveCause
from sources import Names


@dataclass(frozen=True)
class Busy:
    """What a preview waits for before it can say what the change does, such as a listing a saved change started."""

    text: str
    operation_id: str | None = None
    """The task it waits for, when it waits for one, so the form can show its steps."""


@dataclass(frozen=True)
class Videos:
    """Videos or episodes a change touches: how many, and their titles, newest first."""

    count: int = 0
    examples: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DeletedFile:
    """A downloaded file that a change deletes."""

    title: str
    """The episode's title."""
    path: str


@dataclass(frozen=True)
class FilesDeleted(Videos):
    """Downloaded files a change deletes, of the episodes it names."""

    profiles: list[str] = field(default_factory=list)
    """The Local Media Profiles the files are in, by name."""
    files: list[DeletedFile] = field(default_factory=list)
    """Every file, newest first."""


@dataclass(frozen=True)
class MovedFile:
    """A downloaded file that gets another path."""

    title: str
    """The episode's title."""
    from_path: str
    to_path: str | None
    """None when only doing it tells, such as with a custom index."""


@dataclass(frozen=True)
class MovedPart:
    """The videos of one list that move to another season of their collection."""

    label: str
    """What they are of, such as the list that holds them in their new season."""
    names: Names
    count: int
    to_season: str
    examples: list[str]
    """The titles of the videos, newest first."""
    files_moved: int = 0
    """Downloaded files that get another path in their new season."""
    files: list[MovedFile] = field(default_factory=list)
    """Those files, with the path each has now and gets, newest first."""


@dataclass(frozen=True)
class RenamedFiles:
    """The downloaded files of one collection that get another path, without moving to another season."""

    collection: str
    """The collection's title."""
    count: int
    files: list[MovedFile] = field(default_factory=list)
    """Those files, newest first."""


@dataclass(frozen=True)
class IdentificationChange:
    """One episode that gets a new number."""

    title: str
    before: str
    after: str


@dataclass(frozen=True)
class ProfileFilesChange:
    """What a change does to one Local Media Profile's files."""

    name: str
    files_renamed: int
    metadata_rewritten: int
    """Files whose tags or NFO are written again: every downloaded file of a profile that keeps metadata."""
    renamed_in_folder: bool = False
    """Each of its renamed files keeps its folder, so renaming it does not move it."""


@dataclass(frozen=True)
class DownloadProfileChange:
    """What a change does to what one Download Profile downloads and keeps."""

    name: str
    removed: int = 0
    """Downloads on disk its cleanup would delete, which it would not have before."""
    removed_titles: list[str] = field(default_factory=list)
    """Their episodes' titles, newest first."""
    no_longer_wanted: int = 0
    """Other downloads on disk its filters would leave out; they stay until someone deletes them."""
    newly_wanted: int = 0
    """Episodes it would download that it does not download now."""


@dataclass(frozen=True)
class Effects:
    """What a change does, by category, in the order the UI shows them. A category the change does not touch stays
    empty."""

    new_seasons: list[str] = field(default_factory=list)
    deleted_seasons: list[str] = field(default_factory=list)
    moved: list[MovedPart] = field(default_factory=list)
    """Videos that move to another season, with their files."""
    already_waiting: Videos = field(default_factory=Videos)
    """Of those, the downloads that already waited to move before this change, such as after a creator moved a video
    to another list."""
    renumbered: list[IdentificationChange] = field(default_factory=list)
    """Every episode that gets a new number, newest first."""
    renamed: list[RenamedFiles] = field(default_factory=list)
    """Downloaded files that get another path where they are, such as under a new output template, by collection."""
    profile_files: list[ProfileFilesChange] = field(default_factory=list)
    """What the change does to each Local Media Profile's files: renamed, and their metadata written again."""
    downloads: list[DownloadProfileChange] = field(default_factory=list)
    joining: int = 0
    """New videos that join the collection. What each Download Profile downloads of them is in ``downloads``."""
    joining_unknown: int = 0
    """Of those, the ones VODLoft could not look up yet, so it cannot tell whether a Download Profile downloads them."""
    leaving: Videos = field(default_factory=Videos)
    """Videos that leave the collection."""
    extra: Videos = field(default_factory=Videos)
    """Second episodes of a video that stays in another season, which go."""
    deleted_files: FilesDeleted = field(default_factory=FilesDeleted)

    def allowed_by(self, rules: FileChanges) -> Effects:
        """These effects without what the Downloaded files setting (``rules``) does not let VODLoft do to downloaded
        files: a file only gets the new path it may be given, and the others keep theirs, as a new place then only
        applies to new downloads. No metadata is written into files where it may not write into them, and nothing is
        deleted where it may not delete."""
        if rules.moves and rules.rewrites and rules.deletes:
            return self
        profile_files = [
            replace(
                change,
                files_renamed=(
                    change.files_renamed if rules.moves or (rules.renames and change.renamed_in_folder) else 0
                ),
                metadata_rewritten=change.metadata_rewritten if rules.rewrites else 0,
            )
            for change in self.profile_files
        ]
        return replace(
            self,
            moved=[replace(part, **_given_paths(part.files, part.files_moved, "files_moved")) for part in self.moved],
            renamed=[
                renamed for files in self.renamed
                if (renamed := replace(files, **_given_paths(files.files, files.count, "count"))).count
            ],
            profile_files=[change for change in profile_files if change.files_renamed or change.metadata_rewritten],
            **({} if rules.deletes else {
                "deleted_files": FilesDeleted(),
                "downloads": [replace(change, removed=0, removed_titles=[]) for change in self.downloads],
            }),
        )

    def fingerprint(self) -> str:
        """A short sum of what matters in the change the user agreed to. The same change sums the same, so a save can
        tell whether it would now do something the user did not see.

        Losses count exactly: the downloaded files it deletes, the seasons it removes and the downloads a Download
        Profile's cleanup then deletes. Everything else only counts by its order of size (none, a few, dozens,
        hundreds, ...): what moves, gets a new number or name, and what joins. A collection keeps changing, such as
        when VODLoft finds a new video, and a save that moves one file more than the user saw loses nothing; refusing
        it would refuse a save again and again. A move of three files that became three hundred is refused."""
        moved = sum(part.count for part in self.moved)
        agreed = {
            "deleted_seasons": sorted(self.deleted_seasons),
            "deleted_files": [self.deleted_files.count, sorted(self.deleted_files.examples)],
            "removed": sorted((change.name, change.removed) for change in self.downloads if change.removed),
            "moved": _size(moved),
            "renumbered": _size(len(self.renumbered)),
            "renamed": _size(sum(files.count for files in self.renamed)),
            "joining": _size(self.joining),
            "downloaded": sorted((change.name, _size(change.newly_wanted)) for change in self.downloads if change.newly_wanted),
            "leaving": _size(self.leaving.count),
        }
        text = json.dumps(agreed, sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def _given_paths(files: list[MovedFile], count: int, counted: str) -> dict:
    """Of these files, which ``count`` counts, the ones VODLoft may give their new path now (``may_give_path``, which
    saving asks too)."""
    kept = [file for file in files if file.to_path is not None and may_give_path(file.from_path, file.to_path)]
    # The list holds only the newest few hundred: the others are estimated to be like the listed ones.
    return {"files": kept, counted: len(kept) if not files or len(files) >= count else round(count * len(kept) / len(files))}


def _size(count: int) -> int:
    """How big a count is, by its order of size: 0 for none, 1 for up to nine, 2 for dozens, 3 for hundreds."""
    return len(str(count)) if count else 0


@dataclass(frozen=True, kw_only=True)
class ChangePreview:
    """What a change would do, for the form to show before it saves. Each kind of change adds what only it says."""

    effects: Effects = field(default_factory=Effects)
    causes: list[MoveCause] = field(default_factory=list)
    """The setting changes that cause it, each as it was and as it becomes."""
    busy: Busy | None = None
    """What the preview waits for; the effects are empty meanwhile."""
    replaces: list[str] = field(default_factory=list)
    """The ids of the work on what changes that saving stops, and starts again with what the change needs."""
    no_room: str | None = None
    """Why saving is refused: the files moving to another disk do not fit there."""

    def __post_init__(self) -> None:
        # Every kind of change builds its preview here, so each shows only what the Downloaded files setting lets
        # VODLoft do; saving asks the same questions where it touches files.
        rules = file_changes()
        object.__setattr__(self, "effects", self.effects.allowed_by(rules))
        if not rules.moves:
            # Files stay on their disk, so none needs room on another.
            object.__setattr__(self, "no_room", None)

    @property
    def fingerprint(self) -> str:
        return self.effects.fingerprint()


class PreviewChanged(ServiceError):
    """A save that would now do something else that matters than the preview the user agreed to showed."""

    def __init__(self) -> None:
        super().__init__(
            "What saving does changed since you looked, such as what it deletes. Check it again before you save.",
            status_code=409, kind="preview_changed",
        )


def check_unchanged(shown: str | None, preview: ChangePreview) -> None:
    """Refuse a save that would now do something else that matters than the preview the user saw (``shown``, its
    fingerprint) said: delete other files, or do far more or less (``Effects.fingerprint``). A save that names no
    preview, such as from a script, is not checked. Nor is one whose preview waits for VODLoft: the save itself refuses
    or replaces that work, as it does without a preview."""
    if shown is None or preview.busy is not None:
        return
    if preview.fingerprint != shown:
        raise PreviewChanged()
