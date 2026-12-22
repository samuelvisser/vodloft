"""Every kind of thing VODLoft tells you about, in one registry.

VODLoft tells you things in two ways. A **state** is true until someone fixes or answers it, such as a destination
that keeps failing: Home shows it under Needs attention while it is open. An **event** happened once, such as a
finished download: rules send it as a message. Both are kinds in this registry, and each kind's severity sets where
it goes by default. A state that opens also sends an event of the same kind, so every rule can hear about it. An event for one person,
such as how an action they started ended, also shows to them as a toast.

Messages and Home both read their kinds from here, and so can workers and endpoints.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping

from backend.security.access import Access, Area, Level


class Severity(StrEnum):
    PROBLEM = "problem"
    """Something is broken and stays broken until someone acts."""
    NEEDS_YOU = "needs_you"
    """Nothing is broken, but VODLoft waits for a choice."""
    TIP = "tip"
    """Advice VODLoft has, such as collections to group under a creator. Nothing waits for it."""
    NEWS = "news"
    """Something went as it should. Never a Home alert."""


class Shape(StrEnum):
    STATE = "state"
    """Stored while it is true: Home shows it until it resolves or is put off."""
    EVENT = "event"
    """Happened once: rules send it, and nothing resolves it."""


class Tone(StrEnum):
    """How a message looks where it arrives, such as Apprise's success or failure styling."""

    SUCCESS = "success"
    FAILURE = "failure"
    INFO = "info"


class Happening(StrEnum):
    EPISODE_DOWNLOADED = "episode_downloaded"
    EPISODE_REPLACED = "episode_replaced"
    EPISODE_DELETED = "episode_deleted"
    DOWNLOAD_FAILED = "download_failed"
    NEW_EPISODES = "new_episodes"
    SIGN_IN_NEEDED = "sign_in_needed"
    TASK_FAILING = "task_failing"
    TASK_STUCK = "task_stuck"
    DESTINATION_FAILING = "destination_failing"
    DISK_ALMOST_FULL = "disk_almost_full"
    DISK_READ_ONLY = "disk_read_only"
    DOWNLOADS_NOT_OURS = "downloads_not_ours"
    ADOPTED_NOT_OURS = "adopted_not_ours"
    FILES_TO_DELETE = "files_to_delete"
    UPDATE_AVAILABLE = "update_available"
    QUICK_DOWNLOAD_FINISHED = "quick_download_finished"
    OPERATION_FINISHED = "operation_finished"
    OPERATION_FAILED = "operation_failed"
    IMPORT_SCANS_DONE = "import_scans_done"
    NEW_LISTS_FOUND = "new_lists_found"
    MOVES_WAITING = "moves_waiting"
    KEEP_QUESTION = "keep_question"
    CREATORS_TO_GROUP = "creators_to_group"
    NO_LOCAL_MEDIA_PROFILE = "no_local_media_profile"
    MOVIE_METADATA_FAILED = "movie_metadata_failed"
    ANY_PROBLEM = "any_problem"
    """For rules: every kind of problem."""
    ANY_NEEDS_YOU = "any_needs_you"
    """For rules: every kind of choice VODLoft waits for."""
    ANY_TIP = "any_tip"
    """For rules: every kind of tip."""
    EVERYTHING = "everything"
    """Only for a daily summary: everything that happened that day."""


@dataclass(frozen=True)
class HappeningDefinition:
    happening: Happening
    when: str
    """How a rule's sentence starts: "When <when> …"."""
    severity: Severity
    tone: Tone
    shape: Shape = Shape.EVENT
    collections: bool = False
    """Whether it belongs to a Collection, so a rule can choose which Collections."""
    actions: bool = False
    """Whether actions (media server refresh, webhook, script) can run on it."""
    personal: bool = False
    """Whether a person can choose it on their own page."""
    audience: tuple[Area, Level] = (Area.SETTINGS, Level.MANAGE)
    """Who may see an open state of it on Home: everyone with at least this level in this area."""
    may_put_off: bool = False
    """Whether the user may put an open state of it off for a while, or for good."""
    toast: bool = False
    """Whether it shows as a toast to the person it is for (``user_id``), once, wherever they have VODLoft open."""
    covers: Severity | None = None
    """For a rule only, never emitted: it stands for every kind of this severity, such as "any problem"."""

    @property
    def problem(self) -> bool:
        return self.severity == Severity.PROBLEM

    @property
    def can_remind(self) -> bool:
        """Whether what a rule hears about this can stay open on Home, so the rule can remind of it daily."""
        return self.shape == Shape.STATE or self.covers in (Severity.PROBLEM, Severity.NEEDS_YOU, Severity.TIP)

    def may_be_chosen_by(self, access: Access) -> bool:
        """Whether a person may choose it on their own page: what is about them, and what they may see on Home."""
        return self.personal or access.allows(*self.audience)


HAPPENINGS: tuple[HappeningDefinition, ...] = (
    HappeningDefinition(
        Happening.EPISODE_DOWNLOADED, "an episode is downloaded", Severity.NEWS, Tone.SUCCESS,
        collections=True, actions=True, personal=True,
    ),
    HappeningDefinition(
        Happening.EPISODE_REPLACED, "a download is replaced by a better version", Severity.NEWS, Tone.SUCCESS,
        collections=True, actions=True, personal=True,
    ),
    HappeningDefinition(
        Happening.EPISODE_DELETED, "a download is deleted", Severity.NEWS, Tone.INFO, collections=True, actions=True,
    ),
    HappeningDefinition(
        Happening.DOWNLOAD_FAILED, "a download fails after its retries", Severity.PROBLEM, Tone.FAILURE, Shape.STATE,
        collections=True, audience=(Area.MANAGED_DOWNLOADS, Level.VIEW),
    ),
    HappeningDefinition(
        Happening.NEW_EPISODES, "new episodes are found but not downloaded", Severity.NEWS, Tone.INFO,
        collections=True, personal=True,
    ),
    HappeningDefinition(
        Happening.SIGN_IN_NEEDED, "a sign-in expires or a site wants cookies", Severity.PROBLEM, Tone.FAILURE,
        Shape.STATE, audience=(Area.SOURCES, Level.MANAGE),
    ),
    HappeningDefinition(
        Happening.NO_LOCAL_MEDIA_PROFILE, "there is no Local Media Profile", Severity.PROBLEM, Tone.FAILURE,
        Shape.STATE, audience=(Area.LOCAL_MEDIA_PROFILES, Level.MANAGE),
    ),
    HappeningDefinition(
        Happening.MOVIE_METADATA_FAILED, "a movie's metadata lookup fails", Severity.PROBLEM, Tone.FAILURE,
        Shape.STATE, audience=(Area.LIBRARY, Level.VIEW),
    ),
    HappeningDefinition(
        Happening.TASK_FAILING, "a task keeps failing", Severity.PROBLEM, Tone.FAILURE, Shape.STATE,
        audience=(Area.TASKS, Level.VIEW),
    ),
    HappeningDefinition(
        Happening.TASK_STUCK, "work that holds up all other work stops making progress", Severity.PROBLEM,
        Tone.FAILURE, Shape.STATE, audience=(Area.TASKS, Level.VIEW),
    ),
    HappeningDefinition(
        Happening.DESTINATION_FAILING, "a destination keeps failing", Severity.PROBLEM, Tone.FAILURE, Shape.STATE,
    ),
    HappeningDefinition(
        Happening.DISK_ALMOST_FULL, "the disk is almost full", Severity.PROBLEM, Tone.FAILURE, Shape.STATE,
    ),
    HappeningDefinition(
        Happening.DISK_READ_ONLY, "a download disk is read-only", Severity.PROBLEM, Tone.FAILURE, Shape.STATE,
    ),
    HappeningDefinition(
        Happening.DOWNLOADS_NOT_OURS, "VODLoft can't change some of its downloads", Severity.PROBLEM, Tone.FAILURE,
        Shape.STATE,
    ),
    HappeningDefinition(
        Happening.ADOPTED_NOT_OURS, "VODLoft can't change some of the files it adopted", Severity.TIP, Tone.INFO,
        Shape.STATE, may_put_off=True,
    ),
    HappeningDefinition(
        Happening.FILES_TO_DELETE, "VODLoft leaves files for me to delete", Severity.TIP, Tone.INFO, Shape.STATE,
        may_put_off=True,
    ),
    HappeningDefinition(Happening.UPDATE_AVAILABLE, "a VODLoft update is out", Severity.NEWS, Tone.INFO),
    HappeningDefinition(
        Happening.QUICK_DOWNLOAD_FINISHED, "my Quick download finishes", Severity.NEWS, Tone.SUCCESS, personal=True,
        toast=True,
    ),
    HappeningDefinition(
        Happening.OPERATION_FINISHED, "an action I started finishes", Severity.NEWS, Tone.SUCCESS, personal=True,
        toast=True,
    ),
    HappeningDefinition(
        Happening.OPERATION_FAILED, "an action I started fails", Severity.PROBLEM, Tone.FAILURE, personal=True,
        toast=True,
    ),
    HappeningDefinition(
        Happening.IMPORT_SCANS_DONE, "the file scans of my import are done", Severity.NEWS, Tone.INFO, personal=True,
        toast=True,
    ),
    HappeningDefinition(
        Happening.NEW_LISTS_FOUND, "a collection finds a new playlist", Severity.NEEDS_YOU, Tone.INFO, Shape.STATE,
        collections=True, personal=True, audience=(Area.LIBRARY, Level.MANAGE),
    ),
    HappeningDefinition(
        Happening.MOVES_WAITING, "downloads wait to be moved to another season", Severity.NEEDS_YOU, Tone.INFO,
        Shape.STATE, collections=True, personal=True, audience=(Area.LIBRARY, Level.MANAGE),
    ),
    HappeningDefinition(
        Happening.KEEP_QUESTION, "a downloaded episode leaves its Source", Severity.NEEDS_YOU, Tone.INFO, Shape.STATE,
        collections=True, personal=True, audience=(Area.MANAGED_DOWNLOADS, Level.VIEW),
    ),
    HappeningDefinition(
        Happening.CREATORS_TO_GROUP, "collections can be grouped under their creator", Severity.TIP, Tone.INFO,
        Shape.STATE, audience=(Area.LIBRARY, Level.MANAGE), may_put_off=True,
    ),
    HappeningDefinition(
        Happening.ANY_PROBLEM, "any problem happens", Severity.PROBLEM, Tone.FAILURE, collections=True, personal=True,
        covers=Severity.PROBLEM,
    ),
    HappeningDefinition(
        Happening.ANY_NEEDS_YOU, "VODLoft needs a choice", Severity.NEEDS_YOU, Tone.INFO, collections=True,
        personal=True, covers=Severity.NEEDS_YOU,
    ),
    HappeningDefinition(
        Happening.ANY_TIP, "VODLoft has a tip", Severity.TIP, Tone.INFO, personal=True, covers=Severity.TIP,
    ),
    HappeningDefinition(
        Happening.EVERYTHING, "anything happens", Severity.NEWS, Tone.INFO, collections=True, personal=True,
    ),
)
DEFINITIONS: Mapping[Happening, HappeningDefinition] = MappingProxyType(
    {definition.happening: definition for definition in HAPPENINGS}
)
