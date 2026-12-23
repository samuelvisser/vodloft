"""A collection's Seasons dialog."""
from __future__ import annotations

from backend.utils.helpers import name_in_text
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from progress_plan import PlanTracker, StageSpec
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.api.models.collection_seasons import (
    CollectionListChangeAPIIn, CollectionSeasonsAPIRead, CollectionSeasonsAPIUpdate,
    MovedEpisodesAPIRead, SeasonChangeAPIIn, NewListSeasonAPIRead, SeasonsListingsAPIIn, SeasonsPreviewAPIRead,
)
from backend.db.models import Collection, CollectionList, CollectionListItem, Episode, LocalMediaProfileBase, MediaDownloadBase
from backend.services.collections import reindex_collection
from backend.services.change_preview import (
    Busy, ChangePreview, DeletedFile, DownloadProfileChange, FilesDeleted, Videos,
)
from backend.services.download_profile_changes import AsPlanned, NewVideo, download_profile_changes
from backend.services.episode_filters import collection_episodes
from backend.services.pending_episodes import adds_pending
from backend.types.episode_types import PENDING_EPISODE_PUBLISH_STATUSES
from backend.services.errors import ServiceError
from backend.services.extra_indexes import plan_extras
from backend.services.file_moves import files_stamp
from backend.services.new_lists import checked_new_link_seasons
from backend.services.collection_health import note_collection_health
from backend.services.episode_identification import collection_work, queue_renumber
from backend.services.removed_downloads import remove_left_episodes
from backend.services.replaced_work import REPLACED_KINDS, ReplacedWork, replaced_operations
from backend.services.list_previews import Listing, ListingState, ListToList, VideoToLookUp, look_up_videos, start_listings
from backend.services.reconcile import MovesMade, list_labels, move_preview, moves_made, no_room_for
from backend.services.link_seasons import (
    adds_outside_videos, collection_list_kinds, collection_new_lists, feed_season_ids, held_back, leaving, lists_in, moved,
    place,
    LinkListing, holds_only_link_seasons, is_in, section_list_names,
    channel_season_offered, lists_playlists, loose_season_name, loose_season_names, made_from_list, offers_link_seasons, outside_only_in, save_lists,
    SeasonFinder, active_lists, let_go_of_seasons, moved_episodes, rehome_removed, season_removable, seasons_with_parts,
)
from backend.services.season_state import CollectionDraft, EpisodeDraft, ListDraft, SeasonsState, apply_state, load_state
from backend.services.sites import collection_creator_names, collection_site, preferred_sources, site_record
from backend.services.move_causes import changed_settings, note_move_causes, settings_of
from backend.types.move_cause_types import MoveCauseOrigin
from backend.services.season_order import (
    arrange, link_first_videos, lists_by_season, match_downloaded, renumber_seasons, season_year,
)
from backend.services.source_requests import asking_source
from config.network import is_no_internet_error
from backend.types.collection_contracts import DEFAULT_WORDS, collection_contract
from backend.types.work_weights import DEFAULT
from backend.types.collection_types import EpisodeIdentifier
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.season_types import SeasonType
from backend.types.resource_names import OWN_LINK_NAMES, RESOURCE_NAMES
from backend.types.link_season_types import (
    CollectionKind, LooseVideos, NewLinkSeasonAction, LinkSeasons, ListStatus, OutsideVideos, RepeatVideos, SourceRole,
)
from backend.services.source_options import ytdlp_call_options
from sources import Feature, Names, SectionKind, VideoDetails, get_source, site_for, sources_for


class CollectionNotFoundError(LookupError):
    pass


def _collection(s: Session, slug: str) -> Collection:
    collection = s.scalar(select(Collection).where(Collection.slug == slug))
    if collection is None:
        raise CollectionNotFoundError(f"Collection '{slug}' not found")
    return collection


@dataclass(frozen=True)
class _Season:
    season: object
    episode_count: int
    list_titles: list[str]
    removable: bool

    @property
    def year(self) -> int | None:
        return season_year(self.season)

    def __getattr__(self, name):
        return getattr(self.season, name)


@dataclass(frozen=True)
class _Playlist:
    playlist: object
    first_video_at: object
    leaving_count: int
    leaving_with_files: int

    @property
    def listed(self) -> bool:
        return bool(self.playlist.items)

    def __getattr__(self, name):
        return getattr(self.playlist, name)


@dataclass(frozen=True)
class _ChannelSeasonNames:
    whole_channel: str
    rest: str
    mixed: str


@dataclass(frozen=True)
class _View:
    collection: Collection
    seasons: list
    link_seasons_offered: bool
    list_types: object
    section_list_names: Names
    creator_list_names: Names
    loose_season: str
    site_order: bool
    words: object
    creator_names: Names
    media_names: Names
    playlists: list
    outside_count: int
    outside_with_files: int
    has_own_link: bool
    lists_playlists: bool
    made_from_list: bool
    links_only_offered: bool
    only_leaving_count: int
    only_leaving_with_files: int
    new_lists: list
    repeated_count: int
    feeds: list
    channel_season_names: _ChannelSeasonNames
    channel_season_offered: bool
    channel_names: Names
    collection_names: Names
    link_names: Names

    def __getattr__(self, name):
        return getattr(self.collection, name)


def moved_view(s: Session, collection_slug: str) -> MovedEpisodesAPIRead:
    """The collection's episodes that belong in another season now. Reading only."""
    collection = _collection(s, collection_slug)
    return MovedEpisodesAPIRead(episode_slugs=[episode.slug for episode in moved_episodes(s, collection)])


@dataclass(frozen=True)
class _Feed:
    type: object
    on: bool
    as_season: bool
    season_id: int | None

    @property
    def ref(self) -> str:
        return self.type.feed_ref

    @property
    def names(self) -> Names:
        return self.type.names


def _feeds(collection: Collection) -> list[_Feed]:
    """The feeds of the collection's channel, whether it takes each, and whether each is a season of its own. A
    collection that holds only what its lists have takes none of them."""
    only = holds_only_link_seasons(collection)
    seasons = feed_season_ids(collection)
    return [
        _Feed(
            type_, not only and (collection.feeds is None or type_.feed_ref in collection.feeds),
            type_.feed_ref in (collection.feed_seasons or {}), seasons.get(type_.feed_ref),
        )
        for type_ in channel_feeds(collection)
    ]


def channel_feeds(collection: Collection):
    """The feeds of a channel collection's channel, also while it holds only what its lists have, when it takes
    none of them."""
    if collection.kind != CollectionKind.CHANNEL.value or collection.sharing_url is None:
        return []
    return list(collection_site(collection).types_of(SectionKind.FEED))


def feed_key(collection: Collection, ref: str) -> str:
    """A feed of the collection's channel by its Site and its ref, the same for every collection on that Site."""
    return f"{collection_site(collection).key}:{ref}"


def feed_roles(collection: Collection) -> dict[str, SourceRole]:
    """What each feed of the collection's channel is now, by its key (``feed_key``)."""
    return {
        feed_key(collection, feed.ref): SourceRole.OFF if not feed.on else SourceRole.SEASON if feed.as_season else SourceRole.PART
        for feed in _feeds(collection)
    }


def takes_lists(collection: Collection) -> bool:
    """Whether the collection's lists can be switched on and off, as the Seasons dialog's switch does: a collection of
    a whole channel whose lists can be seasons."""
    return collection.sharing_url is not None and offers_link_seasons(collection)


def settings_with(
    collection: Collection, roles: Mapping[str, SourceRole], link_seasons: LinkSeasons | None, renumber: bool = True,
    loose_videos: LooseVideos | None = None,
) -> CollectionSeasonsAPIUpdate | None:
    """The Seasons dialog's settings as the collection has them, with ``roles`` for the feeds of its channel (by
    ``feed_key``; a feed its channel lacks is left out), its lists switched as ``link_seasons`` says, when it can
    take them, and what is part of it in one season or a season per year as ``loose_videos`` says. None when that
    changes nothing. Everything else stays as it is: its seasons, their names and order, and what each list is."""
    feeds = _feeds(collection)
    was = feed_roles(collection)
    wanted = {key: role for key, role in roles.items() if key in was}
    lists_on = collection.link_seasons != LinkSeasons.OFF.value
    if link_seasons is not None and takes_lists(collection):
        lists_on = link_seasons != LinkSeasons.OFF
    grouping = loose_videos if loose_videos is not None else LooseVideos(collection.loose_videos)
    if (
        all(was[key] == role for key, role in wanted.items())
        and lists_on == (collection.link_seasons != LinkSeasons.OFF.value)
        and grouping == collection.loose_videos
    ):
        return None
    now = {**was, **wanted}
    taken = [feed.ref for feed in feeds if now[feed_key(collection, feed.ref)] != SourceRole.OFF]
    seasons = feed_season_ids(collection)
    if feeds:
        # As the dialog says it: a channel collection whose feeds are all off holds only what its lists have.
        only = lists_on and not taken
        outside = OutsideVideos.ONLY if only else (
            OutsideVideos.LEAVE_OUT if holds_only_link_seasons(collection) else OutsideVideos(collection.outside_videos)
        )
        feed_settings = {
            "feeds": taken,
            # A feed that is a season already keeps the season it is in, also one it shares.
            "feed_seasons": {
                feed.ref: seasons.get(feed.ref) for feed in feeds
                if now[feed_key(collection, feed.ref)] == SourceRole.SEASON
            },
        }
    else:
        outside, feed_settings = OutsideVideos(collection.outside_videos), {}
    if outside == OutsideVideos.ONLY:
        lists_on = True
    return CollectionSeasonsAPIUpdate(
        seasons=[
            SeasonChangeAPIIn(id=season.id, name=season.name)
            for season in sorted(collection.seasons, key=lambda season: season.index)
        ],
        custom_season_order=collection.custom_season_order,
        **feed_settings,
        link_seasons=LinkSeasons.ON if lists_on else LinkSeasons.OFF,
        loose_videos=grouping,
        outside_videos=outside,
        playlists=[
            CollectionListChangeAPIIn(
                id=playlist.id, enabled=playlist.enabled, as_season=playlist.as_season, season_id=playlist.season_id,
                is_default=playlist.is_default,
            )
            for playlist in collection.lists
        ],
        renumber=renumber,
    )


def _channel_season_names(collection: Collection) -> _ChannelSeasonNames:
    """What the channel season is called while it holds the whole channel, with no list a season of its own, such as
    Channel; while it holds what is in no such list, such as Not in playlist; and while lists that are part of the
    collection add theirs to it, such as Videos."""
    site = collection_site(collection)
    return _ChannelSeasonNames(
        whole_channel=site.channel_collection_names.singular.capitalize(),
        rest=collection_contract(collection.type).loose_season_on(site),
        mixed=collection_contract(collection.type).loose_season_on(site, mixed=True),
    )


def seasons_view(s: Session, collection_slug: str) -> CollectionSeasonsAPIRead:
    return _view(load_state(s, _collection(s, collection_slug)))


def _seasons(state: SeasonsState) -> list[_Season]:
    """The collection's seasons in their order, with what each holds."""
    # A video that left the collection, whose files wait for the Home page's answer, is in no season any more.
    counts = Counter(episode.season_id for episode in state.episodes.values() if not episode.left_collection)
    by_season = {season_id: [link.title for link in links] for season_id, links in lists_by_season(state).items()}
    # A feed's own season holds the feed, such as Shorts, before the lists put together with it.
    for feed in _feeds(state.collection):
        if feed.season_id is not None and feed.on and feed.as_season:
            by_season[feed.season_id] = [feed.type.title, *by_season.get(feed.season_id, [])]
    with_parts = seasons_with_parts(state)
    return [
        _Season(season, counts.get(season.id, 0), by_season.get(season.id, []), season_removable(season, with_parts))
        for season in state.ordered_seasons()
    ]


def _view(state: SeasonsState) -> CollectionSeasonsAPIRead:
    collection = state.collection
    firsts = link_first_videos(state)
    never = datetime.max.replace(tzinfo=timezone.utc)
    contract = collection_contract(collection.type)
    # An artist's albums in the artist's order; playlists in the order they were started, as far as the videos tell:
    # YouTube does not say when a playlist was made.
    # Links the user added stay in the order they were added.
    playlists = sorted(collection.lists, key=lambda playlist: (
        (playlist.site_position,) if contract.site_order else (
            firsts.get(playlist.id, never), playlist.site_position if playlist.added_by_user else -playlist.site_position,
        )
    ))
    leaving = outside_only_in(state)
    outside = [episode for episode in state.episodes.values() if episode.from_link_season]
    only_leaving = _left_by_only(state)
    lists = section_list_names(collection)
    return CollectionSeasonsAPIRead.model_validate(_View(
        collection=collection,
        seasons=_seasons(state),
        link_seasons_offered=offers_link_seasons(collection),
        list_types=collection_site(collection).types_of(SectionKind.LIST), section_list_names=lists,
        # A collection without a link of its own has no creator's lists, only the links the user gave it.
        creator_list_names=(
            OWN_LINK_NAMES if collection.sharing_url is None else _creator_lists(collection_creator_names(collection), lists)
        ),
        loose_season=loose_season_name(collection), site_order=contract.site_order,
        # The dialog calls VODLoft's own seasons seasons, or what the collection's type calls them, such as albums,
        # never what its Site calls them, such as playlists: those are the creator's lists.
        words=contract.words_for(collection_site(collection).audio_only),
        creator_names=collection_creator_names(collection), media_names=contract.media_names_on(collection_site(collection)),
        playlists=[_Playlist(playlist, firsts.get(playlist.id), *leaving.get(playlist.id, (0, 0))) for playlist in playlists],
        outside_count=len(outside), outside_with_files=sum(episode.has_files for episode in outside),
        has_own_link=collection.sharing_url is not None, lists_playlists=lists_playlists(collection),
        made_from_list=made_from_list(collection),
        links_only_offered=get_source(collection.source_key).has(Feature.LINK_COLLECTIONS),
        only_leaving_count=len(only_leaving), only_leaving_with_files=sum(episode.has_files for episode in only_leaving),
        new_lists=collection_new_lists(collection),
        repeated_count=_repeated(state),
        feeds=_feeds(collection),
        channel_season_names=_channel_season_names(collection),
        channel_season_offered=channel_season_offered(collection),
        channel_names=collection_site(collection).channel_collection_names,
        collection_names=RESOURCE_NAMES["collection"], link_names=OWN_LINK_NAMES,
    ))


def _creator_lists(creator: Names, lists: Names) -> Names:
    """The Site's lists as the creator's, such as creator playlists or artist albums."""
    return Names(f"{creator.singular} {lists.singular}", f"{creator.singular} {lists.plural}", creator.article)


def _repeated(state: SeasonsState) -> int:
    """How many episodes the collection has of videos it has an episode of already, in another season: the ones that
    leave when it gives each video one season only."""
    counts = Counter(episode.source_slug for episode in state.episodes.values() if episode.part_of is None)
    return sum(count - 1 for count in counts.values())


def _left_by_only(state: SeasonsState) -> list[EpisodeDraft]:
    """The videos that would leave the collection if it held only what its playlists have now."""
    if holds_only_link_seasons(state.collection):
        return []
    return _in_no_list(state)


def _in_no_list(state: SeasonsState) -> list[EpisodeDraft]:
    """The collection's videos that none of its lists in it has, as VODLoft last listed them."""
    collection = state.collection
    held = {slug for link in collection.lists if is_in(collection, link) for slug in link.items}
    return [episode for episode in state.episodes.values() if episode.video_slug not in held]


@dataclass(frozen=True)
class _Planned:
    """What planning the dialog's settings leaves to do besides saving the copy."""

    moving: set[int]
    """The downloaded episodes whose files move into another season's folder."""
    relisting: bool
    """The lists are listed again, which may add and remove videos."""
    was_only: bool
    specials_files: bool = False
    """A season with downloaded episodes became specials, or stopped being specials: its files get their new names
    and metadata."""


@dataclass(frozen=True)
class Listed:
    """What the open dialog listed for its review (``list_previews``), which its save takes along: the videos of the
    collection's lists by id, and of the links the user adds by the link as they gave it."""

    lists: Mapping[int, tuple[str, ...]] = field(default_factory=dict)
    links: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    running: tuple[Listing, ...] = ()
    """The listings still running."""
    failed: frozenset[int] = frozenset()
    """The collection's lists that the dialog could not list."""
    videos: Mapping[str, VideoToLookUp] = field(default_factory=dict)
    """Each listed video by its slug, as its Source looks it up."""

    @classmethod
    def of(cls, found: Sequence[Listing]) -> "Listed":
        done = [listing for listing in found if listing.state is ListingState.LISTED]
        return cls(
            lists={listing.list_id: listing.slugs for listing in done if listing.list_id is not None},
            links={listing.link: listing.slugs for listing in done if listing.link is not None},
            running=tuple(listing for listing in found if listing.state is ListingState.LISTING),
            failed=frozenset(
                listing.list_id for listing in found if listing.state is ListingState.FAILED and listing.list_id is not None
            ),
            videos={
                item.slug: VideoToLookUp(item, listing.source_key, listing.ytdlp_options)
                for listing in done for item in listing.items if listing.source_key is not None
            },
        )


def saving_steps(s: Session, collection_slug: str, body: CollectionSeasonsAPIUpdate, listed: Listed = Listed()) -> list[StageSpec]:
    """The steps of saving the Seasons dialog, which the dialog shows while it waits for the save. Reading only."""
    collection = _collection(s, collection_slug)
    words = collection_contract(collection.type).words
    return [
        *([StageSpec(id="stop", code="stop_replaced_work", label="Stopping the earlier work this save replaces")]
          if replaced_operations(s, collection.id) else []),
        *([StageSpec(id="look_up", code="look_up_links", label="Looking up the links you added")] if body.added_links else []),
        *([StageSpec(id="store", code="store_listed", label="Keeping what was listed")] if listed.lists or listed.links else []),
        StageSpec(id="plan", code="plan_seasons", label=f"Placing each {words.episode.singular} in its {words.season.singular}"),
        StageSpec(id="files", code="plan_moves", label="Working out which downloaded files move"),
        StageSpec(
            id="save", code="save_seasons", weight=3 * DEFAULT,
            label=f"Saving the {words.season.plural} and {words.episode.plural}",
        ),
        StageSpec(id="after", code="queue_work", label="Starting the moves and the listing"),
    ]


@contextmanager
def plan_step(plan: PlanTracker | None, step: str) -> Iterator[None]:
    """Runs ``step`` of the save's plan for as long as the block does, when the save has a plan with that step. A
    save that runs again, after another write was in the way, goes on under the steps it ran already."""
    pending = plan is not None and any(stage.id == step and stage.state == "pending" for stage in plan.snapshot().stages)
    if not pending:
        yield
        return
    with plan.running(step):
        yield


def update_seasons(
    s: Session, collection_slug: str, body: CollectionSeasonsAPIUpdate, added: Sequence[AddedLink] = (),
    listed: Listed = Listed(), plan: PlanTracker | None = None, replaced: ReplacedWork = ReplacedWork(),
) -> CollectionSeasonsAPIRead:
    """Save the Seasons dialog as its review showed it (``review_seasons``): rename and order the collection's seasons,
    set which feeds of its channel it takes and how its lists are seasons, as ``plan_seasons_dialog`` plans it, and
    move the downloads that then belong in another season, which numbers its episodes again unless ``body`` says not
    to. ``added`` are the links the user adds, looked up before the transaction (see ``look_up_added_link``), and
    ``listed`` what the dialog listed for its review. ``plan`` follows the save's steps (``saving_steps``).
    ``replaced`` is what the work the save stopped was still going to do (``stop_replaced_work``), which it starts
    again with what the new settings need.

    ``s`` is a write transaction's session."""
    collection = _collection(s, collection_slug)
    # As the settings are before saving, for what the Move dialog shows changed.
    was_settings = settings_of(collection, MoveCauseOrigin.SEASONS)
    _check_added(collection, body, bool(added))
    _check_seasons(collection, body)
    with plan_step(plan, "store"):
        links = [(link, _add_link(s, collection, link)) for link in added]
        s.flush()
        for playlist in collection.lists:
            if playlist.id in listed.lists:
                _store_items(s, playlist, listed.lists[playlist.id])
        for link, playlist in links:
            if playlist is not None and link.items:
                _store_items(s, playlist, link.items)
        s.flush()
    with plan_step(plan, "plan"):
        state = load_state(s, collection)
        before = {episode.id: episode.season_id for episode in state.episodes.values() if episode.has_files}
        names = {
            playlist.id: _named(link.season_name) or link.title for link, playlist in links if playlist is not None and link.as_season
        }
        for draft in state.lists:
            draft.season_name = names.get(draft.id)
        planned = plan_seasons_dialog(state, body)
        _make_list_seasons(state)
        # The user saw and agreed to what moves, so the downloads that belong in another season now move along.
        # Downloads whose files keep their paths move along too, as the next look at the collection would move them.
        place(state, with_files={episode.id for episode in moved(state)}, drop=False)
    with plan_step(plan, "files"):
        done = moves_made(s, state, before, list_labels(state))
        if (problem := no_room_for(done)) is not None:
            raise ServiceError(problem)
    with plan_step(plan, "save"):
        apply_state(s, state)
        s.flush()
    with plan_step(plan, "after"):
        return _after_saving(s, collection, collection_slug, body, added, planned, done, was_settings, replaced)


def _after_saving(
    s: Session, collection: Collection, collection_slug: str, body: CollectionSeasonsAPIUpdate, added: Sequence[AddedLink],
    planned: _Planned, done: MovesMade, was_settings: dict, replaced: ReplacedWork,
) -> CollectionSeasonsAPIRead:
    """What saving the dialog sets going once its seasons and episodes are written."""
    again = EpisodeIdentifier(collection.episode_identifier) is not EpisodeIdentifier.DATE_BASED and body.renumber
    if done.renamed or planned.specials_files:
        # Numbers the episodes again, unless the user said not to, then moves each downloaded file to its season's
        # folder and its name, such as a special's into season 0.
        queue_renumber(s, collection, renumber=again)
    elif replaced.renumber is not None:
        # The save stopped numbering again for an earlier change before it was done: it starts over, the way it was.
        queue_renumber(s, collection, renumber=replaced.renumber)
    # A link the user added lists its videos, which then get its season.
    if (planned.relisting or bool(added)) and body.link_seasons != LinkSeasons.OFF:
        reindex_collection(s, collection, by_user=True)
    elif replaced.relist is not None:
        # The save stopped listing the collection again: it lists it again under the new settings.
        reindex_collection(s, collection, by_user=replaced.relist)
    if replaced.remove_left:
        # The save stopped letting go of episodes that left: it lets go of those that still leave.
        remove_left_episodes(s, collection.id)
    s.flush()
    note_collection_health(s, collection)
    note_move_causes(collection, MoveCauseOrigin.SEASONS, was_settings, waiting=bool(moved_episodes(s, collection)))
    s.flush()
    s.refresh(collection)
    return seasons_view(s, collection_slug)


def _check_added(collection: Collection, body: CollectionSeasonsAPIUpdate, adds: bool) -> None:
    if adds and body.link_seasons == LinkSeasons.OFF:
        raise ServiceError(
            f"Switch the {section_list_names(collection).plural} and links on to add links", field="linkSeasons",
        )


def _store_items(s: Session, playlist: CollectionList, slugs: tuple[str, ...]) -> None:
    """What the dialog listed of the list, as listing the collection stores it."""
    s.execute(delete(CollectionListItem).where(CollectionListItem.list_id == playlist.id))
    s.add_all(CollectionListItem(list_id=playlist.id, source_slug=slug, position=position) for position, slug in enumerate(slugs))


def _check_seasons(collection: Collection, body: CollectionSeasonsAPIUpdate) -> None:
    if sorted(change.id for change in body.seasons) != sorted(season.id for season in collection.seasons):
        season = collection_contract(collection.type).words.season
        raise ServiceError(f"The {season.plural} must name each {season.singular} of the collection exactly once", field="seasons")


def _set_specials(collection, seasons: dict, body: CollectionSeasonsAPIUpdate) -> set[int]:
    """Make the seasons the user switched to specials, or back, what they chose: a specials season is numbered 0, and
    one that stops being specials gets a number after the others until the seasons are numbered again. Returns the
    ids of the seasons that changed."""
    words = collection_contract(collection.type).words
    changed: set[int] = set()
    for change in body.seasons:
        if change.specials is None:
            continue
        season = seasons[change.id]
        kind = SeasonType.EXTRA.value if change.specials else SeasonType.NORMAL.value
        if season.season_type == kind:
            continue
        if words.specials is None:
            # Only a type without specials, such as Music, has no word for them.
            raise ServiceError(f"{name_in_text(collection.title)} has no {DEFAULT_WORDS.specials.plural}", field="seasons")
        season.season_type = kind
        season.season_number = 0 if change.specials else max(
            (other.season_number for other in seasons.values() if other.season_type != SeasonType.EXTRA.value), default=0,
        ) + 1
        changed.add(season.id)
    return changed


def plan_seasons_dialog(state: SeasonsState, body: CollectionSeasonsAPIUpdate) -> _Planned:
    """Plan saving the Seasons dialog with ``body`` on the planner's copy of the collection: its settings, the names
    and order of its seasons, and where its videos go. Videos without files move to where they belong now, and so do
    downloaded ones of a season that its lists left; the playlists are listed again when that changed."""
    collection = state.collection
    _check_seasons(collection, body)
    seasons = {season.id: season for season in collection.seasons}
    playlists = {playlist.id: playlist for playlist in collection.lists}
    lists = section_list_names(collection)
    unknown = [change.id for change in [*body.playlists] if change.id not in playlists]
    unknown += [link_id for link_id in body.removed_links if link_id not in playlists]
    if unknown:
        raise ServiceError(f"{name_in_text(collection.title)} has no {lists.singular} {unknown[0]}", field="playlists")
    if any(not playlists[link_id].added_by_user for link_id in body.removed_links):
        raise ServiceError(f"Only a link you added can be removed; switch {lists.a} of the channel off instead", field="playlists")
    only = body.outside_videos == OutsideVideos.ONLY
    if only and body.link_seasons == LinkSeasons.OFF:
        raise ServiceError(
            f"A collection that holds only what its {lists.plural} have needs its {lists.plural} as "
            f"{collection_contract(collection.type).words.season.plural}", field="linkSeasons",
        )
    if only and not get_source(collection.source_key).has(Feature.LINK_COLLECTIONS):
        raise ServiceError(f"This collection can't hold only what its {lists.plural} have", field="outsideVideos")
    if not only and collection.sharing_url is None:
        raise ServiceError(
            f"This collection has no link of its own, so it can only hold what its {lists.plural} have", field="outsideVideos",
        )
    feed_refs = [feed.ref for feed in _feeds(collection)]
    if body.feeds is not None and not set(body.feeds) <= set(feed_refs):
        raise ServiceError(f"{name_in_text(collection.title)} has no feed {sorted(set(body.feeds) - set(feed_refs))[0]}", field="feeds")
    # A collection that holds only what its lists have takes none of its channel's feeds.
    feeds = [] if only and feed_refs else (
        None if body.feeds is None or set(body.feeds) == set(feed_refs) else [ref for ref in feed_refs if ref in body.feeds]
    )
    if feeds == [] and not only and (body.outside_videos != OutsideVideos.ADD or body.link_seasons == LinkSeasons.OFF):
        raise ServiceError(
            f"A collection without feeds holds only what its {lists.plural} have: add their other videos too",
            field="feeds",
        )
    if body.link_seasons != LinkSeasons.OFF and not only and not lists_playlists(collection):
        raise ServiceError(
            f"Only a collection of a whole channel, on a site whose {lists.plural} can be "
            f"{collection_contract(collection.type).words.season.plural}, can make them "
            f"{collection_contract(collection.type).words.season.plural}",
            field="linkSeasons",
        )
    # A list or feed can join a season another list or feed has.
    feed_seasons = feed_season_ids(collection)
    shared_seasons = {playlist.season_id for playlist in playlists.values() if playlist.season_id is not None} | set(feed_seasons.values())
    stray = next((change for change in body.playlists if change.season_id is not None and change.season_id not in shared_seasons), None)
    if stray is not None:
        raise ServiceError(
            f"{playlists[stray.id].title} can only join {collection_contract(collection.type).words.season.a} "
            "that holds one of the collection's lists or feeds", field="playlists",
        )
    wanted_feeds = dict(body.feed_seasons) if body.feed_seasons is not None else None
    if wanted_feeds is not None:
        taken = set(feed_refs if feeds is None else feeds)
        unknown_feed = sorted(set(wanted_feeds) - set(feed_refs))
        if unknown_feed:
            raise ServiceError(f"{name_in_text(collection.title)} has no feed {unknown_feed[0]}", field="feeds")
        # A feed the collection does not take is no season.
        wanted_feeds = {ref: target for ref, target in wanted_feeds.items() if ref in taken}
        stray_feed = next((ref for ref, target in wanted_feeds.items() if target is not None and target not in shared_seasons), None)
        if stray_feed is not None:
            raise ServiceError(
                f"A feed can only join {collection_contract(collection.type).words.season.a} that holds one of the "
                "collection's lists or feeds", field="feeds",
            )
    defaults = [change for change in body.playlists if change.is_default]
    if defaults and collection.sharing_url is not None:
        raise ServiceError(
            f"{name_in_text(collection.title)} has a link of its own, so none of its {lists.plural} is its default",
            field="playlists",
        )
    if len(defaults) > 1:
        raise ServiceError(f"Choose one {lists.singular} as the default", field="playlists")
    removed = set(body.removed_seasons)
    with_parts = seasons_with_parts(state)
    fixed = next((
        season for season_id, season in seasons.items() if season_id in removed and not season_removable(season, with_parts)
    ), None)
    if removed - set(seasons) or fixed is not None:
        raise ServiceError(
            f"{fixed.name if fixed is not None else 'That'} is not {collection_contract(collection.type).words.season.a} "
            "you can remove", field="seasons",
        )
    for change in body.seasons:
        seasons[change.id].name = change.name.strip()
    kinds = _set_specials(collection, seasons, body)
    specials_files = any(episode.has_files and episode.season_id in kinds for episode in state.episodes.values())
    # Every season a list has, also one of a list that is not a season now, such as one the old creators left while
    # the collection's playlists were off: a season that no list holds after saving empties.
    was_seasons = {link.season_id for link in playlists.values() if link.season_id is not None} | set(feed_seasons.values())
    was_only = holds_only_link_seasons(collection)
    was_named = loose_season_name(collection)
    # Listing the collection again only finds something new when it takes something it did not: switching a feed,
    # a list or the lists off leaves it with less of what it already has, which saving sorts out by itself.
    feeds_in = lambda refs: set(feed_refs if refs is None else refs)  # noqa: E731
    relist = (
        bool(feeds_in(feeds) - feeds_in(collection.feeds))
        or (collection.link_seasons == LinkSeasons.OFF and body.link_seasons != LinkSeasons.OFF)
        or any(change.enabled and not playlists[change.id].enabled for change in body.playlists)
        or (collection.outside_videos != body.outside_videos and body.outside_videos in (OutsideVideos.ADD, OutsideVideos.ONLY))
    )
    # Once a collection holds only what its playlists have, every video it has came from them and leaves with them;
    # once it holds its own link's videos again, the ones it has are its own.
    if only != was_only:
        for episode in state.episodes.values():
            episode.from_link_season = only
    for link_id in body.removed_links:
        state.drop_list(playlists.pop(link_id))
    collection.link_seasons = LinkSeasons(body.link_seasons).value
    collection.outside_videos = OutsideVideos(body.outside_videos).value
    collection.feeds = feeds
    current = {setting.key: setting.action for setting in collection_new_lists(collection)}
    collection.new_lists = checked_new_link_seasons(
        collection_list_kinds(collection), {**current, **body.new_lists},
        albums_only=collection_contract(collection.type).album_lists,
    )
    collection.loose_videos = LooseVideos(body.loose_videos).value
    if body.repeat_videos is not None:
        # An episode of a video in each season it belongs in, made or let go of below.
        collection.repeat_videos = RepeatVideos(body.repeat_videos).value
    regrouped = _regroup(playlists, body)
    if wanted_feeds is not None:
        regrouped |= _regroup_feeds(collection, playlists, wanted_feeds)
    for change in body.playlists:
        if change.id not in playlists:
            continue
        # Saving the dialog is the user's choice about a playlist that waited for one.
        playlists[change.id].enabled = change.enabled
        playlists[change.id].status = ListStatus.KNOWN.value
        playlists[change.id].as_season = change.as_season
        playlists[change.id].is_default = change.is_default
    # The channel season takes the name its new settings, and those of its lists, give it, such as Channel once it
    # holds everything, unless the user named it themselves.
    named = loose_season_name(collection)
    for season in collection.seasons:
        if season.loose and season.name != named and season.name in loose_season_names(collection) | {was_named}:
            season.name = named
    # Choosing another default, or removing it, leaves one default: the first link that stays, if the user chose none.
    collection.keep_a_default_link(playlists.values())
    removed_slugs = let_go_of_seasons(state, removed) if removed else {}
    current = [season.id for season in state.ordered_seasons()]
    wanted = [change.id for change in body.seasons]
    if body.custom_season_order:
        if wanted != current or not collection.custom_season_order or kinds:
            collection.custom_season_order = True
            renumber_seasons(state, [seasons[season_id] for season_id in wanted])
    elif collection.custom_season_order:
        collection.custom_season_order = False
        arrange(state)
    elif kinds:
        # In VODLoft's order specials go last, and the other seasons close up around them.
        ordered = state.ordered_seasons()
        renumber_seasons(state, [
            *(season for season in ordered if season.season_type != SeasonType.EXTRA.value),
            *(season for season in ordered if season.season_type == SeasonType.EXTRA.value),
        ])
    # The downloaded videos of a playlist that stopped being a season go where they would go if they were new, files
    # and all; the ones that leave the collection are removed with their files.
    lost = (was_seasons - {link.season_id for link in active_lists(state)} - set(feed_season_ids(collection).values())) | regrouped | removed
    going = {episode.id for episode in leaving(state)}
    # A collection that now holds only what its playlists have keeps no season of videos in none of them, so its
    # downloaded videos there move to their playlist's season too.
    leaves = lost | ({season.id for season in collection.seasons if season.season_type != SeasonType.EXTRA.value} - {
        link.season_id for link in active_lists(state)
    } if only and not was_only else set())
    moving = {
        episode.id for episode in state.episodes.values() if episode.has_files and episode.season_id in leaves
    } - going
    # A collection that only holds its playlists from now on lists them again first, so they say what they have now
    # before a video leaves for not being in them.
    place(state, with_files=moving, drop=not (only and not was_only), by_user=True, left=frozenset(regrouped | removed))
    if removed_slugs:
        rehome_removed(state, removed_slugs)
    if moving:
        match_downloaded(state, moving)
    if kinds:
        # The episodes of a season that became specials, or stopped being specials, take or give up their numbers.
        plan_extras(state)
    return _Planned(
        moving=moving, relisting=relist and body.link_seasons != LinkSeasons.OFF, was_only=was_only,
        specials_files=specials_files,
    )


@dataclass
class _Copy:
    """The planner's copy of the collection after planning the dialog's settings and what saving sets going."""

    state: SeasonsState
    was_settings: dict
    was_seasons: dict[int, str]
    """The collection's seasons before, by id, with their names."""
    downloaded: dict[int, int]
    """The episodes with files before, by id, with their seasons."""
    moves_waiting: set[int]
    """The downloaded episodes that already waited to move before the dialog's changes."""


def _plan_copy(
    s: Session, collection: Collection, body: CollectionSeasonsAPIUpdate, listed: Listed, kept: dict | None = None,
) -> _Copy:
    """Plan saving the dialog with ``body`` on the planner's copy of the collection, with what the dialog listed, and
    then what the save sets going: downloaded videos that leave are removed with their files by a task, a collection
    that now holds only what its lists have loses the videos in none of them once its lists are listed again, and the
    downloaded videos that belong in another season move. Saves nothing."""
    _check_added(collection, body, bool(body.added_links))
    was_settings = settings_of(collection, MoveCauseOrigin.SEASONS)
    state = load_state(s, collection)
    if kept is not None:
        # What the open dialog read of the downloaded files before stays good while nothing they are named from changed.
        stamp = files_stamp(s, collection.id)
        if kept.get("files_stamp") != stamp:
            kept["files"], kept["files_stamp"] = {}, stamp
        state.files_memo = kept["files"]
    was_seasons = {season.id: season.name for season in state.seasons.values()}
    downloaded = {episode.id: episode.season_id for episode in state.episodes.values() if episode.has_files}
    moves_waiting = {episode.id for episode in moved(state) if episode.has_files}
    for playlist in state.lists:
        if playlist.id in listed.lists:
            playlist.items = listed.lists[playlist.id]
    _add_drafts(s, collection, state, body, listed)
    planned = plan_seasons_dialog(state, body)
    _make_list_seasons(state)
    gone = [
        episode for episode in leaving(state)
        if not episode.has_files or (episode.id in state.leaving and state.leaving[episode.id].by_user)
        or not held_back(s.get(Episode, episode.id))
    ]
    if holds_only_link_seasons(state.collection) and not planned.was_only:
        gone += _in_no_list(state)
    for episode in gone:
        if episode.id in state.episodes:
            state.remove_episode(episode)
    if gone:
        arrange(state)
    # Downloads whose files keep their paths move along too, as the next look at the collection would move them.
    place(state, with_files={episode.id for episode in moved(state)}, drop=False)
    return _Copy(state, was_settings, was_seasons, downloaded, moves_waiting)


def _add_drafts(
    s: Session, collection: Collection, state: SeasonsState, body: CollectionSeasonsAPIUpdate, listed: Listed,
) -> None:
    """The links the user adds, as lists of the copy, with what the dialog listed of them."""
    position = max((known.site_position for known in collection.lists), default=-1) + 1
    for link in body.added_links:
        if any(known.url == link.url for known in collection.lists):
            continue
        source_key = link_to_add(s, collection.slug, link.url).source_key
        title = link.title or link.url
        # Never saved: the save adds the link as it looked it up.
        record = CollectionList(
            ref=link.url, url=link.url, title=title, source_key=source_key, added_by_user=True, enabled=True,
            status=ListStatus.KNOWN.value, as_season=link.as_season, is_default=False, site_position=position,
        )
        state.lists.append(ListDraft(
            record=record, id=state.new_id(), title=title, enabled=True, status=ListStatus.KNOWN.value,
            as_season=link.as_season, is_default=False, added_by_user=True, site_position=position, season_id=None,
            items=listed.links.get(link.url, ()), season_name=(_named(link.season_name) or title) if link.as_season else None,
        ))
        position += 1


def _named(name: str | None) -> str | None:
    return (name or "").strip() or None


def _make_list_seasons(state: SeasonsState) -> None:
    """Every list that is a season of its own gets its season now, also while VODLoft has yet to look up its videos:
    the season fills once it has. A link the user adds gets the name they gave its season."""
    finder = SeasonFinder(state)
    for playlist in active_lists(state):
        if playlist.season_id not in state.seasons:
            finder.list_season(playlist)


def _new_list_seasons(state: SeasonsState, was_seasons: Iterable[int]) -> list[NewListSeasonAPIRead]:
    known = set(was_seasons)
    return [
        NewListSeasonAPIRead(
            list_id=playlist.id, link=playlist.url if playlist.record.id is None else None, season_id=playlist.season_id,
        )
        for playlist in active_lists(state) if playlist.season_id is not None and playlist.season_id not in known
    ]


def preview_seasons(
    s: Session, collection_slug: str, body: CollectionSeasonsAPIUpdate, listed: Listed = Listed(), kept: dict | None = None,
) -> SeasonsPreviewAPIRead:
    """The seasons saving the dialog with ``body`` would leave, as the planner plans the save on its copy of the
    collection (``_plan_copy``): nothing is saved.

    Reading only."""
    copy = _plan_copy(s, _collection(s, collection_slug), body, listed, kept)
    return SeasonsPreviewAPIRead(seasons=_seasons(copy.state), list_seasons=_new_list_seasons(copy.state, copy.was_seasons))


# Downloads whose file is on disk.
_ON_DISK = (MediaDownloadArtifactStatus.AVAILABLE.value, MediaDownloadArtifactStatus.CORRUPTED.value)


@dataclass(frozen=True, kw_only=True)
class SeasonsReview(ChangePreview):
    """What saving the Seasons dialog does, for its review. Its effects add to what the Move dialog would say of the
    moves the seasons it makes and removes, the videos that join and leave, and the files deleted with them."""

    seasons: list = field(default_factory=list)
    """The seasons saving leaves, in order."""
    renumber_offered: bool = False
    files_follow: bool = False


def review_seasons(
    s: Session, collection_slug: str, body: CollectionSeasonsAPIUpdate, listed: Listed = Listed(),
    wanted: Callable[[], bool] = lambda: True, kept: dict | None = None,
) -> SeasonsReview:
    """What saving the dialog with ``body`` does, for its review: the settings it changes, the seasons it makes and
    removes, the downloads it moves and the numbering after that, the videos that leave and the files deleted with
    them, and how many new videos join. Nothing is saved. While VODLoft works on the collection, or still lists a list
    the user switched on or a link they add, the review says what it waits for instead; downloads it does not wait
    for, as the new videos queue behind them.

    Reading only."""
    collection = _collection(s, collection_slug)
    # Saving stops the work it replaces, so the review does not wait for that; other work it waits for.
    work = collection_work(s, collection, downloads=False, besides=REPLACED_KINDS)
    if work is not None:
        return SeasonsReview(busy=Busy(work.waiting(), work.operation_id))
    replaces = replaced_operations(s, collection.id)
    on = {change.id for change in body.playlists if change.enabled}
    titles = {playlist.id: playlist.title for playlist in collection.lists}
    asked = {link.url: link.title or link.url for link in body.added_links}
    still = [
        titles[listing.list_id] if listing.list_id is not None else asked[listing.link] for listing in listed.running
        if (listing.list_id in on and listing.list_id in titles) or listing.link in asked
    ]
    if still:
        return SeasonsReview(busy=Busy(
            f"Listing the videos of {Names.joined([Names(name_in_text(title), name_in_text(title)) for title in still]).plural}, "
            "to show exactly what saving changes."
        ))
    _still(wanted)
    copy = _plan_copy(s, collection, body, listed, kept)
    _still(wanted)
    state = copy.state
    done = moves_made(s, state, copy.downloaded, list_labels(state))
    _still(wanted)
    moves = move_preview(s, collection, state, done)
    # An episode that goes while its video stays in another season, such as a list's copy of a video the collection
    # has elsewhere, is no video leaving the collection.
    staying = {episode.video_slug for episode in state.episodes.values()}
    gone = sorted(episode_id for episode_id, episode in state.gone.items() if episode.video_slug not in staying)
    extra = sorted(episode_id for episode_id, episode in state.gone.items() if episode.video_slug in staying)
    deleted = [episode_id for episode_id in sorted(state.gone) if episode_id in copy.downloaded]
    # Downloads that already waited to move, such as after a creator moved a video to another list, move along.
    already = sorted(copy.moves_waiting & {episode_id for group in done.groups for episode_id in group.episode_ids})
    joining = _joining(s, collection, state, listed, body.listing_token)
    if joining.waits_for is not None:
        return SeasonsReview(busy=Busy(joining.waits_for))
    _still(wanted)
    new_seasons = [season.name for season in state.ordered_seasons() if season.id < 0]
    downloads = _downloads_after(s, collection, state, joining.found)
    return SeasonsReview(
        replaces=replaces, seasons=_seasons(state),
        causes=changed_settings(state.collection, MoveCauseOrigin.SEASONS, copy.was_settings),
        renumber_offered=moves.renumber_offered, files_follow=moves.files_follow, no_room=moves.no_room,
        effects=replace(
            moves.effects,
            new_seasons=new_seasons,
            deleted_seasons=[name for season_id, name in copy.was_seasons.items() if season_id not in state.seasons],
            already_waiting=Videos(len(already), _titles(s, already)),
            leaving=Videos(len(gone), _titles(s, gone)),
            extra=Videos(len(extra), _titles(s, extra)),
            deleted_files=FilesDeleted(len(deleted), _titles(s, deleted), _profiles(s, deleted), _deleted_files(s, deleted)),
            joining=joining.count,
            joining_unknown=joining.unknown,
            downloads=downloads,
        ),
    )


@dataclass(frozen=True)
class _Joining:
    """The new videos that join the collection once saved."""

    count: int = 0
    unknown: int = 0
    """Of those, the ones not looked up, such as without a dialog to look them up for."""
    found: Mapping[str, VideoDetails] = field(default_factory=dict)
    """Of those, the ones looked up, by slug: what each Download Profile downloads of them is known."""
    waits_for: str | None = None
    """What the review waits for before it can tell, such as the lookup of the videos."""


def _joining(s: Session, collection: Collection, state: SeasonsState, listed: Listed, token: str | None) -> _Joining:
    """The videos of the lists of the planner's copy that the collection does not have, which it adds once it lists
    them again after saving, as the collection adds the videos of its lists that its own link does not list. The dialog
    looks them up the way that listing does, so its review can tell what each Download Profile downloads of them; a
    video its Source does not give, such as a private one, is not added. Without a dialog, nothing is looked up."""
    if not adds_outside_videos(state.collection):
        return _Joining()
    known = {episode.video_slug for episode in [*state.episodes.values(), *state.gone.values()]}
    new: dict[str, ListDraft] = {}
    for playlist in lists_in(state.collection):
        for slug in playlist.items:
            if slug not in known:
                new.setdefault(slug, playlist)
    if not new or token is None:
        return _Joining(len(new), len(new))
    # A list the dialog did not list, such as one the collection had while it did not add other creators' videos, is
    # listed now, to find its videos' links.
    unlisted = {
        playlist.id: playlist for slug, playlist in new.items()
        if slug not in listed.videos and playlist.id > 0 and playlist.id not in listed.failed
    }
    if unlisted:
        start_listings(collection.slug, token, [
            ListToList(playlist.record.source_key, playlist.record.url, tuple(collection.ytdlp_option_texts), list_id=playlist.id)
            for playlist in unlisted.values()
        ])
        names = [name_in_text(playlist.title) for playlist in unlisted.values()]
        return _Joining(waits_for=(
            f"Listing the videos of {Names.joined([Names(name, name) for name in names]).plural}, "
            "to show exactly what saving downloads."
        ))
    looked_up = look_up_videos(collection.slug, token, [listed.videos[slug] for slug in new if slug in listed.videos])
    if looked_up.running:
        return _Joining(waits_for=f"Looking up the {looked_up.running} new videos that join, to show exactly what saving downloads.")
    # A video its Source does not give is not added, nor is one that is not published yet where the collection waits
    # for that.
    pending = adds_pending(collection)
    found = {
        slug: details for slug, details in looked_up.details.items()
        if details is not None and (pending or details.publish_status not in PENDING_EPISODE_PUBLISH_STATUSES)
    }
    # A video that could not be looked up now is tried again when the collection is listed after saving.
    unknown = [slug for slug in new if slug not in looked_up.details]
    return _Joining(len(found) + len(unknown), len(unknown), found)


def _downloads_after(
        s: Session, collection: Collection, state: SeasonsState, joining: Mapping[str, VideoDetails],
) -> list[DownloadProfileChange]:
    """What each Download Profile downloads, no longer wants and deletes once the collection is as the planner's copy
    leaves it, with the videos that join placed as the listing after saving places them. Changes the copy."""
    if not collection.download_profiles:
        return []
    finder = SeasonFinder(state)
    index = max((episode.index for episode in state.episodes.values()), default=0)
    new: dict[int, tuple[str, VideoDetails]] = {}
    for slug, details in joining.items():
        index += 1
        draft = state.add_episode(EpisodeDraft(
            id=state.new_id(), slug=slug, source_slug=slug, part_of=None,
            season_id=finder.home_season(details.published_at).id, from_link_season=True, episode_identifier=None,
            published_date=details.published_at, index=index, removed_from_source=False, has_files=False,
        ))
        new[draft.id] = (slug, details)
    if new:
        place(state, drop=False)
    stored = {episode.id: episode for episode in collection_episodes(s, collection.id)}
    sources = {slug: playlist.record.source_key for playlist in lists_in(state.collection) for slug in playlist.items}
    after = []
    for draft in state.episodes.values():
        season = state.season(draft.season_id)
        if draft.id in new:
            slug, details = new[draft.id]
            source_key = sources.get(slug) or collection.source_key
            own_site = holds_only_link_seasons(collection) or source_key != collection.source_key
            site = site_for(details.url, source_key) if own_site else collection_site(collection)
            after.append(NewVideo.of(
                draft.id, collection, season, source_key, site.episode_title(details.title, details.description), details,
            ))
        elif draft.id in stored:
            after.append(AsPlanned(stored[draft.id], season=season))
        elif draft.copy_of in stored:
            # A second episode of a video, such as its copy in another season, is downloaded on its own.
            after.append(AsPlanned(stored[draft.copy_of], id=draft.id, season=season))
    new_seasons = [season.slug for season in state.seasons.values() if season.id < 0]
    return download_profile_changes(s, collection, after, new_seasons=new_seasons)


def _still(wanted: Callable[[], bool]) -> None:
    """Stop a review the dialog replaced with a newer one, such as after the user changed another setting."""
    if not wanted():
        raise ServiceError("A newer review of the dialog's settings replaced this one", status_code=409)


def _titles(s: Session, episode_ids: list[int]) -> list[str]:
    """The episodes' titles, newest first."""
    if not episode_ids:
        return []
    return list(s.scalars(
        select(Episode.title).where(Episode.id.in_(episode_ids))
        .order_by(Episode.published_date.desc().nulls_last(), Episode.id.desc())
    ))


def _deleted_files(s: Session, episode_ids: list[int]) -> list[DeletedFile]:
    """The downloaded files of these episodes, newest first."""
    if not episode_ids:
        return []
    return [DeletedFile(title, path) for title, path in s.execute(
        select(Episode.title, MediaDownloadBase.file_path)
        .join(MediaDownloadBase, MediaDownloadBase.media_item_id == Episode.id)
        .where(Episode.id.in_(episode_ids), MediaDownloadBase.artifact_status.in_(_ON_DISK))
        .order_by(Episode.published_date.desc().nulls_last(), Episode.id.desc(), MediaDownloadBase.file_path)
    )]


def _profiles(s: Session, episode_ids: list[int]) -> list[str]:
    """The Local Media Profiles that have files of these episodes, by name."""
    if not episode_ids:
        return []
    return list(s.scalars(
        select(LocalMediaProfileBase.name).distinct()
        .join(MediaDownloadBase, MediaDownloadBase.local_media_profile_id == LocalMediaProfileBase.id)
        .where(MediaDownloadBase.media_item_id.in_(episode_ids)).order_by(LocalMediaProfileBase.name)
    ))


def lists_to_list(s: Session, collection_slug: str, body: SeasonsListingsAPIIn) -> list[ListToList]:
    """The lists the dialog asks to have listed for its review, with what listing each needs. Reading only."""
    collection = _collection(s, collection_slug)
    lists = {playlist.id: playlist for playlist in collection.lists}
    unknown = [list_id for list_id in body.list_ids if list_id not in lists]
    if unknown:
        raise ServiceError(
            f"{name_in_text(collection.title)} has no {section_list_names(collection).singular} {unknown[0]}", field="playlists",
        )
    options = tuple(collection.ytdlp_option_texts)
    wanted = [
        ListToList(lists[list_id].source_key, lists[list_id].url, options, list_id=list_id) for list_id in body.list_ids
    ]
    for link in body.links:
        lookup = link_to_add(s, collection_slug, link)
        wanted.append(ListToList(lookup.source_key, lookup.url, tuple(lookup.ytdlp_options), link=link))
    return wanted


def _regroup_feeds(collection: CollectionDraft, playlists: dict[int, ListDraft], wanted: dict[str, int | None]) -> set[int]:
    """Make the feeds in ``wanted`` the collection's feeds that are a season of their own, each in the season the user
    chose: another list's or feed's, or one of its own, which a feed that shared its season gets when its videos are
    next placed. Returns the seasons that a feed left or joined, whose videos move."""
    was = feed_season_ids(collection)
    holders: dict[int, int] = {}
    for season_id in [*(playlist.season_id for playlist in playlists.values()), *was.values()]:
        if season_id is not None:
            holders[season_id] = holders.get(season_id, 0) + 1
    left: set[int] = {season_id for ref, season_id in was.items() if ref not in wanted}
    chosen: dict[str, int | None] = {}
    for ref, target in wanted.items():
        current = was.get(ref)
        if target is None:
            # It keeps a season it has alone, and gets one of its own when it shared one.
            chosen[ref] = current if current is not None and holders.get(current, 0) <= 1 else None
        else:
            chosen[ref] = target
        if chosen[ref] != current:
            left |= {season_id for season_id in (current, chosen[ref]) if season_id is not None}
    collection.feed_seasons = chosen
    return left


def _regroup(playlists: dict[int, ListDraft], body: CollectionSeasonsAPIUpdate) -> set[int]:
    """Put each list in the season the user chose: another list's, or one of its own, which a list that shared its
    season gets when its videos are next placed. Returns the seasons that a list left, whose videos move."""
    holders: dict[int, int] = {}
    for playlist in playlists.values():
        if playlist.season_id is not None:
            holders[playlist.season_id] = holders.get(playlist.season_id, 0) + 1
    left: set[int] = set()
    for change in body.playlists:
        playlist = playlists.get(change.id)
        if playlist is None or playlist.season_id == change.season_id or not change.as_season:
            # A list without a season of its own keeps where its season was until it is a season again.
            continue
        if change.season_id is None and holders.get(playlist.season_id, 0) <= 1:
            # It has a season of its own already.
            continue
        if playlist.season_id is not None:
            left.add(playlist.season_id)
        playlist.season_id = change.season_id
        if change.season_id is not None:
            left.add(change.season_id)
    return left


@dataclass(frozen=True)
class _Lookup:
    source_key: str
    url: str
    ytdlp_options: tuple[str, ...] = ()


def links_lookup(s: Session, collection_slug: str) -> _Lookup:
    """What listing the collection's playlists needs, read before the slow lookup."""
    collection = _collection(s, collection_slug)
    if not lists_playlists(collection):
        raise ServiceError(f"This collection's link is not a channel with {section_list_names(collection).plural}", field="linkSeasons")
    return _Lookup(collection.source_key, collection.sharing_url, collection.ytdlp_option_texts)


def look_up_links(lookup: _Lookup) -> LinkListing:
    """The channel's playlists, asked of its Source. Slow: call it outside a transaction."""
    with asking_source("Could not list the playlists"), ytdlp_call_options(lookup.source_key, *lookup.ytdlp_options):
        return LinkListing(get_source(lookup.source_key).season_lists(lookup.url))


def save_listed_links(s: Session, collection_slug: str, listing: LinkListing) -> CollectionSeasonsAPIRead:
    """Store the playlists the channel has now, before the user picks which are seasons. A playlist listed for the
    first time is on, as when the collection is set up.

    ``s`` is a write transaction's session."""
    collection = _collection(s, collection_slug)
    if collection.lists:
        # A playlist found now waits for the user's choice in the dialog, whatever the collection does with new ones.
        settings = collection.new_lists
        collection.new_lists = {setting.key: NewLinkSeasonAction.ADD.value for setting in collection_new_lists(collection)}
        save_lists(s, collection, listing)
        collection.new_lists = settings
    else:
        save_lists(s, collection, listing)
    s.flush()
    return seasons_view(s, collection_slug)




@dataclass(frozen=True)
class _AddLookup:
    source_key: str
    url: str
    ytdlp_options: tuple[str, ...] = ()


@dataclass(frozen=True)
class AddedLink:
    """A link the user adds, as its Source describes it."""

    ref: str
    url: str
    title: str
    image_url: str | None
    source_key: str
    as_season: bool = True
    """A season of its own; otherwise its videos are part of the collection."""
    season_name: str | None = None
    """The name the user gives its season; None names it after the link."""
    items: tuple[str, ...] = ()
    """Its videos, as the dialog listed them for its review."""


def link_to_add(s: Session, collection_slug: str, url: str) -> _AddLookup:
    """What looking up a link the user adds needs, read before the slow lookup."""
    collection = _collection(s, collection_slug)
    # The collection may hold only what its lists have from this save on; saving checks that it does.
    if not get_source(collection.source_key).has(Feature.LINK_COLLECTIONS):
        raise ServiceError(f"{name_in_text(collection.title)} can't take links you add", field="url")
    url = url.strip()
    # The Source the user asks first for the link's Site reads it, which may be another one than the collection's.
    source = next((source for source in sources_for(url, preferred_sources(s)) if source.has(Feature.COLLECTION_DETAILS)), None)
    if source is None:
        raise ServiceError("VODLoft can't read this link", field="url")
    return _AddLookup(source.id, url, collection.ytdlp_option_texts)


def look_up_added_link(lookup: _AddLookup) -> AddedLink:
    """A playlist, channel or video at the link, as its Source describes it. Slow: call it outside a transaction."""
    with ytdlp_call_options(lookup.source_key, *lookup.ytdlp_options):
        return _look_up_added_link(lookup)


def _look_up_added_link(lookup: _AddLookup) -> AddedLink:
    source = get_source(lookup.source_key)
    try:
        found = source.collection_details(lookup.url)
        return AddedLink(found.slug, found.url, found.title, found.image_url, source.id)
    except Exception as exc:
        if is_no_internet_error(exc):
            raise
        listing_failed = exc
    try:
        # A link to one video is a season of one video.
        video = source.video_details(lookup.url)
    except Exception as exc:
        if is_no_internet_error(exc):
            raise
        raise ServiceError(f"{source.name} could not read this link: {listing_failed}", field="url") from exc
    return AddedLink(video.slug, video.url or lookup.url, video.title, video.image_url, source.id)


def _known_link(collection: Collection, link: AddedLink) -> CollectionList | None:
    return next((known for known in collection.lists if known.ref == link.ref or known.url == link.url), None)


def check_added_link(s: Session, collection_slug: str, link: AddedLink) -> AddedLink:
    """A link the user adds, unless the collection has it already."""
    collection = _collection(s, collection_slug)
    if (same := _known_link(collection, link)) is not None:
        raise ServiceError(f"{name_in_text(collection.title)} has {name_in_text(same.title)} already", field="url")
    return link


def _add_link(s: Session, collection: Collection, link: AddedLink) -> CollectionList | None:
    """Make a link the user added one of the collection's link seasons, or part of the collection. A link it has
    already stays as it is: returns None then."""
    if _known_link(collection, link) is not None:
        return None
    site = get_source(link.source_key).site_for(link.url)
    playlist = CollectionList(
        ref=link.ref, url=link.url, title=link.title, image_path=link.image_url, added_by_user=True, enabled=True,
        status=ListStatus.KNOWN.value, source_key=link.source_key, as_season=link.as_season,
        site_key=site_record(s, site).key if site is not None else None,
        site_position=max((known.site_position for known in collection.lists), default=-1) + 1,
    )
    collection.lists.append(playlist)
    collection.keep_a_default_link()
    return playlist


__all__ = [
    "moved_view",
    "AddedLink", "CollectionNotFoundError", "Listed", "lists_to_list", "preview_seasons", "review_seasons", "link_to_add", "look_up_added_link", "look_up_links", "links_lookup",
    "check_added_link", "save_listed_links", "seasons_view", "update_seasons",
]
