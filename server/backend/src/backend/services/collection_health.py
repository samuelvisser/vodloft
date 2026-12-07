"""The collection health check: VODLoft makes sure each collection is healthy by running every check below on it, every
night and whenever the user asks. The user can turn each check off (``checks_off``).

What a check finds is a state on Home's Needs attention (``backend.services.attention``): downloads that wait to be
moved, and lists that wait for the user's choice. VODLoft keeps those up to date as it works on a collection, such as
when it places its videos (``note_collection_health``). A check works out its kind of issue again from what the
collection holds and sets right what drifted. A new check is a ``HealthCheck`` added to ``CHECKS``, with a kind of its
own in ``HealthIssueKind`` and in the happenings registry.

The creators check is not about one collection: it finds the creator behind each collection that is in no creator
(``find_site_creator``), and suggests grouping the collections of a creator that has several
(``sync_creator_suggestions``). The user can put a suggestion off for a while or for good.
"""
from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.db.core import get_session, run_write_transaction, write_when_changed
from backend.db.models import AttentionState, Collection, CollectionList, CreatorAccount, Settings
from backend.services.attention import Found, open_state, resolve_others, resolve_state, sync_states
from backend.services.link_seasons import moved_episodes, section_list_names, seasons_plan
from backend.services.move_causes import clear_move_causes
from backend.services.sites import collection_site, collection_words
from backend.services.source_options import ytdlp_call_options
from backend.types.collection_health_types import HealthIssueKind
from backend.types.happenings import Happening
from backend.types.link_season_types import ListStatus
from backend.utils.helpers import name_in_text
from sources import Feature, Names, get_source

logger = logging.getLogger(__name__)

SUGGEST_FROM = 3
"""How many collections of one creator, in no creator yet, make a suggestion to group them."""


def _new_lists(s: Session, collection: Collection) -> list[CollectionList]:
    return list(s.scalars(select(CollectionList).where(
        CollectionList.collection_id == collection.id, CollectionList.status == ListStatus.NEW.value,
    ).order_by(CollectionList.id)))


def _moves(s: Session, collection: Collection) -> Found | None:
    count = len(moved_episodes(s, collection))
    if not count:
        return None
    episodes = collection_words(collection).episode
    return Found(
        f"{count} {episodes.singular if count == 1 else episodes.plural} to move in {name_in_text(collection.title)}",
        seasons_plan(collection), f"/collection/{collection.slug}?move=1", collection.id, {"count": count},
    )


def _new_lists_found(s: Session, collection: Collection) -> Found | None:
    found = _new_lists(s, collection)
    if not found:
        return None
    one = len(found) == 1
    lists = section_list_names(collection)
    season = collection_words(collection).season
    titles = [found_list.title for found_list in found]
    names = ", ".join(titles[:3]) + (f" and {len(titles) - 3} more" if len(titles) > 3 else "")
    return Found(
        f"New {lists.singular} for {name_in_text(collection.title)}" if one
        else f"{len(found)} new {lists.plural} for {name_in_text(collection.title)}",
        f"{names}. Choose in the collection's {season.plural} whether "
        f"{f'it becomes {season.a}' if one else f'they become {season.plural}'}.",
        f"/edit-collection/{collection.id}?seasons=1", collection.id, {"count": len(found), "lists": titles},
    )


@dataclass(frozen=True)
class HealthCheck:
    kind: HealthIssueKind
    happening: Happening
    title: str
    """What it checks, in words, for the task's summary, such as downloads to move."""
    find: Callable[[Session, Collection], Found | None]
    """What the collection holds that needs the user, if anything. Reading only."""


CHECKS: tuple[HealthCheck, ...] = (
    HealthCheck(HealthIssueKind.MOVES, Happening.MOVES_WAITING, "downloads to move", _moves),
    HealthCheck(HealthIssueKind.NEW_LISTS, Happening.NEW_LISTS_FOUND, "new lists to choose", _new_lists_found),
)
_HAPPENINGS = {
    **{check.kind: check.happening for check in CHECKS}, HealthIssueKind.CREATORS: Happening.CREATORS_TO_GROUP,
}
TITLES = {**{check.kind.value: check.title for check in CHECKS}, HealthIssueKind.CREATORS.value: "creators to group"}


def checks_off(s: Session) -> set[str]:
    """The checks the user turned off, by kind. Reading only."""
    off = s.scalar(select(Settings.health_checks_off).order_by(Settings.id).limit(1))
    return set(off or ())


def set_check(s: Session, kind: HealthIssueKind, on: bool) -> None:
    """Turn one check on or off. A check that is off finds nothing; the next run of the health check resolves what it
    found before.

    ``s`` is a write transaction's session."""
    row = s.scalars(select(Settings).order_by(Settings.id).limit(1)).first()
    if row is None:
        row = Settings()
        s.add(row)
    off = set(row.health_checks_off or ()) - {kind.value}
    if not on:
        off.add(kind.value)
        # What it found leaves Home at once.
        resolve_others(s, _HAPPENINGS[kind], set())
    row.health_checks_off = sorted(off)


def _subject(collection: Collection) -> str:
    return f"collection:{collection.id}"


def _open_of(s: Session, happening: Happening, subject: str) -> tuple | None:
    row = s.scalar(select(AttentionState).where(
        AttentionState.kind == happening.value, AttentionState.subject_key == subject,
        AttentionState.resolved_at.is_(None),
    ))
    return None if row is None else (row.title, row.body, dict(row.data or {}))


def note_collection_health(s: Session, collection: Collection) -> bool:
    """Open or resolve what every check that is on finds, and resolve what one that is off found. Returns whether
    that changed anything.

    ``s`` is a write transaction's session, or a read session that ``write_when_changed`` checks."""
    causes = list(collection.move_causes or ())
    return bool(_note_checks(s, collection)) or causes != list(collection.move_causes or ())


def note_new_lists(s: Session, collection: Collection) -> None:
    """Open or resolve the lists that wait for the user's choice, right after the collection stored what it found.

    ``s`` is a write transaction's session."""
    _note_checks(s, collection, [check for check in CHECKS if check.kind is HealthIssueKind.NEW_LISTS])


def _note_checks(
    s: Session, collection: Collection, checks: tuple[HealthCheck, ...] | list[HealthCheck] = CHECKS, *,
    tell: bool = True,
) -> list[str]:
    """Open or resolve what the checks find. Returns the kinds whose state changed. ``tell=False`` opens states
    without events."""
    off = checks_off(s)
    subject = _subject(collection)
    changed = []
    for check in checks:
        before = _open_of(s, check.happening, subject)
        found = None if check.kind.value in off else check.find(s, collection)
        if found is None:
            resolve_state(s, check.happening, subject)
            if check.kind is HealthIssueKind.MOVES and check.kind.value not in off:
                # Nothing waits for the Move action, so what made downloads wait is over.
                clear_move_causes(collection)
        else:
            open_state(
                s, check.happening, subject, title=found.title, body=found.body, url=found.url,
                collection_id=found.collection_id, data=found.data, tell=tell,
            )
        if _open_of(s, check.happening, subject) != before:
            changed.append(check.kind.value)
    return changed


@dataclass(frozen=True)
class CollectionHealth:
    """What the health check found on one collection, by the kinds of issue."""

    collection_id: int
    slug: str
    title: str
    needs_attention: list[str] = field(default_factory=list)
    corrected: list[str] = field(default_factory=list)
    """The kinds whose state was off, and is set right now."""

    @property
    def healthy(self) -> bool:
        return not self.needs_attention


def check_collection_health(collection_id: int, *, tell: bool = True) -> CollectionHealth | None:
    """Run every health check on the collection. None when the collection is gone. Takes the writer's turn only when
    a check found its state off. ``tell=False`` opens what it finds without messages, for a migration."""

    def work(s: Session) -> CollectionHealth | None:
        collection = s.get(Collection, collection_id)
        if collection is None:
            return None
        corrected = _note_checks(s, collection, tell=tell)
        subject = _subject(collection)
        needs = [check.kind.value for check in CHECKS if _open_of(s, check.happening, subject) is not None]
        return CollectionHealth(collection.id, collection.slug, collection.title, sorted(needs), corrected)

    return write_when_changed(work)


# --- Creators ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _CreatorLookup:
    collection_id: int
    source_key: str
    url: str


def _needs_creator_lookup(s: Session, collection_id: int) -> _CreatorLookup | None:
    """What looking up the creator behind the collection's link needs, or None when there is nothing to look up: it is
    in a creator, has no link of its own, was looked up for this link already, or its Site has no creators."""
    collection = s.get(Collection, collection_id)
    if (
        collection is None or collection.creator_id is not None or collection.sharing_url is None
        or collection.site_creator_url == collection.sharing_url
    ):
        return None
    site = collection_site(collection)
    if not site.creators or not get_source(collection.source_key).has(Feature.CREATORS):
        return None
    return _CreatorLookup(collection.id, collection.source_key, collection.sharing_url)


def find_site_creator(collection_id: int) -> bool:
    """Find the creator behind the collection's link at its Site, and store it, when the collection is in no creator
    and was not looked up for this link yet. Slow: it may ask the Site. Returns whether it looked one up. A lookup
    that fails is tried again on the next run."""
    session = get_session()
    try:
        lookup = _needs_creator_lookup(session, collection_id)
    finally:
        session.rollback()
        session.close()
    if lookup is None:
        return False
    try:
        with ytdlp_call_options(lookup.source_key):
            ref = get_source(lookup.source_key).creator_of(lookup.url)
    except Exception as exc:  # noqa: BLE001 - a Site that fails now is asked again on the next run
        logger.warning("Could not find the creator behind %s: %s", lookup.url, exc)
        return False

    def store(w: Session) -> None:
        collection = w.get(Collection, collection_id)
        if collection is None or collection.sharing_url != lookup.url:
            return
        collection.site_creator_ref, collection.site_creator_url = ref, lookup.url
        flag_modified(collection, "updated_at")

    run_write_transaction(store, concurrent=True)
    return True


def creator_subject(site_key: str, ref: str) -> str:
    return f"{site_key}:{ref}"


@dataclass(frozen=True)
class SuggestedCollection:
    slug: str
    title: str


def _suggested(s: Session) -> dict[tuple[str, str], list[Collection]]:
    rows = s.scalars(
        select(Collection).where(
            Collection.creator_id.is_(None), Collection.site_creator_ref.is_not(None),
            Collection.site_creator_url == Collection.sharing_url, Collection.site_key.is_not(None),
        ).order_by(Collection.title)
    ).all()
    groups: dict[tuple[str, str], list[Collection]] = {}
    for collection in rows:
        groups.setdefault((collection.site_key, collection.site_creator_ref), []).append(collection)
    return {key: collections for key, collections in groups.items() if len(collections) >= SUGGEST_FROM}


def _suggestion(s: Session, site_key: str, ref: str, collections: list[Collection]) -> Found:
    site = collection_site(collections[0])
    account = s.scalar(select(CreatorAccount).where(CreatorAccount.site_key == site_key, CreatorAccount.site_ref == ref))
    named = Counter(collection.author_name for collection in collections if collection.author_name).most_common(1)
    title = account.creator.title if account is not None else (named[0][0] if named else ref)
    titles = [collection.title for collection in collections]
    listed = f"{', '.join(titles[:3])} and {len(titles) - 3} more" if len(titles) > 3 else ", ".join(titles)
    creator: Names = site.creator_names
    return Found(
        f"Group {title}'s collections",
        f"{len(collections)} of your collections are by {title} on {site.name or site_key}, and in no "
        f"{creator.singular} yet: {listed}. "
        + (f"Add them to {account.creator.title} to keep your Library tidy." if account is not None
           else f"Group them under {title} to keep your Library tidy."),
        data={
            "siteKey": site_key, "ref": ref, "creator": title,
            "collections": [{"slug": collection.slug, "title": collection.title} for collection in collections],
        },
    )


def sync_creator_suggestions(s: Session) -> None:
    """Suggest grouping the collections of every creator that has several in no creator, as the collections stored
    their creator; resolve the suggestions that no longer hold. Nothing when the check is off.

    ``s`` is a write transaction's session, or a read session that ``write_when_changed`` checks."""
    found = {} if HealthIssueKind.CREATORS.value in checks_off(s) else {
        creator_subject(site_key, ref): _suggestion(s, site_key, ref, collections)
        for (site_key, ref), collections in _suggested(s).items()
    }
    sync_states(s, Happening.CREATORS_TO_GROUP, found)


def suggested_collections(s: Session, site_key: str, ref: str) -> list[Collection]:
    """The collections a suggestion would group, by title. Reading only."""
    return _suggested(s).get((site_key, ref), [])


__all__ = [
    "CHECKS", "SUGGEST_FROM", "TITLES", "CollectionHealth", "HealthCheck", "SuggestedCollection",
    "check_collection_health", "checks_off", "creator_subject", "find_site_creator", "note_collection_health",
    "note_new_lists",
    "set_check", "suggested_collections", "sync_creator_suggestions",
]
