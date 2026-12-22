"""The Seasons dialog's preview, for every change the dialog can make: the seasons it shows are the seasons the
collection has once the change is saved, its lists are listed again, and the user moved what the Move dialog offers."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from test_link_seasons import _collection, _give_files, _index, _list, _seasons, _update, links_source, source  # noqa: F401
from test_ytdlp_collections import _video, session  # noqa: F401


def _body(session, change):
    """The dialog as it opens, with ``change`` made to it."""
    from backend.api.endpoints.collections.seasons.service import seasons_view
    from backend.api.models.collection_seasons import CollectionSeasonsAPIUpdate

    view = seasons_view(session, "creator")
    session.rollback()
    data = dict(
        seasons=[{"id": x.id, "name": x.name} for x in view.seasons], custom_season_order=view.custom_season_order,
        link_seasons=view.link_seasons, loose_videos=view.loose_videos,
        repeat_videos=view.repeat_videos, outside_videos=view.outside_videos,
        playlists=[
            {"id": p.id, "enabled": p.enabled, "season_id": p.season_id, "as_season": p.as_season} for p in view.playlists
        ],
    )
    change(view, data)
    return CollectionSeasonsAPIUpdate(**data)


def _playlist(view, title):
    return next(p for p in view.playlists if p.title == title)


def _set_playlist(data, view, title, **fields):
    playlist_id = _playlist(view, title).id
    for playlist in data["playlists"]:
        if playlist["id"] == playlist_id:
            playlist.update(fields)


def _preview(service, body):
    """The preview, in a session that refuses to write: the planner saves nothing."""
    from backend.db.core import get_session

    s = get_session()
    try:
        return service.preview_seasons(s, "creator", body)
    finally:
        s.close()


def _preview_matches_saving(session, source, collection, change, monkeypatch, *, listed=True):
    """Preview ``change``, check it saved nothing, then save it, list the collection again and move what waits for
    the Move dialog: the preview showed the seasons that leaves."""
    from backend.api.endpoints.collections.seasons import service
    from backend.db.core import run_write_transaction
    from backend.db.models import Collection
    from backend.services.link_seasons import moved_episodes
    from backend.services.reconcile import ReconcileScope, reconcile
    from task_manager.tasks.helpers.listed_collections import index_listed_collection
    from task_manager.tasks.workers.remove_left_episodes.service import run_remove_left_episodes

    monkeypatch.setattr(service, "queue_renumber", lambda s, c, renumber: None)
    before = _seasons(session)
    body = _body(session, change)
    preview = _preview(service, body)
    assert _seasons(session) == before

    run_write_transaction(lambda s: service.update_seasons(s, "creator", body))
    session.expire_all()
    if listed:
        # The listing the save asks for is the user's change, as the Seasons dialog's save queues it.
        index_listed_collection(session, collection_id=collection.id, source=source, by_user=True)
        session.expire_all()
    # The task the save queued deletes the files of the downloaded videos that left, and then the videos.
    session.rollback()
    run_remove_left_episodes(session, collection_id=collection.id)
    session.expire_all()
    if moved_episodes(session, session.get(Collection, collection.id)):
        session.rollback()
        run_write_transaction(lambda w: reconcile(w, ReconcileScope.of_collection(w.get(Collection, collection.id)), renumber={}))
    assert [(x.name, x.season_number, x.episode_count) for x in preview.seasons] == [
        (name, number, len(episodes)) for name, number, episodes in _seasons(session)
    ]


def _view(session):
    from backend.api.endpoints.collections.seasons.service import seasons_view

    view = seasons_view(session, "creator")
    session.rollback()
    return view


def _season_id(view, name):
    return next(x.id for x in view.seasons if x.name == name)


CHANNEL_CHANGES = {
    "one season for videos in no list": lambda v, d: d.update(loose_videos="one_season"),
    "a season per year for videos in no list": lambda v, d: d.update(loose_videos="by_year"),
    "the lists contents only and the rest by year": lambda v, d: (
        _set_playlist(d, v, "One", as_season=False), _set_playlist(d, v, "Two", as_season=False),
        d.update(loose_videos="by_year")),
    "a list switched off": lambda v, d: (d.update(link_seasons="on"), _set_playlist(d, v, "One", enabled=False)),
    "lists off": lambda v, d: d.update(link_seasons="off"),
    "every list contents only": lambda v, d: (
        _set_playlist(d, v, "One", as_season=False), _set_playlist(d, v, "Two", as_season=False)),
    "a feed a season of its own": lambda v, d: d.update(feed_seasons={"videos": None}),
    "lists off and one season": lambda v, d: d.update(link_seasons="off", loose_videos="one_season"),
    "a list joins another's season": lambda v, d: _set_playlist(d, v, "Two", season_id=_playlist(v, "One").season_id),
    "a list no season of its own": lambda v, d: _set_playlist(d, v, "One", as_season=False),
    "a list's season deleted": lambda v, d: d.update(removed_seasons=[_season_id(v, "One")]),
    "the season of videos in no list deleted": lambda v, d: d.update(removed_seasons=[x.id for x in v.seasons if x.loose]),
    "a video in each of its seasons": lambda v, d: d.update(repeat_videos="each_season"),
    "lists off and a season per year": lambda v, d: d.update(link_seasons="off", loose_videos="by_year"),
    "the user's own order": lambda v, d: (d.update(custom_season_order=True), d["seasons"].reverse()),
}


@pytest.mark.parametrize("loose", ["one_season", "by_year"])
@pytest.mark.parametrize("files", [False, True], ids=["no files", "downloaded"])
@pytest.mark.parametrize("change", list(CHANNEL_CHANGES))
def test_a_channel_collection(source, session, change, files, loose, monkeypatch):
    source.videos = [
        _video("a", 2023), _video("b", 2023, 6), _video("c", 2024), _video("d", 2024, 6), _video("e", 2025), _video("f", 2025, 6),
    ]
    source.lists = [_list("PLone", "One"), _list("PLtwo", "Two")]
    source.items = {"PLone": ("a", "c", "f"), "PLtwo": ("c", "d")}
    collection = _collection(session, mode="on", loose=loose)
    _index(session, collection, source)
    if files:
        _give_files(session, "a", "b", "c", "e")

    _preview_matches_saving(session, source, collection, CHANNEL_CHANGES[change], monkeypatch)


@pytest.mark.parametrize("files", [False, True], ids=["no files", "downloaded"])
def test_a_video_back_in_one_season_only(source, session, files, monkeypatch):
    from backend.api.endpoints.collections.seasons import service
    from backend.db.core import run_write_transaction

    source.videos = [_video("a", 2023), _video("c", 2024), _video("d", 2024, 6)]
    source.lists = [_list("PLone", "One"), _list("PLtwo", "Two")]
    source.items = {"PLone": ("a", "c"), "PLtwo": ("c", "d")}
    collection = _collection(session, mode="on")
    _index(session, collection, source)
    body = _body(session, lambda v, d: d.update(repeat_videos="each_season"))
    run_write_transaction(lambda s: service.update_seasons(s, "creator", body))
    session.expire_all()
    assert _seasons(session) == [("One", 1, ["a", "c"]), ("Two", 2, ["c", "d"])]
    if files:
        _give_files(session, "c")

    _preview_matches_saving(
        session, source, collection, lambda v, d: d.update(repeat_videos="one_season"), monkeypatch, listed=False,
    )


@pytest.mark.parametrize("to", ["one_season", "by_year"])
@pytest.mark.parametrize("files", [False, True], ids=["no files", "downloaded"])
def test_a_collection_of_one_playlist(source, session, to, files, monkeypatch):
    source.videos = [_video("a", 2020), _video("b", 2021), _video("c", 2021, 6), _video("d", 2022), _video("e", 2026)]
    collection = _collection(
        session, mode="off", loose="by_year" if to == "one_season" else "one_season",
        url="https://seasons.example/playlist?list=PLall",
    )
    collection.kind = "list"
    session.commit()
    _index(session, collection, source)
    if files:
        _give_files(session, "a", "b", "c", "d")

    _preview_matches_saving(session, source, collection, lambda v, d: d.update(loose_videos=to), monkeypatch, listed=False)


LINKS_CHANGES = {
    "holds only what its lists have": lambda v, d: d.update(outside_videos="only"),
    "holds only what its lists have, by year": lambda v, d: (
        d.update(outside_videos="only", loose_videos="by_year"), _set_playlist(d, v, "One", as_season=False)),
    "adds the videos of its lists": lambda v, d: d.update(outside_videos="add"),
    "a link the user added removed": lambda v, d: d.update(outside_videos="only", removed_links=[_playlist(v, "Mine").id]),
    "a list switched off": lambda v, d: (
        d.update(outside_videos="only", link_seasons="on"), _set_playlist(d, v, "One", enabled=False),
    ),
}


@pytest.mark.parametrize("files", [False, True], ids=["no files", "downloaded"])
@pytest.mark.parametrize("change", list(LINKS_CHANGES))
def test_a_collection_with_links_the_user_adds(links_source, session, change, files, monkeypatch):
    from backend.api.endpoints.collections.seasons.service import AddedLink
    from backend.db.models import Collection, Episode

    source = links_source
    source.videos = [_video("a", 2024), _video("b", 2025), _video("c", 2025, 6)]
    source.lists = [_list("PLone", "One")]
    source.items = {"PLone": ("a",), "PLmine": ("b", "x")}
    source.outside = {"a": _video("a", 2024), "b": _video("b", 2025), "x": _video("x", 2023)}
    collection = _collection(session, mode="on")
    _index(session, collection, source)
    if change in ("a link the user added removed", "a list switched off"):
        mine = AddedLink("PLmine", "https://seasons.example/playlist?list=PLmine", "Mine", None, "seasons")
        _update(session, added=[mine], outside_videos="only")
        _index(session, session.get(Collection, collection.id), source)
    if files:
        _give_files(session, *session.scalars(select(Episode.source_slug).where(Episode.source_slug.in_(("a", "b", "c")))))

    _preview_matches_saving(session, source, collection, LINKS_CHANGES[change], monkeypatch)


def test_a_list_switched_on_whose_videos_are_not_listed_yet_gets_its_season_at_once(source, session):
    """The preview does not fetch a list that may be long: a list VODLoft has not listed yet gets its season, empty
    until VODLoft has listed it."""
    from backend.api.endpoints.collections.seasons import service
    from backend.db.core import run_write_transaction
    from backend.db.models import CollectionList, CollectionListItem
    from sqlalchemy import delete

    source.videos = [_video("a", 2024), _video("b", 2024, 2)]
    source.lists = [_list("PLtour", "The Tour")]
    source.items = {"PLtour": ("b",)}
    collection = _collection(session, loose="one_season")
    _index(session, collection, source)

    # Switched off, it lost its season; VODLoft never listed it, as a list the collection skipped.
    _update(session, playlists=[{"id": _playlist(_view(session), "The Tour").id, "enabled": False, "season_id": None}])

    def never_listed(s):
        tour = s.scalars(select(CollectionList).where(CollectionList.ref == "PLtour")).one()
        s.execute(delete(CollectionListItem).where(CollectionListItem.list_id == tour.id))

    run_write_transaction(never_listed)
    session.expire_all()
    assert "The Tour" not in [name for name, _number, _episodes in _seasons(session)]
    body = _body(session, lambda view, data: _set_playlist(data, view, "The Tour", enabled=True, as_season=True, season_id=None))
    preview = _preview(service, body)
    tour = next(x for x in preview.seasons if x.name == "The Tour")
    assert tour.episode_count == 0
    assert [(x.list_id, x.link, x.season_id) for x in preview.list_seasons] == [
        (_playlist(_view(session), "The Tour").id, None, tour.id),
    ]


def _never_listed(session, ref):
    """The list as one the collection has but VODLoft never listed: switched off, and nothing known of what it holds."""
    from sqlalchemy import delete
    from backend.db.models import CollectionList, CollectionListItem

    playlist = session.scalar(select(CollectionList).where(CollectionList.ref == ref))
    session.execute(delete(CollectionListItem).where(CollectionListItem.list_id == playlist.id))
    playlist.enabled = False
    session.commit()
    return playlist.id


def test_the_review_of_a_list_switched_on_plans_with_what_the_dialog_listed_and_saving_takes_it_along(
    source, session, monkeypatch,
):
    from backend.api.endpoints.collections.seasons import service
    from backend.db.core import get_session, run_write_transaction
    from backend.db.models import CollectionListItem

    renumbered = []
    monkeypatch.setattr(service, "queue_renumber", lambda s, c, renumber: renumbered.append(renumber))
    monkeypatch.setattr(service, "reindex_collection", lambda s, c, by_user: None)
    source.videos = [_video("a", 2023), _video("b", 2024)]
    source.lists = [_list("PLone", "One"), _list("PLtwo", "Two")]
    source.items = {"PLone": ("a",), "PLtwo": ("b",)}
    collection = _collection(session)
    _index(session, collection, source)
    two = _never_listed(session, "PLtwo")
    _index(session, collection, source)
    _give_files(session, "b")
    assert _seasons(session) == [("Not in playlist", 1, ["b"]), ("One", 2, ["a"])]
    assert not next(p for p in service.seasons_view(session, "creator").playlists if p.id == two).listed
    session.rollback()

    body = _body(session, lambda v, d: _set_playlist(d, v, "Two", enabled=True))
    listed = service.Listed(lists={two: ("b",)})
    reading = get_session()
    try:
        # Without the listing, VODLoft can't tell what the list moves; with it, the review says.
        assert service.review_seasons(reading, "creator", body).effects.moved == []
        review = service.review_seasons(reading, "creator", body, listed)
    finally:
        reading.close()
    assert [(part.to_season, part.count, part.files_moved) for part in review.effects.moved] == [("Two", 1, 1)]
    assert "Two" in review.effects.new_seasons and review.effects.deleted_seasons == ["Not in playlist"]
    assert _seasons(session) == [("Not in playlist", 1, ["b"]), ("One", 2, ["a"])]

    run_write_transaction(lambda s: service.update_seasons(s, "creator", body, (), listed))

    assert [(name, slugs) for name, _, slugs in _seasons(session)] == [("One", ["a"]), ("Two", ["b"])]
    assert session.scalars(select(CollectionListItem.source_slug).where(CollectionListItem.list_id == two)).all() == ["b"]
    assert renumbered == [True]


def test_a_link_the_user_adds_can_be_part_of_the_collection(links_source, session, monkeypatch):
    from backend.api.endpoints.collections.seasons import service
    from backend.api.endpoints.collections.seasons.service import AddedLink
    from backend.db.models import CollectionList

    monkeypatch.setattr(service, "reindex_collection", lambda s, c, by_user: None)
    collection = _collection(session)
    _index(session, collection, links_source)
    mine = AddedLink("PLmine", "https://seasons.example/playlist?list=PLmine", "Mine", None, "seasons", as_season=False)

    _update(session, added=[mine], outside_videos="add")

    assert session.scalar(select(CollectionList.as_season).where(CollectionList.ref == "PLmine")) is False


def test_the_dialog_lists_each_list_once_and_keeps_what_it_listed_until_it_closes(monkeypatch):
    import threading
    from backend.services import list_previews
    from backend.services.list_previews import ListingState, ListToList, forget_listings, listings, start_listings
    from sources import ItemRef

    asked = []
    release = threading.Event()

    def listing(wanted):
        asked.append(wanted.url)
        release.wait(5)
        return tuple(ItemRef(slug, f"https://seasons.example/watch?v={slug}") for slug in ("a", "b"))

    monkeypatch.setattr(list_previews, "_list", listing)
    one = ListToList("seasons", "https://seasons.example/playlist?list=PLone", list_id=1)
    start_listings("creator", "token-one", [one])
    # Asked again while it runs, such as by the review: it is not listed again.
    start_listings("creator", "token-one", [one])
    assert [listing.state for listing in listings("creator", "token-one")] == [ListingState.LISTING]

    release.set()
    while listings("creator", "token-one")[0].state is ListingState.LISTING:
        threading.Event().wait(0.01)
    start_listings("creator", "token-one", [one])
    assert [(item.list_id, item.state, item.slugs) for item in listings("creator", "token-one")] == [
        (1, ListingState.LISTED, ("a", "b")),
    ]
    assert asked == [one.url]
    # Another dialog has listings of its own.
    assert listings("creator", "token-two") == []

    forget_listings("creator", "token-one")
    assert listings("creator", "token-one") == []


def test_the_user_names_the_season_of_a_link_they_add_before_saving(links_source, session, monkeypatch):
    from backend.api.endpoints.collections.seasons import service
    from backend.api.endpoints.collections.seasons.service import AddedLink
    from backend.db.core import get_session

    monkeypatch.setattr(service, "queue_renumber", lambda s, c, renumber: None)
    monkeypatch.setattr(service, "reindex_collection", lambda s, c, by_user: None)
    url = "https://seasons.example/playlist?list=PLmine"
    # The link lists a video the collection has, which the preview can place without looking it up.
    links_source.videos = [_video("a", 2024), _video("b", 2025)]
    links_source.items = {"PLmine": ("b",)}
    collection = _collection(session, mode="on")
    _index(session, collection, links_source)
    listed = service.Listed(links={url: ("b",)})

    body = _body(session, lambda v, d: d.update(link_seasons="on", added_links=[
        {"url": url, "title": "Mine", "as_season": True, "season_name": " My season "},
    ]))
    reading = get_session()
    try:
        preview = service.preview_seasons(reading, "creator", body, listed)
    finally:
        reading.close()
    named = next(x for x in preview.seasons if x.name == "My season")
    assert [(x.link, x.season_id) for x in preview.list_seasons] == [(url, named.id)]
    assert "Mine" not in [x.name for x in preview.seasons]

    mine = AddedLink("PLmine", url, "Mine", None, "seasons", season_name=" My season ", items=("b",))
    _update(session, added=[mine], link_seasons="on")

    assert ("My season", ["b"]) in [(name, slugs) for name, _number, slugs in _seasons(session)]


@pytest.mark.parametrize("named, name", [(None, "Mine"), ("My season", "My season")], ids=["unnamed", "named"])
def test_a_link_the_user_adds_that_is_not_listed_yet_has_its_season_from_the_start(links_source, session, named, name):
    from backend.api.endpoints.collections.seasons import service
    from backend.db.core import get_session

    url = "https://seasons.example/playlist?list=PLmine"
    links_source.videos = [_video("a", 2024)]
    collection = _collection(session, mode="on")
    _index(session, collection, links_source)

    body = _body(session, lambda v, d: d.update(link_seasons="on", added_links=[
        {"url": url, "title": "Mine", "as_season": True, "season_name": named},
    ]))
    reading = get_session()
    try:
        preview = service.preview_seasons(reading, "creator", body)
    finally:
        reading.close()
    season = next(x for x in preview.seasons if x.name == name)
    assert season.episode_count == 0
    assert [(x.link, x.season_id) for x in preview.list_seasons] == [(url, season.id)]


@pytest.mark.parametrize("named, name", [(None, "Mine"), ("My season", "My season")], ids=["unnamed", "named"])
def test_the_season_of_a_link_of_videos_the_collection_lacks_is_made_when_saving_and_fills_once_looked_up(
    links_source, session, monkeypatch, named, name,
):
    from backend.api.endpoints.collections.seasons import service
    from backend.api.endpoints.collections.seasons.service import AddedLink
    from backend.db.models import Collection

    monkeypatch.setattr(service, "queue_renumber", lambda s, c, renumber: None)
    monkeypatch.setattr(service, "reindex_collection", lambda s, c, by_user: None)
    links_source.videos = [_video("a", 2024)]
    links_source.outside = {"a": _video("a", 2024), "x": _video("x", 2023)}
    links_source.items = {"PLmine": ("x",)}
    collection = _collection(session, mode="on")
    _index(session, collection, links_source)

    mine = AddedLink("PLmine", "https://seasons.example/playlist?list=PLmine", "Mine", None, "seasons", season_name=named)
    _update(session, added=[mine], link_seasons="on", outside_videos="add")
    # Saved before VODLoft looked its videos up, the season is there already.
    assert (name, []) in [(season, slugs) for season, _number, slugs in _seasons(session)]
    _index(session, session.get(Collection, collection.id), links_source)

    assert (name, ["x"]) in [(season, slugs) for season, _number, slugs in _seasons(session)]


def _review_after_lookups(service, session, body, slug="creator"):
    """The dialog's review once the dialog listed and looked up what it needs, as the dialog asks for it again while
    the review waits."""
    import time

    from backend.db.core import get_session
    from backend.services.list_previews import listings

    for _ in range(200):
        reading = get_session()
        try:
            review = service.review_seasons(
                reading, slug, body, service.Listed.of(listings(slug, body.listing_token)),
            )
        finally:
            reading.close()
        if review.busy is None:
            return review
        time.sleep(0.02)
    raise AssertionError(f"The review still waits: {review.busy}")


@pytest.mark.parametrize("profile, filters, downloads", [
    (None, (), []),
    ("off", (), []),
    ("on", (), [("Videos", 0, 0, 2)]),
    # Only the newest video: the new one from 2025 takes the place of the downloaded one from 2024, which goes.
    ("on", ("latest",), [("Videos", 1, 0, 1)]),
], ids=["no profile", "profile off", "profile on", "latest one"])
def test_the_review_says_what_each_download_profile_downloads_of_the_videos_that_join(
    links_source, session, monkeypatch, profile, filters, downloads,
):
    from conftest import available_artifact
    from profile_filters import latest, with_filters

    from backend.api.endpoints.collections.seasons import service
    from backend.db.models import CollectionLocalMediaProfile, DownloadProfile, Episode
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.services.list_previews import ListToList, forget_listings, start_listings

    url = "https://seasons.example/playlist?list=PLmine"
    links_source.videos = [_video("a", 2024)]
    links_source.outside = {"x": _video("x", 2025), "y": _video("y", 2023)}
    links_source.items = {"PLmine": ("x", "y")}
    collection = _collection(session, mode="on")
    collection.outside_videos = "add"
    session.commit()
    _index(session, collection, links_source)
    if profile is not None:
        session.add(CollectionLocalMediaProfile(
            id=1, slug="videos", name="Videos", preferred_format="format_1080p",
            output_template="/downloads/{{ collection_title }}/{{ episode_title }}.ext",
        ))
        session.flush()
        download_profile = DownloadProfile(collection_id=collection.id, local_media_profile_id=1, enable_profile=profile == "on")
        session.add(with_filters(download_profile, *(latest(1) for _ in filters)))
        session.flush()
        session.add(EpisodeMediaDownload(
            type="episode", media_item_id=session.scalar(select(Episode.id).where(Episode.source_slug == "a")),
            local_media_profile_id=1, download_profile_id=download_profile.id, file_path="/downloads/a.mp4",
            **available_artifact(),
        ))
    session.commit()

    token = "dialog-token"
    start_listings("creator", token, [ListToList("seasons", url, link=url)])
    body = _body(session, lambda v, d: d.update(link_seasons="on", listing_token=token, added_links=[
        {"url": url, "title": "Mine", "as_season": True},
    ]))
    try:
        review = _review_after_lookups(service, session, body)
    finally:
        forget_listings("creator", token)

    assert review.effects.joining == 2 and review.effects.joining_unknown == 0
    assert [(x.name, x.removed, x.no_longer_wanted, x.newly_wanted) for x in review.effects.downloads] == downloads


def test_without_a_dialog_to_look_them_up_the_review_does_not_know_what_is_downloaded_of_the_videos_that_join(
    links_source, session,
):
    from backend.api.endpoints.collections.seasons import service
    from backend.db.core import get_session

    url = "https://seasons.example/playlist?list=PLmine"
    links_source.videos = [_video("a", 2024)]
    links_source.outside = {"x": _video("x", 2025)}
    links_source.items = {"PLmine": ("x",)}
    collection = _collection(session, mode="on")
    collection.outside_videos = "add"
    session.commit()
    _index(session, collection, links_source)

    body = _body(session, lambda v, d: d.update(link_seasons="on", added_links=[{"url": url, "title": "Mine", "as_season": True}]))
    reading = get_session()
    try:
        review = service.review_seasons(reading, "creator", body, service.Listed(links={url: ("x",)}))
    finally:
        reading.close()

    assert (review.effects.joining, review.effects.joining_unknown) == (1, 1)
