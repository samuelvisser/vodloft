"""An episode's type set by hand, such as a Daily Wire video its Site lists as an episode extra that is a normal episode.

An episode's type is the first part of its identifier (``ep``, ``ep-extra``, ``aux``, ``short``), and Download and
Stream profiles choose episodes by it. When its Site gets the type wrong, the user picks another on the episode's page.
VODLoft keeps that type instead of the Site's (``Episode.chosen_tag``) every time it numbers the episode again, and
remembers the Site's (``Episode.site_tag``), so picking that one again follows the Site once more.

A video in several seasons has an episode in each; they are one video, so they all get the type. Each gets the
identifier its collection's numbering gives that type (``Numbering.chosen``), and a type the numbering cannot give it,
such as a normal episode where The Daily Wire numbers the episodes and gives this video no number of its own, is
refused with the reason.

Picking a type is the user's own action, so the files move to their new names and get their new metadata straight
away, and the Download Profiles look at the episode again, as the preview showed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import Episode
from backend.db.models.media_download import MediaDownloadBase
from backend.services.change_preview import Busy, ChangePreview, Effects, IdentificationChange, check_unchanged
from backend.services.custom_indexes import request_collection_custom_index_reconciliation
from backend.services.download_options import file_changes
from backend.services.episode_identification import (
    collection_work, identification_changes, planned_download_changes, profile_file_changes,
)
from backend.services.episode_numbering import CountedNumbers, Numbering, identify
from backend.services.errors import NotFoundError, ServiceError
from backend.services.extra_indexes import number_extras
from backend.services.sites import collection_episode_tags, collection_site, collection_words
from backend.types.collection_types import EpisodeIdentifier
from backend.types.download_profile_types import EpIdType
from backend.utils.helpers import name_in_text
from sources import EpisodeTag, MAIN_TAG, get_source
from task_manager.events.transactional import queue_event
from task_manager.scheduler.db import TaskOperation
from task_manager.scheduler.transactional import queue_task_after_commit
from task_manager.scheduler.types import OperationStatus
from task_manager.tasks.helpers.episodes.events import queue_episode_identifier_changed_event
from task_manager.tasks.workers.download_profile_worker.event_adapter import DOWNLOAD_PROFILE_RUN_REQUESTED_EVENT

_FIELD = "tag"
_UPDATE_FILES_TASK_KEY = "update_outdated_files"
_ACTIVE = (OperationStatus.QUEUED.value, OperationStatus.RUNNING.value, OperationStatus.WAITING.value)
_EARLIEST = datetime.min.replace(tzinfo=timezone.utc)
_DOING = "changing its type"


@dataclass(frozen=True)
class EpisodeTypes:
    """The types an episode can be given on its page."""

    tag: str
    """Its type now."""
    site_tag: str
    """The type its Site gives it."""
    chosen: bool
    """Whether its type is set by hand."""
    choices: list[EpisodeTag]
    """The types it can get: its collection's, and an episode extra only where its Site numbers it as one."""


@dataclass(frozen=True, kw_only=True)
class EpisodeTypePreview(ChangePreview):
    """What giving an episode another type does: its effects are its new number, what that does to the files of each
    Local Media Profile and to what each Download Profile downloads."""

    tag: str
    refusal: str | None = None
    """Why the episode can't get that type, such as a numbering that only gives it an auxiliary number."""


@dataclass(frozen=True)
class _Plan:
    identifiers: dict[int, tuple[str, str]]
    """Episode id -> its identifier now and with the new type, for each episode of the video whose identifier changes."""
    refusal: str | None = None


def _episode(s: Session, episode_slug: str) -> Episode:
    episode = s.scalar(select(Episode).where(Episode.slug == episode_slug))
    if episode is None:
        raise NotFoundError("Episode")
    return episode


def _tag(identifier: str | None) -> str:
    return (identifier or "").partition(".")[0]


def _site_tag(episode: Episode) -> str:
    return episode.site_tag if episode.chosen_tag is not None and episode.site_tag else _tag(episode.episode_identifier)


def _same_video(s: Session, episode: Episode) -> list[Episode]:
    """Every episode of the episode's video in its collection, itself too: one in each season it is in."""
    return list(s.scalars(
        select(Episode)
        .where(
            Episode.collection_id == episode.collection_id,
            Episode.source_slug == episode.source_slug,
            Episode.part_of.is_(None),
        )
        .order_by(Episode.id)
    ))


def episode_types(s: Session, episode_slug: str) -> EpisodeTypes:
    """The types the episode can be given. Reading only."""
    episode = _episode(s, episode_slug)
    site_tag = _site_tag(episode)
    return EpisodeTypes(
        tag=_tag(episode.episode_identifier), site_tag=site_tag, chosen=episode.chosen_tag is not None,
        choices=[
            tag for tag in collection_episode_tags(episode.collection)
            if tag.key != EpIdType.EP_EXTRA.value or site_tag == EpIdType.EP_EXTRA.value
        ],
    )


def _published(episode: Episode) -> datetime:
    return episode.published_date or episode.went_live_date or episode.scheduled_date or episode.created_at or _EARLIEST


def _plan(s: Session, episode: Episode, tag: str) -> _Plan:
    """The identifiers the episodes of the video get as ``tag``, by the collection's numbering, and why it can't give
    them that type, if it can't."""
    collection = episode.collection
    words = collection_words(collection)
    if episode.part_of is not None:
        return _Plan({}, "A part of a split video has the type of its video.")
    tags = {choice.key: choice for choice in episode_types(s, episode.slug).choices}
    if tag not in tags:
        raise ServiceError(f"{name_in_text(collection.title)} has no {words.episode.plural} of this type.", field=_FIELD)
    copies = _same_video(s, episode)
    ids = {copy.id for copy in copies}
    taken = set(s.scalars(select(Episode.episode_identifier).where(
        Episode.collection_id == collection.id, Episode.id.not_in(ids),
    )))
    numbers = CountedNumbers(taken)
    identification = EpisodeIdentifier(collection.episode_identifier)
    site = collection_site(collection)
    source = get_source(collection.source_key)
    identifiers: dict[int, tuple[str, str]] = {}
    for copy in copies:
        if _tag(copy.episode_identifier) == tag:
            # It is of that type already, and keeps its number.
            taken.add(copy.episode_identifier)
            continue
        numbering = Numbering.of_stored(source, copy.episode_identifier, copy.site_number, _published(copy)).chosen(tag)
        if _without_own_number(identification, site, numbering):
            # A number of VODLoft's own would be one the Site gives a later episode, and every episode after it
            # would get the next one.
            return _Plan({}, _refusal(collection, site, numbering, tags[tag], "", tags))
        identifier = identify(identification, site, copy.season, numbering, taken, numbers)
        if _tag(identifier) != tag:
            return _Plan({}, _refusal(collection, site, numbering, tags[tag], identifier, tags))
        identifiers[copy.id] = (copy.episode_identifier, identifier)
    return _Plan(identifiers)


def _without_own_number(identification: EpisodeIdentifier, site, numbering: Numbering) -> bool:
    """Whether a normal episode would need a number its Site does not give it: where the collection numbers its
    episodes by the Site's own numbers, by number or by season."""
    return (
        numbering.main and site.show_numbers and numbering.number is None
        and identification is not EpisodeIdentifier.DATE_BASED
    )


def _refusal(collection, site, numbering: Numbering, wanted: EpisodeTag, identifier: str, tags) -> str:
    """Why the numbering can't give the episode the type wanted, and what it can be instead."""
    words = collection_words(collection)
    if _without_own_number(EpisodeIdentifier(collection.episode_identifier), site, numbering):
        auxiliary = tags.get(EpIdType.AUX.value)
        instead = f" It can be {auxiliary.names.a} instead." if auxiliary is not None else ""
        return (
            f"It can't be {wanted.names.a}: {name_in_text(collection.title)} numbers its {words.episode.plural} by "
            f"{site.name}'s own numbers, and {site.name} gives this one no number of its own.{instead}"
        )
    instead = tags.get(_tag(identifier))
    becomes = instead.names.a if instead is not None else "of another type"
    return f"It can't be {wanted.names.a}: another {words.episode.singular} already has its number, so it would be {becomes}."


def _busy(s: Session, episode: Episode) -> Busy | None:
    """The work that giving the episode another type waits for: VODLoft working on its collection's episodes or files,
    or a download of the episode itself."""
    work = collection_work(s, episode.collection, downloads=False)
    if work is not None:
        return Busy(work.refusal(_DOING), work.operation_id)
    downloading = s.scalar(select(TaskOperation.id).where(
        TaskOperation.kind == "media.download",
        TaskOperation.status.in_(_ACTIVE),
        TaskOperation.resource_id.in_(
            select(MediaDownloadBase.id).where(MediaDownloadBase.media_item_id.in_(
                [copy.id for copy in _same_video(s, episode)]
            ))
        ),
    ).limit(1))
    if downloading is not None:
        words = collection_words(episode.collection)
        return Busy(
            f"This {words.episode.singular} is downloading or waiting to download. Let it finish, or cancel it, "
            f"before {_DOING}."
        )
    return None


def preview_episode_type(s: Session, episode_slug: str, tag: str) -> EpisodeTypePreview:
    """What giving the episode, and the other episodes of its video, the type ``tag`` does. Reading only."""
    episode = _episode(s, episode_slug)
    collection = episode.collection
    plan = _plan(s, episode, tag)
    if plan.refusal is not None:
        return EpisodeTypePreview(tag=tag, refusal=plan.refusal)
    changes: list[IdentificationChange] = []
    changed = set(plan.identifiers)
    if changed:
        changes, _ = identification_changes(s, plan.identifiers)
    busy = _busy(s, episode)
    return EpisodeTypePreview(
        tag=tag,
        effects=Effects(
            renumbered=changes,
            profile_files=profile_file_changes(s, collection, changed, rewrites=changed) if changed else [],
            downloads=planned_download_changes(s, collection, {
                episode_id: after for episode_id, (_before, after) in plan.identifiers.items()
            }),
        ),
        busy=busy,
    )


def change_episode_type(w: Session, episode_slug: str, tag: str, *, fingerprint: str | None = None) -> None:
    """Give the episode, and the other episodes of its video, the type ``tag``, set by hand, or its Site's again; then
    move their files to their new names, write their new metadata and have the Download Profiles look at them again.
    Refused when it would now do something else than the preview the user agreed to showed. Runs in a write
    transaction."""
    episode = _episode(w, episode_slug)
    preview = preview_episode_type(w, episode_slug, tag)
    if preview.refusal is not None:
        raise ServiceError(preview.refusal, field=_FIELD)
    if preview.busy is not None:
        raise ServiceError(preview.busy.text, field=_FIELD)
    check_unchanged(fingerprint, preview)
    site_tag = _site_tag(episode)
    plan = _plan(w, episode, tag)
    outdated = False
    copies = _same_video(w, episode)
    for copy in copies:
        copy_site_tag = _site_tag(copy)
        copy.chosen_tag = None if tag == site_tag else tag
        copy.site_tag = copy_site_tag if copy.chosen_tag is not None else None
    for copy in copies:
        if copy.id not in plan.identifiers:
            continue
        before, after = plan.identifiers[copy.id]
        copy.episode_identifier = after
        if copy.downloads:
            copy.files_outdated = outdated = True
    w.flush()
    number_extras(w, episode.collection_id)
    for copy in copies:
        if copy.id in plan.identifiers:
            queue_episode_identifier_changed_event(
                w, episode=copy, old_episode_identifier=plan.identifiers[copy.id][0],
            )
    if outdated and file_changes().rewrites:
        queue_task_after_commit(w, def_key=_UPDATE_FILES_TASK_KEY, resource_type="system", resource_id=0)
    if plan.identifiers:
        request_collection_custom_index_reconciliation(w, episode.collection_id)
        queue_event(w, DOWNLOAD_PROFILE_RUN_REQUESTED_EVENT, {
            "resource_type": "collection", "resource_id": episode.collection_id,
        })
        queue_event(w, "collection.updated", {"resource_id": episode.collection_id, "id": episode.collection_id})
