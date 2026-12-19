"""Saving a collection's own settings, such as its name, moves the downloaded files an output template names by them,
as the Edit page shows before it saves."""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from test_link_seasons import _collection, _give_files, _index, source  # noqa: F401
from test_ytdlp_collections import _video, session  # noqa: F401


def _in_place(session, *slugs, template="/downloads/{{ collection_title }}/{{ season_name }}/{{ episode_title }}.ext"):
    """Downloaded files of the episodes, each at the path its Local Media Profile gives it now."""
    from backend.db.models import CollectionLocalMediaProfile
    from backend.db.models.media_download import EpisodeMediaDownload
    from backend.services.media_paths import media_destination

    _give_files(session, *slugs)
    session.get(CollectionLocalMediaProfile, 1).output_template = template
    for download in session.scalars(select(EpisodeMediaDownload)):
        download.file_path = str(media_destination(session, download, download.local_media_profile, Path(download.file_path)))
    session.commit()


def _body(session, **changes):
    """The Edit page's settings of the collection as they are, but for ``changes``."""
    from backend.api.models.collection import CollectionAPIUpdate
    from backend.db.models import Collection

    collection = session.query(Collection).one()
    return CollectionAPIUpdate.model_validate({
        "title": collection.title, "author_name": collection.author_name, "sharing_url": collection.sharing_url,
        **changes,
    })


def _preview(session, **changes):
    """The preview of saving ``changes``, in a session that refuses to write: it saves nothing."""
    from backend.api.endpoints.collections.service import preview_collection_update
    from backend.db.core import get_session

    body = _body(session, **changes)
    reading = get_session()
    try:
        return preview_collection_update(reading, "creator", body)
    finally:
        reading.rollback()
        reading.close()


@pytest.fixture
def renames(monkeypatch):
    """The file renames saving queues, each with its Local Media Profiles and whether it writes the metadata again."""
    from types import SimpleNamespace

    from backend.services import collection_file_moves

    queued = []

    def create_operation(_s, operation):
        queued.append((list(operation.local_media_profile_ids), operation.rewrite_metadata))
        return SimpleNamespace(id=f"operation-{len(queued)}")

    monkeypatch.setattr(collection_file_moves, "create_operation", create_operation)
    monkeypatch.setattr(collection_file_moves, "queue_operation_target_dispatch", lambda *_args: None)
    return queued


def _save(session, **changes):
    from backend.api.endpoints.collections.router import collection_update

    collection_update("creator", _body(session, **changes))
    session.expire_all()


def test_a_new_name_shows_the_files_it_moves_and_saves_nothing(source, session):
    from backend.db.models import Collection

    source.videos = [_video("a", 2024), _video("b", 2025)]
    _index(session, _collection(session), source)
    _in_place(session, "a", "b")

    preview = _preview(session, title="Renamed")

    assert [(cause.origin.value, cause.setting, cause.before, cause.after) for cause in preview.causes] == [
        ("collection", "title", "The Creator", "Renamed"),
    ]
    [renamed] = preview.effects.renamed
    assert renamed.count == 2
    assert sorted((Path(f.from_path).parents[1].name, Path(f.to_path).parents[1].name) for f in renamed.files) == [
        ("The Creator", "Renamed"), ("The Creator", "Renamed"),
    ]
    assert [(change.name, change.metadata_rewritten) for change in preview.effects.profile_files] == [("Videos", 2)]
    session.expire_all()
    assert session.query(Collection).one().title == "The Creator"


def test_saving_a_new_name_moves_the_files_and_writes_their_metadata_again(source, session, renames):
    source.videos = [_video("a", 2024)]
    _index(session, _collection(session), source)
    _in_place(session, "a")

    _save(session, title="Renamed")

    assert renames == [([1], True)]


def test_a_name_the_paths_leave_out_moves_nothing_but_still_rewrites_the_metadata(source, session, renames):
    """No file gets another path, so the Edit page shows nothing to move; the metadata still holds the old name."""
    source.videos = [_video("a", 2024)]
    _index(session, _collection(session), source)
    _in_place(session, "a", template="/downloads/{{ episode_title }}.ext")

    preview = _preview(session, title="Renamed")

    assert (preview.causes, preview.effects.renamed) == ([], [])
    _save(session, title="Renamed")
    assert renames == [([1], True)]


def test_other_settings_move_nothing(source, session, renames):
    source.videos = [_video("a", 2024)]
    _index(session, _collection(session), source)
    _in_place(session, "a")

    assert _preview(session, genre="Comedy").effects.renamed == []
    _save(session, genre="Comedy")
    assert renames == []


def test_a_new_author_moves_the_files_named_by_it(source, session):
    source.videos = [_video("a", 2024)]
    _index(session, _collection(session), source)
    _in_place(session, "a", template="/downloads/{{ collection_author }}/{{ episode_title }}.ext")

    preview = _preview(session, author_name="Someone Else")

    assert [(cause.setting, cause.before, cause.after) for cause in preview.causes] == [
        ("author_name", "The Creator", "Someone Else"),
    ]
    assert [Path(f.to_path).parent.name for f in preview.effects.renamed[0].files] == ["Someone Else"]


def test_a_save_that_now_moves_far_more_than_shown_is_refused(source, session, renames):
    from backend.services.change_preview import PreviewChanged

    source.videos = [_video("a", 2024)]
    _index(session, _collection(session), source)
    _in_place(session, "a")
    shown = _preview(session, title="Renamed").fingerprint
    assert shown == _preview(session, title="Renamed").fingerprint

    from backend.api.endpoints.collections.router import collection_update
    with pytest.raises(PreviewChanged):
        collection_update("creator", _body(session, title="Renamed", fingerprint="0" * 16))
    assert renames == []
    collection_update("creator", _body(session, title="Renamed", fingerprint=shown))
    assert renames == [([1], True)]


def _seasons_body(session, **settings):
    from test_move_causes import _body as seasons_body

    return seasons_body(session, **settings)


def test_renaming_a_season_moves_its_files_and_the_review_shows_them(source, session, monkeypatch):
    """A season's name names its folder: the Seasons dialog's review shows the files that move, and saving moves
    them, as it moves those of a video that changes season."""
    from test_move_causes import _review, _save

    from backend.api.endpoints.collections.seasons import service

    renumbered = []
    monkeypatch.setattr(service, "queue_renumber", lambda s, collection, renumber: renumbered.append(renumber))
    source.videos = [_video("a", 2024), _video("b", 2025)]
    _index(session, _collection(session, loose="by_year"), source)
    _in_place(session, "a", "b")
    seasons = [{"id": x.id, "name": f"Year {x.name}" if x.name == "2024" else x.name} for x in _seasons_body(session).seasons]

    review = _review(session, seasons=seasons)

    assert review.effects.moved == []
    [renamed] = review.effects.renamed
    assert [(Path(f.from_path).parent.name, Path(f.to_path).parent.name) for f in renamed.files] == [("2024", "Year 2024")]
    _save(session, seasons=seasons)
    assert renamed and renumbered == [True]


def test_reordering_the_seasons_moves_the_files_named_by_their_number(source, session, monkeypatch):
    from test_move_causes import _review, _save

    from backend.api.endpoints.collections.seasons import service

    renumbered = []
    monkeypatch.setattr(service, "queue_renumber", lambda s, collection, renumber: renumbered.append(renumber))
    source.videos = [_video("a", 2024), _video("b", 2025)]
    _index(session, _collection(session, loose="by_year", identifier="date_based"), source)
    _in_place(session, "a", "b", template="/downloads/{{ collection_title }}/S{{ season_number }}/{{ episode_title }}.ext")
    seasons = [{"id": x.id, "name": x.name} for x in reversed(_seasons_body(session).seasons)]

    review = _review(session, seasons=seasons, custom_season_order=True)

    assert sorted((Path(f.from_path).parent.name, Path(f.to_path).parent.name) for f in review.effects.renamed[0].files) == [
        ("S2024", "S2"), ("S2025", "S1"),
    ]
    _save(session, seasons=seasons, custom_season_order=True)
    assert renumbered == [False]


def test_a_new_season_name_the_paths_leave_out_moves_nothing(source, session, monkeypatch):
    from test_move_causes import _review

    source.videos = [_video("a", 2024)]
    _index(session, _collection(session, loose="by_year"), source)
    _in_place(session, "a", template="/downloads/{{ collection_title }}/{{ episode_title }}.ext")
    seasons = [{"id": x.id, "name": "Renamed"} for x in _seasons_body(session).seasons]

    assert _review(session, seasons=seasons).effects.renamed == []


def _grouped(session):
    """The collection, grouped under a creator of its own name."""
    from backend.db.models import Collection, Creator

    creator = Creator(uuid="uuid-the-creator", slug="the-creator", title="The Creator")
    session.add(creator)
    session.query(Collection).one().creator = creator
    session.commit()


def test_renaming_or_leaving_the_creator_moves_the_files_named_by_it(source, session, renames):
    from backend.db.core import run_write_transaction
    from backend.db.models import Collection, Creator
    from backend.services import creators

    source.videos = [_video("a", 2024)]
    _index(session, _collection(session), source)
    _grouped(session)
    _in_place(session, "a", template="/downloads/{{ creator_title }}/{{ episode_title }}.ext")

    run_write_transaction(lambda s: creators.rename_creator(s.query(Creator).one(), "Renamed"))
    assert renames == [([1], True)]
    run_write_transaction(lambda s: creators.leave_creator(s, s.query(Collection).one()))
    assert renames == [([1], True), ([1], True)]


def test_a_new_creator_name_the_paths_leave_out_still_rewrites_the_metadata(source, session, renames):
    """The metadata holds the author, which is the creator's name."""
    from backend.db.core import run_write_transaction
    from backend.db.models import Creator
    from backend.services import creators

    source.videos = [_video("a", 2024)]
    _index(session, _collection(session), source)
    _grouped(session)
    _in_place(session, "a", template="/downloads/{{ episode_title }}.ext")

    run_write_transaction(lambda s: creators.rename_creator(s.query(Creator).one(), "Renamed"))
    assert renames == [([1], True)]


def test_a_new_creator_name_shows_the_files_it_moves_and_saves_nothing(source, session):
    from backend.api.endpoints.creators.service import preview_creator_update
    from backend.api.models.creator import CreatorAPIUpdate
    from backend.db.core import get_session
    from backend.db.models import Creator

    source.videos = [_video("a", 2024)]
    _index(session, _collection(session), source)
    _grouped(session)
    _in_place(session, "a", template="/downloads/{{ creator_title }}/{{ episode_title }}.ext")

    reading = get_session()
    try:
        preview = preview_creator_update(reading, "the-creator", CreatorAPIUpdate(title="Renamed"))
    finally:
        reading.rollback()
        reading.close()

    assert {(cause.setting, cause.before, cause.after) for cause in preview.causes} == {
        ("creator_title", "The Creator", "Renamed"), ("author_name", "The Creator", "Renamed"),
    }
    assert [Path(f.to_path).parent.name for f in preview.effects.renamed[0].files] == ["Renamed"]
    session.expire_all()
    assert session.query(Creator).one().title == "The Creator"


def test_custom_metadata_moves_the_files_named_by_it(source, session, renames):
    from backend.api.endpoints.custom_metadata.router import collection_custom_metadata_update
    from backend.api.endpoints.custom_metadata.service import preview_collection_metadata
    from backend.api.models.custom_metadata import CustomMetadataAPIUpdate
    from backend.db.core import get_session

    source.videos = [_video("a", 2024)]
    _index(session, _collection(session), source)
    _in_place(session, "a", template="/downloads/{{ meta_collection_show or 'none' }}/{{ episode_title }}.ext")
    body = CustomMetadataAPIUpdate(custom_metadata={"show": "My Show"})

    reading = get_session()
    try:
        preview = preview_collection_metadata(reading, "creator", body)
    finally:
        reading.rollback()
        reading.close()

    # A field that is new was empty before.
    assert [(cause.setting, cause.before, cause.after) for cause in preview.causes] == [("metadata.show", None, "My Show")]
    assert [(Path(f.from_path).parent.name, Path(f.to_path).parent.name) for f in preview.effects.renamed[0].files] == [
        ("none", "My Show"),
    ]
    collection_custom_metadata_update("creator", body.model_copy(update={"fingerprint": preview.fingerprint}))
    assert renames == [([1], True)]
    # Removing the field takes it from the collection again.
    collection_custom_metadata_update("creator", CustomMetadataAPIUpdate(removed_fields=["show"]))
    assert renames == [([1], True), ([1], True)]


def _movie(session, template="/downloads/movies/{{ movie_title }}.ext"):
    """A movie downloaded by a Video profile that names its file by ``template``, at the path it gives it now."""
    from backend.db.models import Movie, MovieMediaDownload, VideoLocalMediaProfile
    from backend.services.media_paths import media_destination
    from backend.types.media_types import MediaType
    from conftest import available_artifact

    profile = VideoLocalMediaProfile(
        slug="movies", name="Movies", output_template=template, preferred_format="format_1080p",
    )
    movie = Movie(
        source_key="dailywire", uuid="movie-uuid", type=MediaType.MOVIE.value, slug="movie", title="Movie",
        extended_title="Movie", author_name="Director", duration=3600,
    )
    download = MovieMediaDownload(media=movie, local_media_profile=profile, file_path="/x.mp4", **available_artifact())
    session.add(download)
    session.flush()
    download.file_path = str(media_destination(session, download, profile, Path("x.mp4")))
    session.commit()
    return movie


def _movie_body(movie, **changes):
    from backend.api.models.movie import MovieAPIUpdate

    return MovieAPIUpdate.model_validate({
        "title": movie.title, "author_name": movie.author_name, "extended_title": movie.extended_title, **changes,
    })


def test_a_movie_s_new_name_shows_the_file_it_moves(session):
    from backend.api.endpoints.movies.service import preview_movie_update
    from backend.db.core import get_session

    movie = _movie(session)
    reading = get_session()
    try:
        preview = preview_movie_update(reading, "movie", _movie_body(movie, title="Renamed"))
    finally:
        reading.rollback()
        reading.close()

    assert [(cause.origin.value, cause.setting, cause.before, cause.after) for cause in preview.causes] == [
        ("movie", "title", "Movie", "Renamed"),
    ]
    [renamed] = preview.effects.renamed
    [moved] = renamed.files
    assert (Path(moved.from_path).name, Path(moved.to_path).name) == ("Movie.mp4", "Renamed.mp4")


def test_a_movie_s_producer_the_path_leaves_out_moves_nothing(session):
    from backend.api.endpoints.movies.service import preview_movie_update
    from backend.db.core import get_session

    movie = _movie(session)
    reading = get_session()
    try:
        preview = preview_movie_update(reading, "movie", _movie_body(movie, author_name="Someone else"))
    finally:
        reading.rollback()
        reading.close()

    assert preview.effects.renamed == []


def test_saving_a_movie_s_new_name_renames_its_profile_s_files(session, monkeypatch):
    from backend.api.endpoints.movies.router import movie_update
    from backend.services import movie_file_moves

    movie = _movie(session)
    renamed = []
    monkeypatch.setattr(
        movie_file_moves, "request_movie_local_media_profile_file_rename",
        lambda _s, profile: renamed.append(profile.slug),
    )

    movie_update("movie", _movie_body(movie, title="Renamed"))
    assert renamed == ["movies"]

    renamed.clear()
    movie_update("movie", _movie_body(movie, title="Renamed"))
    assert renamed == []
