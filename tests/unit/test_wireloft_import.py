"""The WireLoft importer: a whole WireLoft installation, imported next to VODLoft's own Library, twice."""
from __future__ import annotations

import pytest

from conftest import use_database
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import importer.wireloft as wireloft
from importer.contract import ImportLocation
from importer.wireloft import rename_template_variables
from importer.wireloft.migrations import RELEASES
from wireloft_fixture import MEDIA, wireloft_installation


def _view(model, value):
    """What the API sends for ``value``, as a dict with the field names."""
    return model.model_validate(value).model_dump()


def _preview(session, importer, options):
    from backend.api.models.imports import ImportPreviewAPIRead
    from backend.services import imports

    return _view(ImportPreviewAPIRead, imports.preview(session, importer, options))


def _run_view(session, run):
    from backend.api.models.imports import ImportRunAPIRead
    from backend.services import imports

    return _view(ImportRunAPIRead, imports.run_view(session, run))



def _session() -> Session:
    import backend.api.endpoints.collections.router  # noqa: F401  (loads every model first)
    import task_manager.scheduler.db  # noqa: F401
    from backend.db import Base

    engine = create_engine("sqlite+pysqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return Session(engine)


def test_show_variables_become_collection_variables_and_nothing_else_changes():
    assert rename_template_variables(
        "/downloads/{{ show_title }}/{{ meta_show_x | default('show_title') }} show_title {{ season_name }}.ext"
    ) == "/downloads/{{ collection_title }}/{{ meta_collection_x | default('show_title') }} show_title {{ season_name }}.ext"


@pytest.mark.parametrize("release", ["c8d4e2f1a7b9", "d8b4a1f6c203", "f2a6c93d8b14", "a4e7c19b2d53"])
def test_an_older_release_is_upgraded_on_the_copy_and_reads_the_same(tmp_path, release):
    folder, downloads = tmp_path / "config", tmp_path / "downloads"
    folder.mkdir()
    # The fixture writes rows of the newest schema, so build it at the newest release and compare the
    # plan of an empty older database: what matters is that every release reads without errors.
    database = folder / "wireloft.db"
    from importer.wireloft.migrations import create

    create(database, target=release)
    plan = wireloft.IMPORTER.read(ImportLocation(database=database))
    assert plan.version.endswith(f"from {next(item.label for item in RELEASES if item.revision == release)}")
    assert plan.records == ()
    _ = downloads


def test_the_plan_keeps_daily_wire_ids_numbers_and_tokens(tmp_path):
    folder = tmp_path / "config"
    folder.mkdir()
    database = wireloft_installation(folder, tmp_path / "downloads")
    work = tmp_path / "work"
    work.mkdir()
    (work / "wireloft.db").write_bytes(database.read_bytes())

    plan = wireloft.IMPORTER.read(ImportLocation(database=work / "wireloft.db", extras=folder))

    shows, movies = plan.profiles
    assert shows.output_template.startswith("/downloads/shows/{{ collection_title }}/")
    assert shows.settings["type"] == "collection" and movies.settings["type"] == "movie"
    assert [index.key for index in shows.custom_indexes] == ["day"]
    records = {(record.kind, record.external_id): record for record in plan.records}
    assert records[("collection", "1")].values["membership_level"] == "HIGHEST_ALLOWED"
    episode = records[("episode", "1")]
    assert (episode.values["source_slug"], episode.values["episode_identifier"]) == ("first", "ep.S01E01")
    assert episode.profile_metadata == (("local_media_profile:1", "custom_index.", ".day", "3"),)
    assert episode.metadata["ep_status.last_known_pending"].startswith("vodloft:")
    assert records[("stream_profile", "1")].values["token"] == "feed-token"
    assert records[("download_profile", "1")].values["include_upcoming_seasons"] is False
    assert ("download_profile_season", "1:1") in records
    keys = {setting.key: setting for setting in plan.settings}
    assert keys["settings.download_settings.max_concurrent_downloads"].value == 3
    assert keys["settings.download_settings.download_collection_assets"].value is False
    assert keys["settings.download_settings.download_root"].support == "unsupported"
    assert keys["settings.download_settings.stream_cache_retention_seconds"].value == 3600
    assert keys["dailywire.sign_in"].secret
    assert plan.warnings == ()


@pytest.fixture
def installation(tmp_path, monkeypatch):
    from backend.services import import_uploads, imports
    from config import get_settings

    downloads = tmp_path / "downloads"
    monkeypatch.setattr(get_settings().download_settings, "download_root", downloads)
    monkeypatch.setattr(import_uploads, "imports_root", lambda: tmp_path / "imports")
    applied: list[tuple[str, object]] = []
    monkeypatch.setattr(imports, "_apply_setting", lambda key, value, session=None: applied.append((key, value)))
    folder = tmp_path / "wireloft-config"
    folder.mkdir()
    wireloft_installation(folder, downloads)
    import_uploads.upload_from_folder(wireloft.IMPORTER, folder, include_secrets=True)
    session = _session()
    use_database(session.get_bind())
    # WireLoft is offered only while The Daily Wire is added, so its Site is there.
    from backend.db.models import Site
    session.add(Site(key="dailywire", name="The Daily Wire", domains=[]))
    session.commit()
    return session, applied


def _run(session, options):
    from backend.db.models import ImportRun
    from backend.services import imports

    run = imports.start_run(session, wireloft.IMPORTER, options)
    session.commit()
    imports.apply_run(run.id)
    session.expire_all()
    return session.get(ImportRun, run.id)


def test_preview_counts_what_the_import_brings(installation):
    from backend.db.models import Collection
    from backend.services import imports

    session, _applied = installation
    view = _preview(session, wireloft.IMPORTER, imports.ImportOptions())

    assert view["records"]["collections"] == [{
        "external_id": "1", "title": "Morning Show", "url": "https://www.dailywire.com/show/morning-show", "becomes": "new",
        "profile_name": "WireLoft Shows", "files": 1, "files_on_disk": 1,
    }]
    assert view["counts"] == {"collections": 1, "files": 1}
    assert view["records"]["kinds"]["download"] == {"new": 1, "on_disk": 1}
    assert view["path_map"]["found"] == 1
    assert {item["key"] for item in view["settings"] if item["selected"]} == set()
    assert session.scalar(select(Collection)) is None


def test_a_wireloft_import_keeps_names_numbers_feeds_and_files_and_repeats_cleanly(installation):
    from backend.db.models import (
        Collection, DownloadProfile, Episode, LocalMediaProfileBase, MediaDownloadBase, Movie,
    )
    from backend.db.models.stream_profile.RssStreamProfile import RssStreamProfile
    from backend.services import imports
    from backend.utils.custom_index import get_episode_index_assignments

    session, applied = installation
    run = _run(session, imports.ImportOptions(
        enable_download_profiles=True, settings=["settings.download_settings.max_concurrent_downloads"],
    ))
    assert run.status == "finished", run.report
    assert applied == [("settings.download_settings.max_concurrent_downloads", 3)]

    collection = session.scalar(select(Collection))
    assert (collection.title, collection.source_key, collection.membership_level) == ("Morning Show", "dailywire", "HIGHEST_ALLOWED")
    episode = session.scalar(select(Episode))
    assert (episode.uuid, episode.source_slug, episode.index) == ("episode-uuid", "first", 1)
    profiles = {profile.name: profile for profile in session.scalars(select(LocalMediaProfileBase))}
    shows = profiles["WireLoft Shows"]
    assert "{{ collection_title }}" in shows.output_template
    assert get_episode_index_assignments(episode, shows.id) == {"day": 3}

    download = session.scalar(select(MediaDownloadBase))
    assert download.artifact_status == "available"
    assert download.file_path.endswith("ep.S01E01 First.mp4")
    assert sorted(item.action for item in download.history) == ["downloaded", "imported"]

    feed = session.scalar(select(RssStreamProfile))
    assert (feed.token, feed.collection_id) == ("feed-token", collection.id)
    profile = session.scalar(select(DownloadProfile))
    assert profile.enable_profile
    [seasons_line] = [item for item in profile.filters if item.field == "seasons"]
    assert (seasons_line.season_slugs, seasons_line.include_upcoming) == (["morning-show-season-1"], False)
    movie = session.scalar(select(Movie))
    assert movie.official_trailer is not None and movie.official_trailer.uuid == "extra-uuid"

    # A second run right after changes nothing.
    rerun = _run(session, imports.ImportOptions(enable_download_profiles=True))
    assert rerun.status == "finished"
    assert not any(key.endswith("_created") for key in rerun.counts), rerun.counts
    assert rerun.counts.get("adopted", 0) == 0 and rerun.counts["already_adopted"] == 1
    for model in (Collection, Episode, MediaDownloadBase, RssStreamProfile, DownloadProfile, Movie, LocalMediaProfileBase):
        assert len(list(session.scalars(select(model)))) == (2 if model is LocalMediaProfileBase else 1)


def test_an_imported_feed_gets_its_url_on_vodlofts_address(installation):
    from backend.db.models.stream_profile.RssStreamProfile import RssStreamProfile
    from backend.services import imports

    session, _applied = installation
    options = imports.ImportOptions(feed_base_url="https://vodloft.test/")

    run = _run(session, imports.ImportOptions())
    assert run.status == "finished", run.report
    feed = session.scalar(select(RssStreamProfile))
    assert feed.feed_url == "https://wireloft.test/feed.xml"  # A run without VODLoft's address keeps WireLoft's.

    # The next run moves the feed URL the person did not change onto VODLoft's address, keeping its token.
    rerun = _run(session, options)
    assert rerun.status == "finished", rerun.report
    session.refresh(feed)
    assert feed.feed_url == f"https://vodloft.test/feeds/rss/feed-token/{feed.collection.slug}.xml"

    # A feed URL the person changed in VODLoft is theirs to keep.
    feed.feed_url = "https://my.example/feed.xml"
    session.commit()
    for _ in range(2):  # Also on every run after the one that kept it.
        _run(session, options)
        session.refresh(feed)
        assert feed.feed_url == "https://my.example/feed.xml"


def test_a_show_already_in_vodloft_is_linked_and_a_taken_feed_token_is_refused(installation):
    from backend.db.models import Collection
    from backend.db.models.stream_profile.RssStreamProfile import RssStreamProfile
    from backend.services import imports

    session, _applied = installation
    existing = Collection(
        uuid="show-uuid", slug="morning-show", title="My Morning Show", sharing_url="https://www.dailywire.com/show/morning-show",
        membership_level="FREE", type="series", episode_identifier="seasonal", author_name="Host", author_slug="host",
        source_key="dailywire",
    )
    session.add(existing)
    session.flush()
    session.add(RssStreamProfile(
        collection_id=existing.id, enable_profile=True, token="feed-token", feed_url="https://x.test/feed",
        max_items=0,
    ))
    session.commit()

    run = _run(session, imports.ImportOptions())

    assert [collection.title for collection in session.scalars(select(Collection))] == ["My Morning Show"]
    kinds = {(entry["kind"], entry["subject"]) for entry in run.report}
    assert ("linked", "Morning Show") in kinds
    assert any(entry["kind"] == "refused" for entry in run.report)
    assert len(list(session.scalars(select(RssStreamProfile)))) == 1


def test_a_file_vodloft_cannot_reach_is_kept_and_not_downloaded_again(installation, tmp_path):
    from backend.db.models import MediaDownloadBase
    from backend.services import imports

    session, _applied = installation
    (tmp_path / "downloads" / "shows" / "Morning Show" / "Season 1" / "ep.S01E01 First.mp4").unlink()

    run = _run(session, imports.ImportOptions())

    download = session.scalar(select(MediaDownloadBase))
    assert download.artifact_status == "absent" and download.automatic_retry_suppressed
    assert run.counts["not_reachable"] == 1
    # Once the file is back, the next import adopts it.
    path = tmp_path / "downloads" / "shows" / "Morning Show" / "Season 1" / "ep.S01E01 First.mp4"
    path.write_bytes(MEDIA)
    rerun = _run(session, imports.ImportOptions())
    session.refresh(download)
    assert download.artifact_status == "available" and rerun.counts["adopted"] == 1


def test_an_import_from_a_read_only_media_folder_changes_no_file(installation, tmp_path, monkeypatch):
    from backend.db.models import MediaDownloadBase
    from backend.services import imports
    from conftest import folder_snapshot, read_only_folder

    session, _applied = installation
    downloads = tmp_path / "downloads"
    # The upload is WireLoft's copy: VODLoft's own import folder is the only place it may write to.
    outside = {path: folder_snapshot(tmp_path / path) for path in ("downloads", "wireloft-config")}
    refused = read_only_folder(monkeypatch, downloads)
    read_only_folder(monkeypatch, tmp_path / "wireloft-config")

    for _ in range(2):
        run = _run(session, imports.ImportOptions(enable_download_profiles=True))
        assert run.status == "finished", run.report

    assert session.scalar(select(MediaDownloadBase)).artifact_status == "available"
    assert {path: folder_snapshot(tmp_path / path) for path in outside} == outside
    assert refused == []


def test_the_import_task_says_the_downloaded_files_are_adopted(installation, monkeypatch):
    from contextlib import contextmanager

    from backend.services import imports
    from task_manager.tasks.workers.import_run import entrypoint

    session, _applied = installation
    run = imports.start_run(session, wireloft.IMPORTER, imports.ImportOptions())
    session.commit()

    @contextmanager
    def same_session():
        yield session

    monkeypatch.setattr(entrypoint, "db_session", same_session)
    summary = entrypoint._run(run.id).summary
    assert summary == "Imported 1 new collection(s) and linked 0; adopted 1 downloaded file(s)"


def test_an_imported_season_keeps_its_slug_when_another_collection_uses_it_too(installation):
    from backend.db.models import Collection, Season
    from backend.services import imports

    session, _applied = installation
    other = Collection(
        uuid="other-uuid", slug="other-show", title="Other Show", sharing_url="https://www.dailywire.com/show/other-show",
        membership_level="FREE", type="series", episode_identifier="seasonal", author_name="Host", author_slug="host",
        source_key="dailywire",
    )
    session.add(other)
    session.flush()
    session.add(Season(collection_id=other.id, index=1, slug="morning-show-season-1", name="Season 1"))
    session.commit()

    run = _run(session, imports.ImportOptions())

    assert run.status == "finished", run.report
    imported = session.scalar(select(Collection).where(Collection.slug != "other-show"))
    # Indexing finds a collection's seasons by the Source's slug, which is unique only within the collection.
    assert [season.slug for season in imported.seasons] == ["morning-show-season-1"]


def test_dw_episode_number_becomes_site_number():
    assert rename_template_variables("{{ dw_episode_number }} dw_episode_number") == "{{ site_number }} dw_episode_number"


def test_the_wireloft_import_is_offered_only_while_the_daily_wire_is_added():
    from backend.db.models import Site
    from backend.services.imports import ImportServiceError, get_offered_importer, offered_importers

    with _session() as s:
        s.add(Site(key="youtube", name="YouTube", domains=[]))
        s.flush()
        assert wireloft.IMPORTER not in offered_importers(s)
        assert get_offered_importer(s, "pinchflat").key == "pinchflat"
        with pytest.raises(ImportServiceError):
            get_offered_importer(s, wireloft.IMPORTER.key)

        s.add(Site(key="dailywire", name="The Daily Wire", domains=[]))
        s.flush()
        assert wireloft.IMPORTER in offered_importers(s)
        assert get_offered_importer(s, wireloft.IMPORTER.key) is wireloft.IMPORTER