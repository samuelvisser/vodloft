from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Sequence

from sqlalchemy.orm import Session, aliased
from backend.services.link_seasons import numbered_in_list_order
from backend.services.metadata_refresh import refreshes_metadata
from sqlalchemy import and_, case, func, or_, select

from fastapi import HTTPException

from backend.api.models.episode import *
from backend.api.models.source import NamesAPIRead
from backend.api.pagination import InvalidCursorError, decode_cursor, encode_cursor, keyset_after, KeysetField
from backend.db.models import Collection, CollectionList, CollectionListItem, CreatorTier, Season
from backend.db.models.media_item import Episode
from backend.types.collection_types import EpisodeIdentifier, EpisodeOrder
from backend.services.sites import with_main_type
from backend.utils.episode import episode_identifier_type_predicate
from backend.services.episode_download_delay import episode_download_delay_ready_at
from backend.services.media_access import without_access_clause
from task_manager.scheduler.operations import (
    OperationTargetSpec,
    create_operation,
    queue_operation_target_dispatch,
)


@dataclass(frozen=True)
class _EpisodeAPIReadSource:
    episode: Episode
    download_delay_passed: bool
    download_delay_ready_at: datetime | None


_METADATA_REFRESH_TASK_KEY = "refresh_episode_metadata"


def _episode_api_read(episode: Episode) -> EpisodeAPIRead:
    ready_at = episode_download_delay_ready_at(episode)
    return EpisodeAPIRead.model_validate(_EpisodeAPIReadSource(
        episode=episode,
        download_delay_passed=(
            ready_at is None
            or ready_at <= datetime.now(timezone.utc)
        ),
        download_delay_ready_at=ready_at,
    ))


def _episodes_for_collection_stmt(collection_slug: str):
    return (
        select(Episode)
        .join(Collection, Episode.collection_id == Collection.id)
        .where(Collection.slug == collection_slug)
        .order_by(Episode.published_date.desc())
    )


def get_episodes_by_collection_list(s: Session, collection_slug: str, limit: int | None = None) -> list[EpisodeAPIRead]:
    # Join directly through the indexed collection slug rather than using Episode.collection.has(), which
    # produces a correlated EXISTS predicate. This keeps the full-list query simple while
    # preserving the existing endpoint contract for callers that need complete episode records.
    stmt = _episodes_for_collection_stmt(collection_slug)
    if limit is not None:
        stmt = stmt.limit(limit)
    episodes: Sequence[Episode] = s.scalars(stmt).all()

    return [_episode_api_read(episode) for episode in episodes]


def _episode_view_order(s: Session, collection_slug: str, season_id: int | None) -> EpisodeOrder:
    """The order of a collection's episode list, or of one of its seasons."""
    row = s.execute(
        select(Collection.episode_order, Collection.episode_identifier).where(Collection.slug == collection_slug)
    ).one_or_none()
    if row is None:
        return EpisodeOrder.NEWEST_FIRST
    # A seasonal collection orders the episodes of each season. Its list of every episode stays newest
    # first: the browser keeps its start as a preview.
    if season_id is None and row.episode_identifier == EpisodeIdentifier.SEASONAL.value:
        return EpisodeOrder.NEWEST_FIRST
    return EpisodeOrder(row.episode_order)


def episode_view_columns():
    """The columns of an episode's grid card, ``EpisodeAPIReadView``, for a select that joins its Collection."""
    return (
        Episode.id.label("id"),
        Episode.source_key.label("source_key"),
        Episode.collection_id.label("collection_id"),
        Episode.season_id.label("season_id"),
        Episode.index.label("index"),
        Episode.episode_identifier.label("episode_identifier"),
        Episode.source_number.label("source_number"),
        Episode.publish_status.label("publish_status"),
        Episode.drm_protected.label("drm_protected"),
        Episode.access.label("access"),
        CreatorTier.site_tier_id.label("creator_tier_site_id"),
        CreatorTier.name.label("creator_tier_name"),
        CreatorTier.amount.label("creator_tier_amount"),
        CreatorTier.rank.label("creator_tier_rank"),
        Collection.site_key.label("site_key"),
        Episode.access_refused_at.label("access_refused_at"),
        Episode.access_check_at.label("access_check_at"),
        Episode.removed_from_source.label("removed_from_source"),
        Episode.removed_by_retention.label("removed_by_retention"),
        Episode.title.label("title"),
        Episode.duration.label("duration"),
        Episode.slug.label("slug"),
        Episode.source_slug.label("source_slug"),
        Episode.thumbnail_landscape_path.label("thumbnail_landscape_path"),
        Episode.thumbnail_portrait_path.label("thumbnail_portrait_path"),
        Episode.thumbnail_square_path.label("thumbnail_square_path"),
        Episode.published_date.label("published_date"),
    )


def _in_list_order(s: Session, collection_slug: str) -> bool:
    """Whether the collection lists its episodes in the order they were added rather than by date: a collection made
    from one list, whose episodes are added in the list's order."""
    collection = s.scalar(select(Collection).where(Collection.slug == collection_slug))
    return collection is not None and numbered_in_list_order(collection)


def _once_per_video():
    """Whether the episode is the one that shows for its video in a list of every season's episodes: a video in
    several seasons, such as one in two playlists, has an episode in each, and the list shows it once, by its first
    episode, with the others beside it (``same_video``). None of them comes first for what it holds: each has
    downloads of its own. Each part of a video split by chapter is a video of its own here."""
    other = aliased(Episode)
    first = (
        select(other.id)
        .where(
            other.collection_id == Episode.collection_id,
            other.source_slug == Episode.source_slug,
            other.part_of.is_(None),
        )
        .order_by(other.id)
        .limit(1)
        .correlate(Episode)
        .scalar_subquery()
    )
    return or_(Episode.part_of.is_not(None), Episode.id == first)


def _same_video_stmt():
    """The columns of ``SameVideoEpisodeAPIRead``, with the video's slug, for a select of episodes."""
    return (
        select(
            Episode.id, Episode.slug, Episode.season_id, Season.name.label("season_name"),
            Episode.episode_identifier, Episode.collection_id, Episode.source_slug,
        )
        .join(Season, Season.id == Episode.season_id)
        .order_by(Season.index, Episode.id)
    )


def _same_video(s: Session, rows) -> dict[int, list[SameVideoEpisodeAPIRead]]:
    """The other episodes of the video of each row, by the row's episode id."""
    shown = {row["id"] for row in rows}
    wanted = {(row["collection_id"], row["source_slug"]) for row in rows}
    if not wanted:
        return {}
    others: dict[tuple[int, str], list[SameVideoEpisodeAPIRead]] = {}
    stmt = _same_video_stmt().where(
        Episode.collection_id.in_({collection_id for collection_id, _ in wanted}),
        Episode.source_slug.in_({slug for _, slug in wanted}),
    )
    for other in s.execute(stmt).mappings():
        if other["id"] not in shown:
            others.setdefault((other["collection_id"], other["source_slug"]), []).append(
                SameVideoEpisodeAPIRead.model_validate(other))
    return {row["id"]: others.get((row["collection_id"], row["source_slug"]), []) for row in rows}


def same_video_episodes(s: Session, episode_slug: str) -> list[SameVideoEpisodeAPIRead]:
    """Every episode of the episode's video in its collection, itself too, in season order: a video in several
    seasons, such as one in two playlists, has an episode in each, with downloads of its own."""
    episode = s.scalar(select(Episode).where(Episode.slug == episode_slug))
    if episode is None:
        raise HTTPException(status_code=404, detail="Episode not found")
    stmt = _same_video_stmt().where(
        Episode.collection_id == episode.collection_id, Episode.source_slug == episode.source_slug,
    )
    return [SameVideoEpisodeAPIRead.model_validate(row) for row in s.execute(stmt).mappings()]


def _list_position(season_id: int):
    """Where a season's video stands in its links: a link season shows its videos in its Site's order, as its playlist
    or album lists them. A video two of the season's links list stands where it comes first."""
    return (
        select(func.min(CollectionListItem.position))
        .join(CollectionList, CollectionList.id == CollectionListItem.list_id)
        .where(CollectionList.season_id == season_id, CollectionListItem.source_slug == Episode.source_slug)
        .scalar_subquery()
    )


def _season_after(season_id: int, values: dict, cursor_id: int, newest_first: bool):
    """The episodes of a season after the cursor, in the order of ``_episode_view_stmt``: by their place in the
    season's links (those in none first when newest first, last otherwise), then by index and id."""
    cursor_position = values.get("position")
    cursor_index = values.get("index")
    for value in (cursor_position, cursor_index):
        if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
            raise InvalidCursorError("Invalid episode cursor position")
    if cursor_index is None:
        raise InvalidCursorError("Invalid episode cursor index")
    position = _list_position(season_id)
    same_place = keyset_after([
        KeysetField(Episode.index, cursor_index, descending=newest_first),
        KeysetField(Episode.id, cursor_id, descending=newest_first),
    ])
    if cursor_position is None:
        unplaced_after = and_(position.is_(None), same_place)
        # Newest first, the episodes in no link come first, so every placed one comes after them.
        return or_(unplaced_after, position.is_not(None)) if newest_first else unplaced_after
    placed_after = or_(
        position < cursor_position if newest_first else position > cursor_position,
        and_(position == cursor_position, same_place),
    )
    return placed_after if newest_first else or_(placed_after, position.is_(None))


def _episode_view_stmt(
        collection_slug: str,
        season_id: int | None = None,
        episode_types: Sequence[str] = (),
        order: EpisodeOrder = EpisodeOrder.NEWEST_FIRST,
        hide_locked: bool = False,
        in_list_order: bool = False,
):
    # The collection grid needs only a small subset of Episode. Selecting those columns directly avoids
    # constructing full ORM entities (and their select-in metadata relationship), then sending and
    # validating descriptions/timestamps that the grid never renders.
    stmt = (
        select(*episode_view_columns())
        .join(Collection, Episode.collection_id == Collection.id)
        .outerjoin(CreatorTier, CreatorTier.id == Episode.creator_tier_id)
        .where(Collection.slug == collection_slug)
    )
    if episode_types:
        stmt = stmt.where(episode_identifier_type_predicate(Episode.episode_identifier, set(episode_types)))
    if hide_locked:
        stmt = stmt.where(~without_access_clause(Episode))
    newest_first = order == EpisodeOrder.NEWEST_FIRST
    if season_id is not None:
        position = _list_position(season_id)
        stmt = stmt.add_columns(position.label("list_position")).where(Episode.season_id == season_id)
        if newest_first:
            return stmt.order_by(position.desc().nulls_first(), Episode.index.desc(), Episode.id.desc())
        return stmt.order_by(position.asc().nulls_last(), Episode.index.asc(), Episode.id.asc())
    stmt = stmt.where(_once_per_video())
    if in_list_order:
        if newest_first:
            return stmt.order_by(Episode.index.desc(), Episode.id.desc())
        return stmt.order_by(Episode.index.asc(), Episode.id.asc())
    if newest_first:
        return stmt.order_by(Episode.published_date.desc().nulls_last(), Episode.id.desc())
    return stmt.order_by(Episode.published_date.asc().nulls_last(), Episode.id.asc())


def get_episode_views_by_collection_list(
        s: Session,
        collection_slug: str,
        limit: int | None = None,
) -> list[EpisodeAPIReadView]:
    """Return compact rows for internal callers that still need a simple list."""
    stmt = _episode_view_stmt(
        collection_slug, order=_episode_view_order(s, collection_slug, None), in_list_order=_in_list_order(s, collection_slug),
    )
    if limit is not None:
        stmt = stmt.limit(limit)

    return [
        EpisodeAPIReadView.model_validate(row)
        for row in s.execute(stmt).mappings().all()
    ]


def get_episode_views_by_collection_page(
        s: Session,
        collection_slug: str,
        *,
        cursor: str | None,
        limit: int,
        season_id: int | None = None,
        episode_types: Sequence[str] = (),
        hide_locked: bool = False,
) -> EpisodeAPIReadViewPage:
    """Return one stable cursor page of compact episodes for a collection, optionally of some episode types only,
    and without the episodes that need an access VODLoft does not have."""
    episode_types = sorted(set(episode_types))
    if episode_types:
        # The Site's main type also shows the auxiliary episodes it does not tell apart from it.
        collection = s.scalar(select(Collection).where(Collection.slug == collection_slug))
        if collection is not None:
            episode_types = sorted(with_main_type(collection, episode_types))
    collection_count_stmt = (
        select(func.count(Episode.id))
        .join(Collection, Episode.collection_id == Collection.id)
        .where(Collection.slug == collection_slug)
    )
    collection_total = int(s.scalar(collection_count_stmt) or 0)
    locked_total = int(s.scalar(collection_count_stmt.where(without_access_clause(Episode))) or 0)
    if season_id is not None:
        view_count_stmt = collection_count_stmt.where(Episode.season_id == season_id)
    else:
        view_count_stmt = collection_count_stmt.where(_once_per_video())
    if episode_types:
        view_count_stmt = view_count_stmt.where(
            episode_identifier_type_predicate(Episode.episode_identifier, set(episode_types))
        )
    if hide_locked:
        view_count_stmt = view_count_stmt.where(~without_access_clause(Episode))
    total = (
        collection_total
        if view_count_stmt is collection_count_stmt
        else int(s.scalar(view_count_stmt) or 0)
    )
    revision_stmt = (
        select(func.max(case(
            (Episode.updated_at > Episode.created_at, Episode.updated_at),
            else_=None,
        )))
        .join(Collection, Episode.collection_id == Collection.id)
        .where(Collection.slug == collection_slug)
    )
    if season_id is not None:
        revision_stmt = revision_stmt.where(Episode.season_id == season_id)
    latest_ordering_change = s.scalar(revision_stmt)
    revision = (
        latest_ordering_change.isoformat()
        if latest_ordering_change is not None
        else ""
    )

    order = _episode_view_order(s, collection_slug, season_id)
    newest_first = order == EpisodeOrder.NEWEST_FIRST
    in_list_order = _in_list_order(s, collection_slug)
    # A season, and a collection in its list's order, go by the episodes' indexes; any other list by date.
    by_index = season_id is not None or in_list_order
    stmt = _episode_view_stmt(collection_slug, season_id, episode_types, order, hide_locked, in_list_order)
    if cursor:
        try:
            values = decode_cursor(cursor)
            if (
                values.get("kind") != "collection-episodes"
                or values.get("collection_slug") != collection_slug
                or values.get("season_id") != season_id
                or values.get("episode_types", []) != episode_types
                or values.get("hide_locked", False) != hide_locked
            ):
                raise InvalidCursorError("Cursor does not match this episode collection")
            cursor_id = values.get("id")
            if not isinstance(cursor_id, int) or isinstance(cursor_id, bool):
                raise InvalidCursorError("Invalid episode cursor id")

            # Episode dates/indexes can be corrected by metadata refreshes. A
            # changed revision means the old sort boundary is no longer safe;
            # restart at the head and let the generic frontend replace the old
            # page chain immediately. So does a change of the collection's order.
            if values.get("revision") == revision and values.get("order") == order.value:
                if season_id is not None:
                    stmt = stmt.where(_season_after(season_id, values, cursor_id, newest_first))
                elif by_index:
                    cursor_index = values.get("index")
                    if not isinstance(cursor_index, int) or isinstance(cursor_index, bool):
                        raise InvalidCursorError("Invalid episode cursor index")
                    stmt = stmt.where(keyset_after([
                        KeysetField(Episode.index, cursor_index, descending=newest_first),
                        KeysetField(Episode.id, cursor_id, descending=newest_first),
                    ]))
                else:
                    published_raw = values.get("published_at")
                    if published_raw is not None and not isinstance(published_raw, str):
                        raise InvalidCursorError("Invalid episode cursor date")
                    published_at = (
                        datetime.fromisoformat(published_raw)
                        if published_raw is not None
                        else None
                    )
                    # Episodes without a date come last either way.
                    id_after = Episode.id < cursor_id if newest_first else Episode.id > cursor_id
                    if published_at is None:
                        stmt = stmt.where(
                            Episode.published_date.is_(None),
                            id_after,
                        )
                    else:
                        stmt = stmt.where(or_(
                            (
                                Episode.published_date < published_at
                                if newest_first
                                else Episode.published_date > published_at
                            ),
                            and_(
                                Episode.published_date == published_at,
                                id_after,
                            ),
                            Episode.published_date.is_(None),
                        ))
        except (InvalidCursorError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    rows = s.execute(stmt.limit(limit + 1)).mappings().all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    # Every season's episodes together show a video once, with where else it is.
    same_video = _same_video(s, rows) if season_id is None else {}
    items = [
        EpisodeAPIReadView.model_validate({**row, "same_video": same_video.get(row["id"], [])}) for row in rows
    ]

    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        values: dict[str, object] = {
            "kind": "collection-episodes",
            "collection_slug": collection_slug,
            "season_id": season_id,
            "episode_types": episode_types,
            "hide_locked": hide_locked,
            "revision": revision,
            "order": order.value,
            "id": last["id"],
        }
        if by_index:
            values["index"] = last["index"]
            if season_id is not None:
                values["position"] = last["list_position"]
        else:
            published_at = last["published_date"]
            values["published_at"] = (
                published_at.isoformat() if published_at is not None else None
            )
        next_cursor = encode_cursor(values)

    return EpisodeAPIReadViewPage(
        items=items,
        limit=limit,
        total=total,
        collection_total=collection_total,
        locked_total=locked_total,
        next_cursor=next_cursor,
        revision=revision,
    )


def get_recently_indexed_episodes(
        s: Session,
        *,
        limit: int,
) -> list[EpisodeIndexedActivityAPIRead]:
    """Return the newest episode records by the time VODLoft indexed them."""
    rows = s.execute(
        select(
            Episode.id.label("id"),
            Episode.title.label("title"),
            Episode.slug.label("slug"),
            Episode.created_at.label("indexed_at"),
            Collection.title.label("collection_title"),
            Collection.slug.label("collection_slug"),
        )
        .select_from(Episode)
        .join(Collection, Episode.collection_id == Collection.id)
        .order_by(Episode.created_at.desc(), Episode.id.desc())
        .limit(limit)
    ).mappings().all()

    return [
        EpisodeIndexedActivityAPIRead.model_validate(row)
        for row in rows
    ]


def get_episode(s: Session, episode_slug: str) -> EpisodeAPIRead:
    episode = (
        s.query(Episode)
        .filter_by(slug=episode_slug)
        .one_or_none()
    )

    if episode is None:
        raise HTTPException(status_code=404, detail="Episode not found")

    return _episode_api_read(episode)


def request_episode_metadata_refresh(
        s: Session,
        episode_slug: str,
) -> dict[str, bool | int | str]:
    episode = (
        s.query(Episode)
        .filter_by(slug=episode_slug)
        .one_or_none()
    )
    if episode is None:
        raise HTTPException(status_code=404, detail="Episode not found")
    if not refreshes_metadata(episode.source_key):
        raise HTTPException(
            status_code=409,
            detail="This episode is kept up to date by the daily catalogue refresh",
        )

    target = OperationTargetSpec(
        task_key=_METADATA_REFRESH_TASK_KEY,
        resource_type="episode",
        resource_id=episode.id,
    )
    collection = episode.collection
    operation = create_operation(
        s,
        kind="episode.refresh_metadata",
        resource_type="episode",
        resource_id=episode.id,
        title=episode.title,
        targets=[target],
        context={
            "episode_slug": episode.slug,
            "episode_title": episode.title,
            "collection_id": episode.collection_id,
            "collection_slug": collection.slug if collection is not None else None,
            "collection_title": collection.title if collection is not None else None,
        },
    )
    if queue_operation_target_dispatch(s, operation.id, target.resolved_slot_key()):
        episode.metadata_is_final = False
    s.flush()
    return {
        "queued": True,
        "episode_id": episode.id,
        "operation_id": operation.id,
    }


def _episode_or_404(s: Session, episode_slug: str) -> Episode:
    episode = s.query(Episode).filter_by(slug=episode_slug).one_or_none()
    if episode is None:
        raise HTTPException(status_code=404, detail="Episode not found")
    return episode


def episode_season_place(s: Session, episode_slug: str) -> EpisodeSeasonPlaceAPIRead:
    """Where the episode belongs now that its collection's playlists changed. Reading only: nothing is made."""
    from backend.services.link_seasons import belongs_elsewhere, section_list_names

    episode = _episode_or_404(s, episode_slug)
    belonging = belongs_elsewhere(s, episode)
    if belonging is None:
        return EpisodeSeasonPlaceAPIRead(belongs_elsewhere=False)
    collection = episode.collection
    # The Site's own word for the list, such as playlist on YouTube or album on Bandcamp.
    names = NamesAPIRead.model_validate(section_list_names(collection))
    if belonging.link is not None:
        season = belonging.link.season
        return EpisodeSeasonPlaceAPIRead(
            belongs_elsewhere=True, season_name=season.name if season else belonging.link.title,
            link_title=belonging.link.title, link_names=names,
        )
    season = next((season for season in collection.seasons if season.loose), None) if belonging.loose else None
    if season is None and not belonging.loose and episode.published_date is not None:
        season = next((x for x in collection.seasons if x.slug == str(episode.published_date.year)), None)
    name = season.name if season is not None else (
        str(episode.published_date.year) if not belonging.loose and episode.published_date else None
    )
    return EpisodeSeasonPlaceAPIRead(belongs_elsewhere=True, season_name=name, link_names=names)
