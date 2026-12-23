"""Index the episodes of a collection whose Source lists them (``Feature.EPISODE_LISTS``).

VODLoft keeps the seasons of a Source that has them, and makes one season per
upload year for a Source that does not. The collection's episode identification says
how its episodes are identified:

- Seasonal: the Source's episode number in its season, S02E05, or for a season
  per year the upload order within the year, S2024E01.
- Date-based: the upload date and time.
- Numbered: the upload order across the collection, 1, 2, 3.

Only episodes with the Source's main tag follow that scheme. Every other tag,
such as a YouTube Short, counts on its own across the collection: short.1, short.2.

A collection of a whole channel, on a Site with ``link_seasons``, can make the
channel's playlists, or an artist's albums, its link seasons: every one, or the
ones the user keeps on. A link season only takes videos the collection itself
lists, unless it adds the others too, so a video of another channel in it stays
out. The collection lists only the feeds of its channel it takes, and a video of
a feed it no longer takes leaves, unless a link season keeps it. A video in a link
season goes to that season, and a video in several of them to the one that comes
first. A video in none goes to the channel season, or to its season per year, as the
collection is set. Once a video has a file it stays where it is,
until the user moves it.

A collection of one list, such as a playlist or an album, has that list as its
one season, and numbers its videos in the list's order. Each collection checks
for duplicates among its own episodes only: another collection may have the same
video.

A collection that splits videos by chapter, at a Source with ``Feature.CHAPTERS``,
adds each new video with chapters as a season of its own, named after the video,
with an episode per chapter. Each part is downloaded on its own, as just its stretch
of the video, and otherwise is an episode like any other. A part stays where it is,
and keeps its own title and length.

A new episode is numbered after the episodes VODLoft already has, so existing
file names never change. Numbering follows upload order, so the episodes are
saved together once the Source has listed them all.

A Source with ``Feature.PENDING_CHECKS`` also lists upcoming and live videos.
VODLoft adds them with their status, unless their Site has that turned off, and
follows them until they are published. They are not downloaded before then.

A Source with ``Feature.CATALOGUE_REFRESH`` also keeps the episodes VODLoft
has up to date: their titles, descriptions and pictures, and whether the
Source still has them. An episode the Source no longer has keeps its
downloaded files and is not downloaded again until it is back.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db.models import Collection, Episode
from backend.db.core import run_write_transaction
from backend.services.collection_assets import update_collection_artwork_metadata
from backend.services.creator_tiers import keep_tiers, tiers_at_source
from backend.services.download_chapters import site_chapters
from backend.services.media_access import lock_refused, set_access
from backend.types.season_types import SeasonOrigin
from backend.services.collection_health import note_new_lists
from backend.services.season_order import arrange
from backend.services.season_state import EpisodeDraft, SeasonDraft, apply_state, load_state
from backend.services.source_options import ytdlp_call_options
from backend.services.sites import collection_site, site_record
from backend.services.link_seasons import (
    SeasonFinder, holds_only_link_seasons, list_lists, lists_own_link, numbered_in_list_order, own_feeds, section_list_names, place_in_link_seasons, give_links_pictures, link_seasons_on,
    save_lists,
)
from backend.services.episode_numbering import Numbering, identify
from backend.services.metadata_refresh import new_item_metadata_is_final
from backend.services.pending_episodes import adds_pending
from backend.services.removed_downloads import back_at_source, left_source
from backend.types.episode_types import PENDING_EPISODE_PUBLISH_STATUSES, EpisodePublishStatus
from backend.types.media_types import MediaType
from backend.types.collection_types import EpisodeIdentifier
from backend.utils.helpers import generate_uuid
from sources import Chapter, Feature, ItemRef, ListOrder, SeasonRef, Source, VideoDetails, get_source, site_for
from .episodes.events import queue_episode_status_events
from .progress import update_progress
from progress_plan import PlanTracker, StageSpec
from backend.types import work_weights
from backend.types.collection_contracts import collection_contract
from task_manager.tasks.media_download_operations import dispatch_queued_media_download_operations
from .locked_media import open_up
from .refreshed_metadata import apply_refreshed_details, check_upgrades_after_refresh

logger = logging.getLogger(__name__)

def _season_number(details: VideoDetails, fallback: datetime) -> int:
    if details.season is not None:
        return details.season.number
    return (details.published_at or fallback).year


def _order_key(details: VideoDetails, fallback: datetime):
    number = details.episode_number if details.episode_number is not None else 10**9
    return _season_number(details, fallback), number, details.published_at or fallback, details.slug


def _episode_slug(s: Session, collection: Collection, source_slug: str) -> str:
    """The Source's own slug, unless an episode of another collection already has it."""
    taken = s.scalar(select(func.count()).select_from(Episode).where(Episode.slug == source_slug))
    return f"{collection.slug}-{source_slug}" if taken else source_slug


def known_episode_slugs(s: Session, collection: Collection) -> frozenset[str]:
    """The videos the collection has, but for those its Site no longer has: a listing that has one again brings it
    back, and its Home page question goes with it."""
    return frozenset(s.scalars(select(Episode.video_slug).where(Episode.collection_id == collection.id)).all()) - frozenset(
        s.scalars(select(Episode.video_slug).where(
            Episode.collection_id == collection.id, Episode.removed_from_source.is_(True),
        )).all()
    )


def splits_chapters(collection: Collection) -> bool:
    """Whether the collection splits its new videos by chapter."""
    return collection.split_chapters and get_source(collection.source_key).has(Feature.CHAPTERS)


def with_chapters(source: Source, details: VideoDetails) -> VideoDetails:
    """A listed video with its chapters, looked up when the listing did not say."""
    if details.chapters is not None or details.publish_status in PENDING_EPISODE_PUBLISH_STATUSES:
        return details
    try:
        found = source.video_details(details.url)
    except Exception as exc:
        logger.info("Adding %s whole, because its chapters could not be looked up: %s", details.url, exc)
        return details
    return replace(details, chapters=found.chapters or ())


def listing_steps(s: Session, collection: Collection) -> list[StageSpec]:
    """The steps of listing the collection again and saving what is new, which its index reports as its plan. Reading
    only."""
    steps = []
    if collection.sharing_url is not None and lists_own_link(collection):
        known = s.scalar(select(func.count(Episode.id)).where(Episode.collection_id == collection.id)) or 0
        media = collection_contract(collection.type).media_names_on(collection_site(collection))
        steps.append(StageSpec(
            id="videos", code="list_videos", weight=max(work_weights.DEFAULT, known * work_weights.LIST_VIDEO),
            label=f"Listing the {media.plural} of {collection.title}", unit=f"new {media.plural}",
        ))
        if get_source(collection.source_key).looks_up_listed:
            # How many new videos there are to look up is only known once they are listed: the step weighs them then.
            steps.append(StageSpec(
                id="lookups", code="look_up_videos", weight=work_weights.DEFAULT,
                # The label already says what it counts, so its count is only how many of how many.
                label=f"Looking up the new {media.plural}",
            ))
    if link_seasons_on(collection):
        lists = section_list_names(collection).plural
        on = sum(1 for playlist in collection.lists if playlist.enabled)
        steps.append(StageSpec(
            id="lists", code="list_lists", weight=max(work_weights.DEFAULT, on * work_weights.LIST_LIST),
            label=f"Listing the {lists}", unit=lists,
        ))
    # How much is new is only known once it is listed.
    steps.append(StageSpec(id="save", code="save_episodes", weight=work_weights.DEFAULT, label="Saving what is new"))
    return steps


def _now_and_then(report: Callable[[int, int | None], None]) -> Callable[[int, int | None], None]:
    """``report``, at most about once a second, and always at the end: each report is a write."""
    last = 0.0

    def throttled(done: int, total: int | None) -> None:
        nonlocal last
        now = time.monotonic()
        if now - last < 1 and done != total:
            return
        last = now
        report(done, total)

    return throttled


def _list_new_episodes(
    s: Session, collection: Collection, source: Source, progress, plan: PlanTracker | None = None,
) -> list[VideoDetails]:
    title, url = collection.title, collection.sharing_url
    if url is None or not lists_own_link(collection):
        # Its link seasons say what it holds, so its own link is not listed.
        return []
    feeds = own_feeds(collection)
    split = splits_chapters(collection)
    known = known_episode_slugs(s, collection)
    # A Source with membership levels lists what the collection's level gives.
    membership = {"membership": collection.membership_level} if source.has(Feature.MEMBERSHIP_LEVELS) else {}
    # No transaction stays open while the Source looks videos up.
    s.rollback()
    found: list[VideoDetails] = []
    listing: dict = {}
    if plan is not None:
        plan.start("videos")
        media = collection_contract(collection.type).media_names_on(collection_site(collection))
        planned = {stage.id for stage in plan.snapshot().stages}
        # The listing step counts how many videos the listing has listed so far. A Source that looks the new ones up
        # after listing them says how many of how many it looked up, as a step of its own; from one that can't say,
        # the listing step counts the new videos it found.
        lookups = {"started": False}

        def to_lookups() -> None:
            if not lookups["started"]:
                lookups["started"] = True
                plan.complete("videos")
                plan.start("lookups")

        def on_listed(done: int, _total: int | None) -> None:
            # A Source that lists again once it looked videos up, such as for what its API leaves out, says so on
            # the step it is at.
            if lookups["started"] or not found:
                listed_so_far(done, _total)

        def on_looking_up(done: int, total: int) -> None:
            if "lookups" not in planned:
                return
            if not lookups["started"]:
                to_lookups()
                plan.reweigh("lookups", max(work_weights.DEFAULT, total * work_weights.LOOK_UP_VIDEO))
            looked_up_so_far(done, total)

        listed_so_far = _now_and_then(lambda done, _total: plan.progress(
            "lookups" if lookups["started"] else "videos", None, done=done, unit=f"{media.plural} listed",
        ))
        looked_up_so_far = _now_and_then(lambda done, total: plan.progress(
            "lookups", done / max(1, total), done=done, total=total, unit="",
        ))
        found_so_far = _now_and_then(
            lambda done, _total: plan.progress("videos", None, done=done, unit=f"new {media.plural}"),
        )
        listing = {"listed": on_listed, "looking_up": on_looking_up}
    else:
        update_progress(progress, None, f"Listing the episodes of '{title}' at {source.name}")
    for details in source.list_episodes(url, known=known, feeds=feeds, **membership, **listing):
        found.append(with_chapters(source, details) if split else details)
        if plan is not None:
            if not lookups["started"]:
                found_so_far(len(found), None)
            continue
        message = f"Found {len(found)} new {'episode' if len(found) == 1 else 'episodes'} of '{title}' at {source.name}"
        if progress:
            # A Source can't say how many episodes there are, so the count is shown instead of a percentage.
            progress.set(None, message, meta={"found": len(found)})
        else:
            update_progress(progress, None, message)
    if plan is not None:
        if "lookups" in planned:
            # Also when there was nothing new to look up.
            to_lookups()
            plan.progress("lookups", None, done=len(found), unit=f"new {media.plural}")
            plan.complete("lookups")
        else:
            plan.progress("videos", None, done=len(found), unit=f"new {media.plural}")
            plan.complete("videos")
    return found


def index_listed_collection(
    s: Session, *, collection_id: int, source: Source, progress=None, dry_run: bool = False, by_user: bool = False,
    plan: PlanTracker | None = None, first: bool = False,
) -> int:
    """Add the collection's new episodes, and put its videos in the seasons of the playlists that are seasons.
    Returns how many episodes were added, or would be added in a dry run. ``by_user`` says the user's own change
    asked for this listing, so the downloaded videos that leave the collection go with their files, as the user
    was told, rather than waiting for the Home page. ``plan``, with the steps of ``listing_steps``, follows how far
    it is, in place of ``progress``. ``first`` is the collection's first index."""
    collection = s.get(Collection, collection_id)
    if collection is None:
        return 0
    with ytdlp_call_options(source, *collection.ytdlp_option_texts, session=s):
        return _index_listed_collection(
            s, collection_id=collection_id, source=source, progress=progress, dry_run=dry_run, by_user=by_user,
            plan=plan, first=first,
        )


def _index_listed_collection(
    s: Session, *, collection_id: int, source: Source, progress, dry_run: bool, by_user: bool,
    plan: PlanTracker | None, first: bool,
) -> int:
    collection = s.get(Collection, collection_id)
    if collection is None:
        return 0
    title, site, url = collection.title, collection_site(collection), collection.sharing_url
    planned = {stage.id for stage in plan.snapshot().stages} if plan is not None else set()
    s.rollback()
    # A Source with several pictures of a collection, such as The Daily Wire's show pages, has them up to date.
    artwork = source.collection_artwork(url, first=first) if url is not None and not dry_run else None
    found = _list_new_episodes(s, collection, source, progress, plan if "videos" in planned else None)
    s.rollback()
    if dry_run:
        for details in found:
            logger.info("Dry run: would add %s (%s)", details.slug, details.title)
        return len(found)
    collection = s.get(Collection, collection_id)
    listing = None
    if collection is not None and link_seasons_on(collection):
        # The Site's own word for its lists, such as playlists on YouTube or albums on Bandcamp.
        lists = section_list_names(collection).plural
        listed = None
        if "lists" in planned:
            plan.start("lists")
            listed = _now_and_then(lambda done, total: plan.progress("lists", done / max(1, total), done=done, total=total))
        else:
            update_progress(progress, None, f"Listing the {lists} of '{title}' at {source.name}")
        listing = list_lists(s, collection, source, also=frozenset(details.slug for details in found), listed=listed)
    if "lists" in planned:
        plan.complete("lists")
    s.rollback()
    outside = listing.outside if listing is not None else []
    if plan is not None:
        plan.start("save")
    elif found:
        update_progress(progress, None, f"Saving {len(found)} new episodes of '{title}'")
    if outside and plan is None:
        update_progress(progress, None, f"Saving {len(outside)} videos of the {lists} of '{title}'")

    # What the creator calls their tiers now, which name the tiers the new episodes need.
    tiers = tiers_at_source(source, site, url)

    def save(w: Session) -> int:
        keep_tiers(w, site.key, tiers)
        collection = w.get(Collection, collection_id)
        if collection is not None and artwork is not None:
            update_collection_artwork_metadata(collection, artwork)
        if collection is not None and listing is not None:
            save_lists(w, collection, listing)
            note_new_lists(w, collection)
        added = add_listed_episodes(
            w, collection_id=collection_id, found=[*found, *outside], sources=listing.sources if listing is not None else None,
        )
        if outside:
            # The collection's own link does not list them, so they leave when no playlist that is a season does.
            for episode in w.scalars(select(Episode).where(
                Episode.collection_id == collection_id, Episode.video_slug.in_([details.slug for details in outside]),
            )):
                episode.from_link_season = True
            # Placing them reads the flag back, so another creator's video goes to its playlist's season only, not to
            # the channel season as a video of the channel's own.
            w.flush()
        if collection is None:
            return added
        place_in_link_seasons(w, collection, by_user=by_user)
        give_links_pictures(w, collection)
        return added

    # Work that was stopped meanwhile, such as by a save of the collection's seasons that replaces it, saves nothing.
    if hasattr(progress, "raise_if_canceled"):
        progress.raise_if_canceled()
    added = run_write_transaction(save)
    if plan is not None:
        plan.complete("save")
    return added


class _Placer(SeasonFinder):
    """Finds the season each new video goes to, and the identifier it gets there, in the planner's copy of the
    collection."""

    def __init__(self, state):
        super().__init__(state)
        self.identifiers = {episode.episode_identifier for episode in state.episodes.values()}
        self._site = collection_site(state.collection)

    def season(self, ref: SeasonRef | None, published_at: datetime | None, tag: str | None = None) -> SeasonDraft:
        """The Source's own season, or where a new video of the feed with episode ``tag`` goes (``home_season``)."""
        if ref is None:
            return self.home_season(published_at, tag)
        season = self.by_slug(ref.slug)
        if season is not None and season.season_number != ref.number and not any(
            episode.season_id == season.id for episode in self._state.episodes.values()
        ):
            # A season picked when the collection was added, before VODLoft knew its number.
            season.season_number = ref.number
        if season is None:
            season = self.create(slug=ref.slug, name=ref.name, number=ref.number, origin=SeasonOrigin.SITE)
        return season

    def part_identifier(self, season: SeasonDraft, details: VideoDetails, number: int) -> str:
        """A part's identifier: its chapter's number in its video's season, whatever the collection's numbering, so the
        parts of one video never share a date or a number. A Short or another tag counts on its own as always."""
        numbering = Numbering(published=details.published_at or self._now, tag=details.tag, number=number)
        return identify(EpisodeIdentifier.SEASONAL, self._site, season, numbering, self.identifiers, self.numbers)

    def identifier(self, season: SeasonDraft, details: VideoDetails) -> str:
        numbering = Numbering.of_video(details, self._now, sources_season=details.season is not None)
        identification = EpisodeIdentifier(self._collection.episode_identifier)
        return identify(identification, self._site, season, numbering, self.identifiers, self.numbers)


def _new_episode(
    s: Session, collection: Collection, index: int, identifier: str,
    details: VideoDetails, *, part: tuple[int, Chapter] | None = None, source_key: str | None = None,
) -> Episode:
    """A listed video as an episode, or with ``part``, the chapter of it with that number. ``source_key`` is the
    Source that found it, when that is not the collection's: the one of the list it is in."""
    number, chapter = part if part is not None else (None, None)
    source_key = source_key or collection.source_key
    source_slug = details.slug if chapter is None else f"{details.slug}-part-{number}"
    # A collection of links from several Sites follows each video's own Site, as does a video of a list on another Site.
    own_site = holds_only_link_seasons(collection) or source_key != collection.source_key
    site = site_for(details.url, source_key) if own_site else collection_site(collection)
    episode = Episode(
        uuid=generate_uuid(),
        type=MediaType.EPISODE.value,
        source_key=source_key,
        collection_id=collection.id,
        collection=collection,
        index=index,
        episode_identifier=identifier,
        slug=_episode_slug(s, collection, source_slug),
        source_slug=source_slug,
        publish_status=details.publish_status.value,
        # The metadata refresh sweep follows a new upload for a while, from when it is published; an older one is done.
        # A part keeps the title and length of its chapter, so a refresh of the whole video has nothing for it.
        metadata_is_final=chapter is not None or (
            details.publish_status not in PENDING_EPISODE_PUBLISH_STATUSES and new_item_metadata_is_final(
                source_key=source_key,
                site_key=site.key if own_site else collection.site_key,
                published_at=details.published_at,
            )
        ),
        scheduled_date=details.scheduled_at,
        sharing_url=details.url,
        site_key=site_record(s, site).key if own_site else collection.site_key,
        published_date=details.published_at,
        title=site.episode_title(details.title, details.description) if chapter is None else chapter.title,
        description=details.description,
        duration=(details.duration or 0.0) if chapter is None else chapter.end - chapter.start,
        author_name=details.author_name,
        thumbnail_landscape_path=details.image_url,
        thumbnail_portrait_path=details.portrait_image_url,
        thumbnail_square_path=details.square_image_url,
        background_image_path=details.background_url or details.image_url,
        site_number=details.site_number if chapter is None else None,
        drm_protected=details.drm_protected,
        part_of=None if chapter is None else details.slug,
        part_start=None if chapter is None else chapter.start,
        part_end=None if chapter is None else chapter.end,
        site_chapters=site_chapters(details.chapters) if chapter is None and details.chapters is not None else None,
    )
    set_access(episode, details.access)
    if details.access_refused and details.access is not None:
        # The Source already refused it for lack of the access, as a download would be.
        lock_refused(episode, details.access)
    return episode


def _in_adding_order(collection: Collection, new: list[VideoDetails], now: datetime) -> list[VideoDetails]:
    """The new videos in the order the collection adds and numbers them. A collection made from one list follows the
    list's order, as an album numbers its tracks, the other way around where its Site lists newest first; any other
    collection, and one on a Site that lists in no order it can trust, goes by date."""
    if not numbered_in_list_order(collection):
        return sorted(new, key=lambda details: _order_key(details, now))
    return new[::-1] if collection_site(collection).list_order is ListOrder.NEWEST_FIRST else new


def add_listed_episodes(
    s: Session, *, collection_id: int, found: list[VideoDetails], sources: Mapping[str, str] | None = None,
) -> int:
    """Save episodes the collection's Source listed, numbered after the ones the collection has. ``sources`` names the
    Source of each video another Source found, by its slug, such as a video of a list on another Site. Returns how
    many were added.

    ``s`` is a write transaction's session."""
    if not found:
        return 0
    collection = s.get(Collection, collection_id)
    if collection is None:
        return 0
    now = datetime.now(timezone.utc)
    pending_too = any(details.publish_status in PENDING_EPISODE_PUBLISH_STATUSES for details in found) and adds_pending(collection)
    listed: dict[str, VideoDetails] = {}
    for details in found:
        if details.publish_status in PENDING_EPISODE_PUBLISH_STATUSES and not pending_too:
            # A later scan adds it once it is published.
            continue
        listed.setdefault(details.slug, details)
    if not listed:
        return 0

    known = set(s.scalars(select(Episode.video_slug).where(Episode.collection_id == collection.id, Episode.video_slug.in_(listed))))
    for episode in s.scalars(select(Episode).where(
        Episode.collection_id == collection.id, Episode.removed_from_source.is_(True), Episode.video_slug.in_(listed),
    )):
        # Its Site lists it again, such as after the creator took it down for a while.
        back_at_source(episode)
    renamed = _renamed_pending(s, collection, [details for slug, details in listed.items() if slug not in known])
    if renamed is not None:
        known.add(renamed)
    new = [details for slug, details in listed.items() if slug not in known]
    ordered = _in_adding_order(collection, new, now)

    # The new videos go into the planner's copy of the collection, which places them and saves them with any season
    # they make.
    state = load_state(s, collection, now)
    placer = _Placer(state)
    split = splits_chapters(collection)
    next_index = (s.scalar(select(func.max(Episode.index)).where(Episode.collection_id == collection.id)) or 0) + 1
    created: list[tuple[Episode, EpisodePublishStatus]] = []
    for details in ordered:
        chapters = details.chapters or ()
        if split and len(chapters) > 1 and details.publish_status not in PENDING_EPISODE_PUBLISH_STATUSES:
            season = placer.own_season(details.title)
            episodes = [
                (season, _new_episode(
                    s, collection, next_index + offset, placer.part_identifier(season, details, number), details,
                    part=(number, chapter), source_key=(sources or {}).get(details.slug),
                ))
                for offset, (number, chapter) in enumerate(enumerate(chapters, start=1))
            ]
        else:
            # A video of a list, rather than of the channel's feeds, is placed in its list's season afterwards.
            own = details.slug not in (sources or {})
            season = placer.season(details.season, details.published_at, details.tag if own else None)
            episodes = [(season, _new_episode(
                s, collection, next_index, placer.identifier(season, details), details,
                source_key=(sources or {}).get(details.slug),
            ))]
        for season, episode in episodes:
            state.add_episode(EpisodeDraft(
                id=state.new_id(), slug=episode.slug, source_slug=episode.source_slug, part_of=episode.part_of,
                season_id=season.id, from_link_season=False, episode_identifier=episode.episode_identifier,
                published_date=episode.published_date, index=episode.index, removed_from_source=False, has_files=False,
                record=episode,
            ))
            created.append((episode, details.publish_status))
        next_index += len(episodes)

    arrange(state)
    apply_state(s, state)
    for episode, status in created:
        queue_episode_status_events(
            s, episode=episode, collection=collection, old_status=None, new_status=status, was_created=True,
        )
    return len(created)


# How far apart the time an upcoming episode was due and the time a renamed one came out may be.
_SAME_MOMENT_SECONDS = 60


def _renamed_pending(s: Session, collection: Collection, new: list[VideoDetails]) -> str | None:
    """On a Site that gives an upcoming or live episode another slug once it is out (``Site.renames_pending``), the
    new video that is the one upcoming or live episode the collection follows: the only one with its number, or
    where neither has one, the only one out within a minute of when it was due. That episode takes the video's slug,
    which is returned, so it is not added again."""
    if not new or not collection_site(collection).renames_pending:
        return None
    pending = list(s.scalars(select(Episode).where(
        Episode.collection_id == collection.id, Episode.publish_status.in_(PENDING_EPISODE_PUBLISH_STATUSES),
    ).limit(2)))
    if len(pending) != 1:
        return None
    episode = pending[0]
    source = get_source(collection.source_key)
    numbers = source.numbers_of(episode.site_number) if episode.site_number else (None, None)

    def same(details: VideoDetails) -> bool:
        if numbers[0] is not None and details.episode_number is not None:
            return numbers == (details.episode_number, details.extra_number)
        due = episode.published_date or episode.scheduled_date
        return due is not None and details.published_at is not None and abs(
            (details.published_at - due).total_seconds()
        ) <= _SAME_MOMENT_SECONDS

    matches = [details for details in new if same(details)]
    if len(matches) != 1:
        return None
    slug = matches[0].slug
    logger.info("Upcoming episode %s of '%s' is out as %s", episode.slug, collection.title, slug)
    episode.slug = _episode_slug(s, collection, slug)
    episode.source_slug = slug
    s.flush()
    return slug


@dataclass(frozen=True)
class RefreshCounts:
    updated: int = 0
    removed: int = 0
    returned: int = 0


def refresh_listed_collection(s: Session, *, collection_id: int, source: Source) -> RefreshCounts:
    """Bring the collection's episodes up to date with what the Source says about them now.

    File names never change, so a new title only shows in VODLoft and in files
    downloaded from now on.
    """
    collection = s.get(Collection, collection_id)
    if collection is None:
        return RefreshCounts()
    with ytdlp_call_options(source, *collection.ytdlp_option_texts, session=s):
        return _refresh_listed_collection(s, collection, source)


def _refresh_listed_collection(s: Session, collection: Collection, source: Source) -> RefreshCounts:
    collection_id, title, url, site = collection.id, collection.title, collection.sharing_url, collection_site(collection)
    # A collection that only holds its link seasons has no listing of its own to read its videos from.
    one_by_one = url is None or not lists_own_link(collection)
    # The parts of a split video are asked about once, as their video.
    items = list({
        slug: ItemRef(slug, item_url or "")
        for slug, item_url in s.execute(
            select(Episode.video_slug, Episode.sharing_url)
            .where(Episode.collection_id == collection_id, Episode.source_slug.is_not(None))
        )
    }.values())
    # No transaction stays open while the Source looks videos up.
    s.rollback()
    if not items:
        return RefreshCounts()
    refresh = source.refresh_metadata(items) if one_by_one else source.refresh_items(url, items)
    tiers = tiers_at_source(source, site, url)
    slugs = frozenset(item.slug for item in items)

    def apply(w: Session) -> RefreshCounts:
        keep_tiers(w, site.key, tiers)
        return _apply_refresh(w, collection_id, refresh, slugs)

    counts = run_write_transaction(apply)
    if counts.removed or counts.returned:
        logger.info("'%s': %d episodes no longer at the Source, %d back", title, counts.removed, counts.returned)
    return counts


def _apply_refresh(s: Session, collection_id: int, refresh, slugs: frozenset[str]) -> RefreshCounts:
    updated = removed = returned = opened = 0
    for episode in list(s.scalars(select(Episode).where(Episode.collection_id == collection_id, Episode.video_slug.in_(slugs)))):
        slug = episode.video_slug
        if slug in refresh.removed:
            if not episode.removed_from_source:
                removed += 1
            # One with files stays, marked removed; one without goes.
            left_source(s, episode)
            continue
        details = refresh.details.get(slug)
        access = refresh.refused.get(slug)
        if slug in refresh.open:
            opened += open_up(s, episode)
        if details is None and access is None:
            continue
        if back_at_source(episode):
            returned += 1
        if access is not None and episode.access_refused_at is None:
            lock_refused(episode, access)
        if details is not None and episode.part_of is None:
            # A part keeps its chapter's title and length; the whole video's are not its own.
            updated += bool(apply_refreshed_details(episode, details))
            check_upgrades_after_refresh(s, episode)
    if opened:
        dispatch_queued_media_download_operations(s)
    return RefreshCounts(updated=updated, removed=removed, returned=returned)
