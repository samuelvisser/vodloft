from __future__ import annotations

import json

from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker


# One migration per VODLoft release, oldest first. Each keeps the revision a
# released version stored, so databases from any release upgrade from there.
RELEASE_REVISIONS = (
    ("0.1.0", "f4abb559e3ab"),
    ("0.2.0", "a7e4c2d91b35"),
    ("0.3.0", "c41e7a9d3f58"),
    ("0.4.0", "e6a2c9d4f817"),
    ("0.5.0", "817515eb8209"),
    ("0.6.0", "d0f28c7f863e"),
    ("0.7.0", "c89f1a5ea2ba"),
    ("0.8.0", "bb0e7c5e17cc"),
    ("0.9.0", "2f7a91c4d8e3"),
    ("0.9.1", "5b8e2d4c9a17"),
    ("0.10.0", "4c7e19a2b6d0"),
    ("0.10.1", "c41e7d09b2a8"),
    ("1.0.0", "53ccf2a15914"),
    ("1.0.0rc2", "5cbc956a5e2c"),
    ("1.0.0rc3", "63c37d1837f0"),
)
VODLOFT_0_1_0_REVISION = "f4abb559e3ab"
VODLOFT_0_5_0_REVISION = "817515eb8209"
VODLOFT_0_6_0_REVISION = "d0f28c7f863e"
VODLOFT_0_7_0_REVISION = "c89f1a5ea2ba"
VODLOFT_0_8_0_REVISION = "bb0e7c5e17cc"
VODLOFT_0_9_0_REVISION = "2f7a91c4d8e3"
VODLOFT_0_9_1_REVISION = "5b8e2d4c9a17"
VODLOFT_0_10_0_REVISION = "4c7e19a2b6d0"
VODLOFT_0_10_1_REVISION = "c41e7d09b2a8"
VODLOFT_1_0_0_REVISION = "53ccf2a15914"
VODLOFT_1_0_0RC2_REVISION = "5cbc956a5e2c"
VODLOFT_1_0_0RC3_REVISION = "63c37d1837f0"
HEAD_REVISION = "b6f2d8a41c93"
# The last revision before NPO Start became a Site of the yt-dlp Source.
BEFORE_NPO_THROUGH_YTDLP_REVISION = "38825ebb4254"
# The last revision before stream profiles got a scope.
BEFORE_STREAM_PROFILE_SCOPES_REVISION = "9d3f6b2a71c4"


@pytest.fixture
def migration_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point the shared DB layer at a disposable SQLite file."""
    from backend.db import core

    database_path = tmp_path / "migration-test.db"
    engine = create_engine(
        f"sqlite:///{database_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    monkeypatch.setattr(core, "_engine", engine)
    monkeypatch.setattr(core, "_SessionLocal", session_factory)
    monkeypatch.setattr(core, "_db_path", database_path)

    yield database_path, engine
    engine.dispose()


def test_migration_history_has_one_migration_per_release(migration_database):
    _database_path, _engine = migration_database
    from backend.db.migrations import get_alembic_config

    script = ScriptDirectory.from_config(get_alembic_config())

    assert script.get_heads() == [HEAD_REVISION]
    chain = [revision.revision for revision in script.walk_revisions()]
    assert chain[::-1][:len(RELEASE_REVISIONS)] == [revision for _release, revision in RELEASE_REVISIONS]
    assert script.get_revision(VODLOFT_0_1_0_REVISION).down_revision is None


def test_fresh_database_matches_the_models(migration_database):
    _database_path, _engine = migration_database
    from backend.db.migrations import check_database, upgrade_database

    upgrade_database()

    check_database()


def test_demo_seed_runs_on_a_fresh_database(migration_database):
    _database_path, engine = migration_database
    from backend.db import seed_db
    from backend.db.migrations import upgrade_database

    upgrade_database()
    seed_db()
    seed_db()

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM collections")).scalar_one() == 3
        assert connection.execute(text("SELECT count(*) FROM media_items_episode")).scalar_one() == 57


def test_fresh_database_upgrades_to_the_head(migration_database):
    database_path, engine = migration_database
    from backend.db.background_migrations import get_background_migration_head_revision
    from backend.db.migrations import get_database_status, upgrade_database

    assert not database_path.exists()
    upgrade_database()

    current, head = get_database_status()
    assert current == (HEAD_REVISION,)
    assert head == HEAD_REVISION

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert "task_operations" in tables
    assert "movie_extra_sources" in tables
    assert "custom_index_states" in tables
    assert {"requested_generation", "completed_generation"} <= {
        column["name"] for column in inspector.get_columns("custom_index_states")
    }
    assert "media_download_attempts" not in tables
    assert "media_download_history" in tables
    assert "alembic_version" not in tables

    settings_columns = {
        column["name"] for column in inspector.get_columns("settings")
    }
    assert "background_migration_version" in settings_columns

    media_download_columns = {
        column["name"] for column in inspector.get_columns("media_downloads")
    }
    assert "first_successful_download_at" not in media_download_columns

    profile_columns = {
        column["name"] for column in inspector.get_columns("local_media_profiles")
    }
    assert "download_mode" in profile_columns
    profile_indexes = {index["name"] for index in inspector.get_indexes("local_media_profiles")}
    assert "uq_local_media_profiles_type_output_template_preferred_format" in profile_indexes
    assert "uq_local_media_profiles_type_template_format_mode" not in profile_indexes

    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT alembic_version_num FROM settings"
        )).scalar_one() == HEAD_REVISION
        assert connection.execute(text(
            "SELECT onboarding_completed FROM settings"
        )).scalar_one() == 0
        # A new database has nothing for the background migrations to repair.
        assert connection.execute(text(
            "SELECT background_migration_version FROM settings"
        )).scalar_one() == get_background_migration_head_revision()

        profiles = connection.execute(text(
            "SELECT type, slug, output_template, preferred_format "
            "FROM local_media_profiles ORDER BY slug"
        )).mappings().all()
        # The Collection profiles are only for a fresh start: onboarding adds them.
        assert [profile["slug"] for profile in profiles] == ["vodloft-movies", "vodloft-videos"]
        assert {profile["type"] for profile in profiles} == {"video"}
        assert connection.execute(text(
            "SELECT COUNT(*) FROM local_media_profiles_collection"
        )).scalar_one() == 0
        assert connection.execute(text(
            "SELECT COUNT(*) FROM local_media_profiles_video"
        )).scalar_one() == 2
        # A new VODLoft has no Sites until onboarding asks which ones the user uses. The movies profile starts
        # without any, and takes each Site with movies the user adds.
        assert connection.execute(text("SELECT COUNT(*) FROM sites")).scalar_one() == 0
        assert connection.execute(text(
            "SELECT site_keys, include_upcoming_sites FROM local_media_profiles WHERE slug = 'vodloft-movies'"
        )).one() == ('[]', 1)

    from backend.db.initial_seed import seed_initial_database

    seed_initial_database()
    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT COUNT(*) FROM local_media_profiles"
        )).scalar_one() == 2


def test_existing_database_upgrade_does_not_run_initial_seed(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import upgrade_database

    from backend.db.migrations import get_alembic_config

    command.upgrade(get_alembic_config(), VODLOFT_0_1_0_REVISION)
    with engine.begin() as connection:
        assert connection.execute(text(
            "SELECT COUNT(*) FROM local_media_profiles"
        )).scalar_one() == 0
        # It was in use: its onboarding is done.
        connection.execute(text("UPDATE settings SET onboarding_completed = 1"))

    upgrade_database()

    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT COUNT(*) FROM local_media_profiles"
        )).scalar_one() == 0
        # An existing database still runs its background migrations.
        assert connection.execute(text(
            "SELECT background_migration_version FROM settings"
        )).scalar_one() is None


def test_a_first_start_that_stopped_before_its_seed_is_seeded_on_the_next(migration_database):
    _database_path, engine = migration_database
    from backend.db import initial_seed
    from backend.db.migrations import upgrade_database

    def stopped():
        raise KeyboardInterrupt

    original = initial_seed.seed_initial_database
    initial_seed.seed_initial_database = stopped
    try:
        with pytest.raises(KeyboardInterrupt):
            upgrade_database()
    finally:
        initial_seed.seed_initial_database = original
    with engine.connect() as connection:
        assert connection.execute(text("SELECT initial_seed_done FROM settings")).scalar_one() == 0

    upgrade_database()

    with engine.connect() as connection:
        assert connection.execute(text("SELECT initial_seed_done FROM settings")).scalar_one() == 1
        assert connection.execute(text("SELECT COUNT(*) FROM local_media_profiles")).scalar_one() == 2
    # Seeded once: a later start leaves it as it is.
    upgrade_database()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM local_media_profiles")).scalar_one() == 2


def test_databases_in_use_count_as_seeded(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_1_0_0RC2_REVISION)
    with engine.begin() as connection:
        connection.execute(text("UPDATE settings SET background_migration_version = 'f6a1c3d8b427'"))
    command.upgrade(config, HEAD_REVISION)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT initial_seed_done FROM settings")).scalar_one() == 1


def test_schedules_no_longer_keep_a_time_zone_of_their_own(migration_database):
    _database_path, engine = migration_database
    import json

    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_1_0_0RC2_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO task_definitions (id, key, title, allowed_resource_types, default_max_retries) "
            "VALUES (1, 'file_watcher', 'File watcher', '[]', 0)"
        ))
        for schedule_id, args in ((1, {"hour": 3, "timezone": "Europe/Amsterdam"}), (2, {"minutes": 5})):
            connection.execute(text(
                "INSERT INTO task_schedules (id, definition_id, resource_type, resource_id, trigger, trigger_args, active) "
                "VALUES (:id, 1, 'collection', 1, 'cron', :args, 1)"
            ), {"id": schedule_id, "args": json.dumps(args)})
    command.upgrade(config, HEAD_REVISION)
    with engine.connect() as connection:
        stored = dict(connection.execute(text("SELECT id, trigger_args FROM task_schedules ORDER BY id")).all())
    assert {key: json.loads(value) for key, value in stored.items()} == {1: {"hour": 3}, 2: {"minutes": 5}}


def test_twitch_channel_collections_get_the_one_link_of_their_videos(migration_database):
    _database_path, engine = migration_database
    import json

    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_1_0_0RC3_REVISION)
    collections = (
        # (id, site_ref, link, feeds, feed seasons, move causes)
        (1, "spamfish", "https://www.twitch.tv/spamfish/videos?filter=all", ["videos?filter=all"],
         {"videos?filter=all": 7, "clips?filter=clips&range=all": None},
         [{"origin": "seasons", "setting": "feeds", "was": None, "now": ["videos?filter=all"]}]),
        (2, "MixedCase", "https://m.twitch.tv/MixedCase/videos?filter=all&sort=time", None, {}, []),
        (3, "spamfish-archives", "https://www.twitch.tv/spamfish/videos?filter=archives", None, {}, []),
        # The same channel, added twice through two of its links before VODLoft knew they were one.
        (4, "Taken", "https://www.twitch.tv/Taken/videos?filter=all", None, {}, []),
        (5, "taken", "https://www.twitch.tv/taken/videos", None, {}, []),
    )
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO sites (key, name, domains, position) VALUES ('twitch', 'Twitch', '[]', 1)"))
        for collection_id, ref, url, feeds, feed_seasons, causes in collections:
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key, episode_order, site_key, site_ref, feeds, feed_seasons, move_causes) VALUES "
                "(:id, :uuid, :slug, 'A', :url, 'free', 'series', 'date', 'Author', 'author', 'ytdlp', 'newest_first', 'twitch', :ref, "
                ":feeds, :feed_seasons, :causes)"
            ), {
                "id": collection_id, "uuid": f"uuid-{collection_id}", "slug": f"c-{collection_id}", "url": url, "ref": ref,
                "feeds": None if feeds is None else json.dumps(feeds), "feed_seasons": json.dumps(feed_seasons),
                "causes": json.dumps(causes),
            })
        connection.execute(text(
            "INSERT INTO collection_lists (id, collection_id, ref, source_key, url, title) VALUES "
            "(1, 3, 'spamfish', 'ytdlp', 'https://www.twitch.tv/SpamFish/videos?filter=all', 'Spamfish'), "
            "(2, 3, 'abc', 'ytdlp', 'https://www.twitch.tv/collections/abc', 'Best of')"
        ))

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        stored = {row.id: row for row in connection.execute(text(
            "SELECT id, site_ref, sharing_url, feeds, feed_seasons, move_causes FROM collections"
        ))}
        lists = dict(connection.execute(text("SELECT id, url FROM collection_lists")).all())
    assert stored[1].sharing_url == "https://www.twitch.tv/spamfish/videos"
    assert json.loads(stored[1].feeds) == ["videos"]
    assert json.loads(stored[1].feed_seasons) == {"videos": 7, "clips?filter=clips&range=all": None}
    assert json.loads(stored[1].move_causes)[0]["now"] == ["videos"]
    assert (stored[2].site_ref, stored[2].sharing_url) == ("mixedcase", "https://www.twitch.tv/mixedcase/videos")
    # Only some of the channel's videos are a page of their own.
    assert stored[3].sharing_url == "https://www.twitch.tv/spamfish/videos?filter=archives"
    assert (stored[4].site_ref, stored[4].sharing_url) == ("Taken", "https://www.twitch.tv/Taken/videos?filter=all")
    assert lists == {1: "https://www.twitch.tv/spamfish/videos", 2: "https://www.twitch.tv/collections/abc"}


def test_collections_migration_renames_shows_and_their_stored_values(migration_database):
    _database_path, engine = migration_database
    import json

    from backend.db.migrations import downgrade_database, get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_5_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO shows (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key) VALUES (1, 'uuid-1', 'a-show', 'A Show', 'https://example.test/a', "
            "'free', 'series', 'numbered', 'Author', 'author', 'ytdlp')"
        ))
        connection.execute(text(
            "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, type) VALUES "
            "(5, 'vodloft-shows-video', 'VODLoft Shows (Video)', "
            "'/downloads/{{ show }}/{{ meta_show_year }} {{ show_title | upper }} {{ showtime }}.ext', "
            "'format_1080p', 'show')"
        ))
        connection.execute(text("INSERT INTO local_media_profiles_show (id, show_scope) VALUES (5, 'podcast')"))
        connection.execute(text(
            "INSERT INTO metadata (parent_table, parent_id, key, value) VALUES ('shows', 1, 'custom.year', '2024')"
        ))
        connection.execute(text(
            "INSERT INTO task_definitions (id, key, title, allowed_resource_types, default_max_retries) "
            "VALUES (9, 'reconcile_show_assets', 'Reconcile', :allowed, 0)"
        ), {"allowed": json.dumps(["show", "download_profile"])})
        connection.execute(text(
            "INSERT INTO task_runs (id, definition_id, resource_type, resource_id, status, attempt_count, "
            "max_retries, meta) VALUES (1, 9, 'SHOW', 1, 'QUEUED', 0, 0, :meta)"
        ), {"meta": json.dumps({"show_id": 1, "no_show_today": True, "resource_type": "show"})})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        profile = connection.execute(text(
            "SELECT type, slug, name, output_template FROM local_media_profiles WHERE id = 5"
        )).mappings().one()
        assert dict(profile) == {
            "type": "collection",
            "slug": "vodloft-collections-video",
            "name": "VODLoft Collections (Video)",
            "output_template": (
                "/downloads/{{ collection }}/{{ meta_collection_year }} "
                "{{ collection_title | upper }} {{ showtime }}.ext"
            ),
        }
        assert connection.execute(text(
            "SELECT collection_scope FROM local_media_profiles_collection WHERE id = 5"
        )).scalar_one() == "podcast"
        assert connection.execute(text("SELECT title FROM collections")).scalar_one() == "A Show"
        assert connection.execute(text("SELECT parent_table FROM metadata")).scalar_one() == "collections"
        assert connection.execute(text(
            "SELECT key FROM task_definitions WHERE id = 9"
        )).scalar_one() == "reconcile_collection_assets"
        assert json.loads(connection.execute(text(
            "SELECT allowed_resource_types FROM task_definitions WHERE id = 9"
        )).scalar_one()) == ["collection", "download_profile"]
        run = connection.execute(text("SELECT resource_type, meta FROM task_runs")).one()
        assert run.resource_type == "COLLECTION"
        assert json.loads(run.meta) == {"collection_id": 1, "no_show_today": True, "resource_type": "collection"}

    downgrade_database(VODLOFT_0_5_0_REVISION)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT title FROM shows")).scalar_one() == "A Show"
        assert connection.execute(text(
            "SELECT output_template FROM local_media_profiles WHERE id = 5"
        )).scalar_one() == "/downloads/{{ show }}/{{ meta_show_year }} {{ show_title | upper }} {{ showtime }}.ext"
        assert connection.execute(text("SELECT resource_type FROM task_runs")).scalar_one() == "SHOW"


def test_download_profiles_without_episode_types_stop_downloading(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_6_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key) VALUES (1, 'uuid-1', 'a', 'A', 'https://example.test/a', "
            "'free', 'series', 'numbered', 'Author', 'author', 'ytdlp')"
        ))
        connection.execute(text(
            "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, type) VALUES "
            "(5, 'p', 'P', '/downloads/{{ collection }}/{{ episode_title }}.ext', 'format_1080p', 'collection')"
        ))
        for profile_id, types in ((1, "[]"), (2, '["ep"]')):
            connection.execute(text(
                "INSERT INTO download_profiles (id, collection_id, local_media_profile_id, enable_profile, ep_id_type_list, "
                "download_with_countdown, redownload_final, download_days_in_past, download_episode_count, "
                "delete_older_episodes, include_upcoming_seasons) "
                "VALUES (:id, 1, 5, 1, :types, 0, 0, 0, 0, 0, 1)"
            ), {"id": profile_id, "types": types})

    command.upgrade(config, VODLOFT_0_7_0_REVISION)

    with engine.connect() as connection:
        enabled = dict(connection.execute(text("SELECT id, enable_profile FROM download_profiles")).all())
    # An empty list used to download nothing; now it would mean every type.
    assert enabled == {1: 0, 2: 1}


def test_imported_seasons_get_their_slug_back_and_the_duplicate_is_merged(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_6_0_REVISION)
    with engine.begin() as connection:
        for collection_id in (1, 2, 3, 4):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key) VALUES (:id, :uuid, :slug, :slug, 'https://example.test/' || :slug, "
                "'free', 'series', 'seasonal', 'Author', 'author', 'dailywire')"
            ), {"id": collection_id, "uuid": f"uuid-{collection_id}", "slug": f"show-{collection_id}"})
        seasons = (
            # (id, collection, index, slug, imported)
            (1, 1, 1, "extras", True),
            (2, 2, 1, "extras-2", True),
            (3, 3, 1, "extras-3", True),
            (4, 3, 2, "show-3-season-1", True),
            (5, 3, 3, "extras", False),  # Added again by indexing.
            (6, 4, 1, "season-2", True),  # The Source's own slug: no season elsewhere is called "season".
        )
        for season_id, collection_id, index, slug, imported in seasons:
            connection.execute(text(
                "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
                "VALUES (:id, :collection, :index, :slug, :name, 'extra', 0)"
            ), {"id": season_id, "collection": collection_id, "index": index, "slug": slug,
                "name": "Extras" if slug.startswith("extras") else slug})
            if imported:
                connection.execute(text(
                    "INSERT INTO import_links (importer, kind, external_id, entity_id, written, unsupported) "
                    "VALUES ('wireloft', 'season', :id, :id, '{}', '[]')"
                ), {"id": season_id})
        connection.execute(text(
            "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, type) VALUES "
            "(5, 'p', 'P', '/downloads/{{ collection }}/{{ episode_title }}.ext', 'format_1080p', 'collection')"
        ))
        for profile_id in (1, 2):
            connection.execute(text(
                "INSERT INTO download_profiles (id, collection_id, local_media_profile_id, enable_profile, ep_id_type_list, "
                "download_with_countdown, redownload_final, download_days_in_past, download_episode_count, "
                "delete_older_episodes, include_upcoming_seasons) "
                "VALUES (:id, 3, 5, 1, '[]', 0, 0, 0, 0, 0, 1)"
            ), {"id": profile_id})
        # Profile 1 had the imported season and got the duplicate as an upcoming season; profile 2 only the duplicate.
        for profile_id, season_id in ((1, 3), (1, 5), (2, 5)):
            connection.execute(text(
                "INSERT INTO download_profile_seasons (download_profile_id, season_id) VALUES (:profile, :season)"
            ), {"profile": profile_id, "season": season_id})
        for episode_id, season_id in ((10, 3), (11, 5)):
            connection.execute(text(
                "INSERT INTO media_items (id, uuid, type, source_key) VALUES (:id, :uuid, 'episode', 'dailywire')"
            ), {"id": episode_id, "uuid": f"episode-{episode_id}"})
            connection.execute(text(
                "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, slug, "
                "publish_status, sharing_url, source_slug) VALUES (:id, 3, :season, :id, :identifier, :slug, "
                "'published_final', 'https://example.test', :slug)"
            ), {"id": episode_id, "season": season_id, "identifier": f"trailer.{episode_id}", "slug": f"e{episode_id}"})

    command.upgrade(config, VODLOFT_0_7_0_REVISION)

    with engine.connect() as connection:
        assert dict(connection.execute(text("SELECT id, slug FROM seasons")).all()) == {
            1: "extras", 2: "extras", 3: "extras", 4: "show-3-season-1", 6: "season-2",
        }
        assert dict(connection.execute(text("SELECT id, season_id FROM media_items_episode")).all()) == {10: 3, 11: 3}
        assert sorted(connection.execute(text(
            "SELECT download_profile_id, season_id FROM download_profile_seasons"
        )).all()) == [(1, 3), (2, 3)]


def test_0_7_0_migration_keeps_what_existing_profiles_and_episodes_did(migration_database):
    _database_path, engine = migration_database
    import json

    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_6_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key) VALUES (1, 'uuid-1', 'a', 'A', 'https://example.test/a', "
            "'free', 'series', 'numbered', 'The Host', 'host', 'dailywire')"
        ))
        connection.execute(text(
            "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
            "VALUES (1, 1, 1, 'season-1', 'Season 1', 'season', 1)"
        ))
        connection.execute(text(
            "INSERT INTO media_items (id, uuid, type, source_key) VALUES (10, 'episode-10', 'episode', 'dailywire')"
        ))
        connection.execute(text(
            "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, slug, "
            "publish_status, sharing_url, source_slug) VALUES (10, 1, 1, 1, 'ep.1', 'e10', "
            "'published_final', 'https://example.test', 'e10')"
        ))
        for profile_id, preferred_format in ((5, "format_1080p"), (6, "format_4k")):
            connection.execute(text(
                "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, type) VALUES "
                "(:id, :slug, :slug, '/downloads/{{ collection }}/' || :slug || '/{{ episode_title }}.ext', "
                ":format, 'collection')"
            ), {"id": profile_id, "slug": f"p{profile_id}", "format": preferred_format})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT author_name FROM media_items_episode")).scalar_one() == "The Host"
        profiles = {
            row.id: row for row in connection.execute(text(
                "SELECT id, subtitle_language_mode, quality_goal, video_codecs FROM local_media_profiles"
            ))
        }
        assert {row.subtitle_language_mode for row in profiles.values()} == {"site"}
        assert profiles[5].quality_goal == "compatibility"
        assert profiles[6].quality_goal == "custom"
        assert all(codec["allowed"] for codec in json.loads(profiles[6].video_codecs))
        assert [key for (key,) in connection.execute(text(
            "SELECT default_key FROM notification_rules ORDER BY position"
        ))] == [
            # The problems each had a default rule, until one rule heard about every problem.
            "problems", "update_available", "daily_summary",
            # The new playlist question of 0.10.0, now every choice VODLoft waits for.
            "choices",
        ]


def test_canceled_history_actions_are_spelled_like_the_rest_of_vodloft(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        for history_id, action in ((1, "cancelled"), (2, "completed"), (3, "cancel_requested")):
            connection.execute(text(
                "INSERT INTO media_download_history (id, media_download_id, action, metadata, occurred_at) "
                "VALUES (:id, 1, :action, '{}', '2026-11-04 10:00:00')"
            ), {"id": history_id, "action": action})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        actions = dict(connection.execute(text("SELECT id, action FROM media_download_history")).all())
    assert actions == {1: "canceled", 2: "completed", 3: "cancel_requested"}


def test_which_episodes_becomes_one_ordered_list_of_filters(migration_database):
    _database_path, engine = migration_database
    import json

    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_6_0_REVISION)
    with engine.begin() as connection:
        for collection_id, identifier in ((1, "seasonal"), (2, "numbered")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key) VALUES (:id, :uuid, :slug, :slug, 'https://example.test/' || :slug, "
                "'free', 'series', :identifier, 'Author', 'author', 'dailywire')"
            ), {"id": collection_id, "uuid": f"uuid-{collection_id}", "slug": f"show-{collection_id}", "identifier": identifier})
        for season_id, index in ((1, 1), (2, 2)):
            connection.execute(text(
                "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
                "VALUES (:id, 1, :index, :slug, :slug, 'normal', :index)"
            ), {"id": season_id, "index": index, "slug": f"season-{index}"})
        for profile_id in (5, 6):
            connection.execute(text(
                "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, type) VALUES "
                "(:id, :slug, :slug, '/downloads/' || :slug || '/{{ collection }}/{{ episode_title }}.ext', 'format_1080p', "
                "'collection')"
            ), {"id": profile_id, "slug": f"p{profile_id}"})
        profiles = (
            # (id, collection, local media profile, types, days, count, retention)
            (1, 1, 5, '["ep"]', 0, 25, "published"),
            (2, 2, 5, '["ep"]', 30, 0, "downloaded"),
            (3, 2, 5, '["trailer"]', 30, 0, "downloaded"),
            (4, 2, 6, '["ep"]', 0, 10, "published"),
            (5, 2, 6, '["aux"]', 0, 0, "published"),
        )
        for profile_id, collection_id, local_id, types, days, count, _retention in profiles:
            connection.execute(text(
                "INSERT INTO download_profiles (id, collection_id, local_media_profile_id, enable_profile, ep_id_type_list, "
                "download_with_countdown, redownload_final, download_days_in_past, download_episode_count, "
                "delete_older_episodes, include_upcoming_seasons) "
                "VALUES (:id, :collection, :local, :enabled, :types, 0, 0, :days, :count, 1, 1)"
            ), {"id": profile_id, "collection": collection_id, "local": local_id, "types": types, "days": days,
                "count": count, "enabled": int(profile_id != 3)})
        connection.execute(text(
            "INSERT INTO download_profile_seasons (download_profile_id, season_id) VALUES (1, 2)"
        ))
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        for profile_id, _collection, _local, _types, _days, _count, retention in profiles:
            connection.execute(text(
                "UPDATE download_profiles SET retention_from = :retention WHERE id = :id"
            ), {"id": profile_id, "retention": retention})
        connection.execute(text(
            "INSERT INTO download_profile_rules (download_profile_id, position, action, field, pattern, ignore_case) "
            "VALUES (1, 0, 'skip', 'title', 'trailer', 1)"
        ))
        connection.execute(text(
            "INSERT INTO media_items (id, uuid, type, source_key) VALUES (10, 'episode-10', 'episode', 'dailywire')"
        ))
        connection.execute(text(
            "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
            "VALUES (3, 2, 1, 'season-1', 'Season 1', 'normal', 1)"
        ))
        connection.execute(text(
            "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, slug, "
            "publish_status, sharing_url, source_slug) VALUES (10, 2, 3, 1, 'trailer.1', 'e10', "
            "'published_final', 'https://example.test', 'e10')"
        ))
        connection.execute(text(
            "INSERT INTO media_downloads (id, type, media_item_id, local_media_profile_id, artifact_status, file_path) "
            "VALUES (20, 'episode', 10, 5, 'absent', '')"
        ))
        connection.execute(text(
            "INSERT INTO media_downloads_episode (id, download_profile_id) VALUES (20, 3)"
        ))

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT download_profile_id, position, action, field, pattern, episode_types, season_slugs, include_upcoming, "
            "days, count FROM download_profile_filters ORDER BY download_profile_id, position"
        )).all()
        enabled = dict(connection.execute(text("SELECT id, enable_profile FROM download_profiles")).all())
        download_profile = connection.execute(text(
            "SELECT download_profile_id FROM media_downloads_episode WHERE id = 20"
        )).scalar_one()
    by_profile: dict[int, list] = {}
    for row in rows:
        by_profile.setdefault(row.download_profile_id, []).append(
            (row.action, row.field, row.pattern, row.episode_types and json.loads(row.episode_types),
             row.season_slugs and json.loads(row.season_slugs), bool(row.include_upcoming), row.days, row.count)
        )
    # Seasons first, then episode types, then the rules, then the date line; ignore case is in the pattern.
    assert by_profile[1] == [
        ("only", "seasons", None, None, ["season-2"], True, None, None),
        ("only", "types", None, ["ep"], None, False, None, None),
        ("skip", "title", "(?i)trailer", None, None, False, None, None),
        ("only", "published", None, None, None, False, None, 25),
    ]
    # Profiles 2 and 3 differed only in their episode types: one profile downloads both, with profile 3's downloads.
    assert by_profile[2] == [
        ("only", "types", None, ["ep", "trailer"], None, False, None, None),
        ("only", "downloaded", None, None, None, False, 30, None),
    ]
    assert download_profile == 2
    # Profiles 4 and 5 differ in their date line too: the oldest stays.
    assert by_profile[4] == [
        ("only", "types", None, ["ep"], None, False, None, None),
        ("only", "published", None, None, None, False, None, 10),
    ]
    assert enabled == {1: 1, 2: 1, 4: 1}


def test_a_start_date_becomes_a_published_filter_after_an_attempt_that_stopped(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_6_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key) VALUES (1, 'uuid-1', 'show', 'show', 'https://example.test/show', "
            "'free', 'podcast', 'date_based', 'Author', 'author', 'dailywire')"
        ))
        connection.execute(text(
            "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, type) VALUES "
            "(5, 'audio', 'audio', '/downloads/audio/{{ collection }}/{{ episode_title }}.ext', 'format_audio_only', "
            "'collection')"
        ))
        connection.execute(text(
            "INSERT INTO download_profiles (id, collection_id, local_media_profile_id, enable_profile, ep_id_type_list, "
            "download_with_countdown, redownload_final, download_days_in_past, download_episode_count, "
            "download_starting_from, delete_older_episodes, include_upcoming_seasons) "
            "VALUES (1, 1, 5, 1, '[\"ep\"]', 0, 0, 0, 0, '2026-01-10', 1, 1)"
        ))
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    # An earlier attempt created the filters table, then stopped before converting anything.
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE download_profile_filters (id INTEGER PRIMARY KEY)"))

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT action, field, starting_from FROM download_profile_filters ORDER BY position"
        )).all()
    assert [tuple(row) for row in rows] == [("only", "types", None), ("only", "published", "2026-01-10")]


def test_sites_migration_places_named_sources_and_moves_the_domain_preference(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        for collection_id, slug, source_key in ((1, "a-show", "dailywire"), (2, "UC123", "ytdlp")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key) VALUES (:id, :uuid, :slug, :slug, 'https://example.test/' || :slug, "
                "'free', 'series', 'numbered', 'Author', 'author', :source_key)"
            ), {"id": collection_id, "uuid": f"uuid-{collection_id}", "slug": slug, "source_key": source_key})
        connection.execute(text(
            "INSERT INTO source_domain_preferences (domain, source_key) VALUES ('npo.nl', 'ytdlp')"
        ))

    # Up to 0.9.1, before 0.10.0 adds the Sites VODLoft used to always list.
    command.upgrade(config, VODLOFT_0_9_1_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT slug, site_key, site_ref FROM collections ORDER BY id"
        )).all() == [("a-show", "dailywire", "a-show"), ("UC123", None, None)]
        assert connection.execute(text(
            "SELECT key, name, domains, preferred_source_key FROM sites ORDER BY key"
        )).all() == [("dailywire", "The Daily Wire", '["dailywire.com"]', None), ("npo", "NPO Start", '["npo.nl"]', "ytdlp")]


def test_existing_videos_keep_their_metadata_final(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        connection.execute(text("INSERT INTO media_items (id, uuid, type, source_key) VALUES (1, 'v1', 'video', 'ytdlp')"))
        connection.execute(text(
            "INSERT INTO media_items_video (id, slug, sharing_url) VALUES (1, 'v1', 'https://www.youtube.com/watch?v=1')"
        ))

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT metadata_is_final FROM media_items_video")).scalar_one() == 1
        columns = {row.name: row for row in connection.execute(text("PRAGMA table_info(media_items_video)"))}
        assert columns["metadata_is_final"].dflt_value == "'1'"


def test_publish_statuses_get_names_every_source_shares(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        for episode_id, status in ((10, "dw_processing"), (11, "published_with_countdown"), (12, "published_final")):
            connection.execute(text(
                "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, slug, "
                "publish_status, sharing_url, source_slug) VALUES (:id, 1, 1, :id, 'ep.' || :id, 'e' || :id, "
                ":status, 'https://example.test', 'e' || :id)"
            ), {"id": episode_id, "status": status})
        connection.execute(text(
            "INSERT INTO media_downloads_episode (id, downloaded_publish_status) VALUES (1, 'published_with_countdown')"
        ))
        connection.execute(text(
            "INSERT INTO media_download_history (id, media_download_id, action, metadata, occurred_at) VALUES "
            "(1, 1, 'started', '{\"started_publish_status\": \"published_with_countdown\", \"is_redownload\": true}', "
            "'2026-11-04 10:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO task_operations (id, kind, source, resource_type, title, status, context, result) VALUES "
            "('op-1', 'episode.early_delete', 'user', 'episode', 'Early delete', 'succeeded', "
            "'{\"episode_publish_status\": \"dw_processing\"}', '{\"publish_status\": \"published_with_countdown\"}')"
        ))
        connection.execute(text(
            "INSERT INTO metadata (parent_table, parent_id, key, value) VALUES "
            "('media_items_episode', 10, 'ep_status.dw_processing.slug', 'e10')"
        ))

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert dict(connection.execute(text("SELECT id, publish_status FROM media_items_episode")).all()) == {
            10: "source_processing", 11: "published_preliminary", 12: "published_final",
        }
        assert connection.execute(text(
            "SELECT downloaded_publish_status FROM media_downloads_episode"
        )).scalar_one() == "published_preliminary"
        assert json.loads(connection.execute(text("SELECT metadata FROM media_download_history")).scalar_one()) == {
            "started_publish_status": "published_preliminary", "is_redownload": True,
        }
        context, result = connection.execute(text("SELECT context, result FROM task_operations")).one()
        assert json.loads(context) == {"episode_publish_status": "source_processing"}
        assert json.loads(result) == {"publish_status": "published_preliminary"}
        assert connection.execute(text("SELECT key FROM metadata")).scalar_one() == "ep_status.source_processing.slug"


def test_the_daily_wire_profiles_move_to_its_own_resolutions_and_duplicates_merge(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    template = "/downloads/{{ collection }}/{{ episode_title }}.ext"
    with engine.begin() as connection:
        for collection_id, source_key in ((1, "dailywire"), (2, "ytdlp")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key) VALUES (:id, :uuid, :uuid, 'C', 'https://example.test/' || :uuid, "
                "'free', 'series', 'numbered', 'Host', 'host', :source)"
            ), {"id": collection_id, "uuid": f"c{collection_id}", "source": source_key})
        profiles = (
            # id, type, template, format, source_keys
            (1, "movie", "/movies/{{ title }}.ext", "format_4k", None),
            (2, "collection", template, "format_4k", '["dailywire"]'),
            (3, "collection", template, "format_1080p", None),
            (4, "collection", "/all/{{ title }}.ext", "format_4k", None),
            (5, "collection", "/dw/{{ title }}.ext", "format_360p", '["dailywire"]'),
        )
        for profile_id, profile_type, path, preferred, source_keys in profiles:
            connection.execute(text(
                "INSERT INTO local_media_profiles (id, slug, name, type, output_template, preferred_format, video_codecs, source_keys) "
                "VALUES (:id, :slug, :slug, :type, :path, :format, '[]', :keys)"
            ), {"id": profile_id, "slug": f"p{profile_id}", "type": profile_type, "path": path, "format": preferred, "keys": source_keys})
            connection.execute(text(f"INSERT INTO local_media_profiles_{profile_type} (id) VALUES (:id)"), {"id": profile_id})
        for media_id in (10, 11):
            connection.execute(text(
                "INSERT INTO media_items (id, uuid, type, source_key) VALUES (:id, :uuid, 'episode', 'dailywire')"
            ), {"id": media_id, "uuid": f"m{media_id}"})
        # Both profiles hold episode 10; only the merged one holds episode 11.
        for download_id, media_id, profile_id in ((100, 10, 2), (101, 10, 3), (102, 11, 2)):
            connection.execute(text(
                "INSERT INTO media_downloads (id, type, media_item_id, local_media_profile_id, file_path) "
                "VALUES (:id, 'episode', :media, :profile, '/x')"
            ), {"id": download_id, "media": media_id, "profile": profile_id})
            connection.execute(text("INSERT INTO media_downloads_episode (id) VALUES (:id)"), {"id": download_id})
        connection.execute(text(
            "INSERT INTO download_profiles (id, collection_id, local_media_profile_id, enable_profile, ep_id_type_list, "
            "sponsorblock_segments) VALUES (7, 1, 2, 1, '[]', '{}')"
        ))
        for stream_id, collection_id in ((20, 1), (21, 2)):
            connection.execute(text(
                "INSERT INTO stream_profiles (id, type, collection_id, enable_profile, token, use_downloads, use_dw_stream, "
                "preferred_format, prefer_exact_match) VALUES (:id, 'rss', :collection, 1, :token, 1, 0, 'format_4k', 0)"
            ), {"id": stream_id, "collection": collection_id, "token": f"t{stream_id}"})

    command.upgrade(config, VODLOFT_1_0_0RC2_REVISION)

    with engine.connect() as connection:
        formats = dict(connection.execute(text("SELECT id, preferred_format FROM local_media_profiles")).all())
        # Profile 2 merged into 3, which uses its template at 1080p; profiles also for other Sources keep theirs.
        assert formats == {1: "format_1080p", 3: "format_1080p", 4: "format_4k", 5: "format_480p"}
        assert connection.execute(text("SELECT id FROM local_media_profiles_collection ORDER BY id")).scalars().all() == [3, 4, 5]
        assert dict(connection.execute(text("SELECT id, local_media_profile_id FROM media_downloads")).all()) == {101: 3, 102: 3}
        assert connection.execute(text("SELECT id FROM media_downloads_episode ORDER BY id")).scalars().all() == [101, 102]
        assert connection.execute(text("SELECT local_media_profile_id FROM download_profiles")).scalar_one() == 3
        assert dict(connection.execute(text("SELECT id, preferred_format FROM stream_profiles")).all()) == {
            20: "format_1080p", 21: "format_4k",
        }


def test_youtube_feeds_stream_at_its_own_resolutions_through_vodloft(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        for collection_id, url in ((1, "https://www.youtube.com/@host"), (2, "https://vimeo.com/host")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key) VALUES (:id, :uuid, :uuid, 'C', :url, "
                "'free', 'series', 'numbered', 'Host', 'host', 'ytdlp')"
            ), {"id": collection_id, "uuid": f"c{collection_id}", "url": url})
        for stream_id, collection_id, streams, preferred in (
                (20, 1, 1, "format_480p"), (21, 1, 1, "format_4k"), (22, 1, 0, "format_4k"), (23, 2, 1, "format_4k")):
            connection.execute(text(
                "INSERT INTO stream_profiles (id, type, collection_id, enable_profile, token, use_downloads, use_dw_stream, "
                "preferred_format, prefer_exact_match) VALUES (:id, 'rss', :collection, 1, :token, 1, :streams, :format, 0)"
            ), {"id": stream_id, "collection": collection_id, "token": f"t{stream_id}", "streams": streams, "format": preferred})
            connection.execute(text(
                "INSERT INTO stream_profiles_rss (id, feed_url, max_items) VALUES (:id, :url, 0)"
            ), {"id": stream_id, "url": f"https://example.test/{stream_id}"})

    command.upgrade(config, VODLOFT_0_8_0_REVISION)

    with engine.connect() as connection:
        # Only feeds that stream from YouTube move; feeds of downloads keep any resolution.
        assert dict(connection.execute(text("SELECT id, preferred_format FROM stream_profiles")).all()) == {
            20: "format_720p", 21: "format_1080p", 22: "format_4k", 23: "format_4k",
        }
        assert connection.execute(text("SELECT DISTINCT proxy_source_stream FROM stream_profiles_rss")).scalars().all() == [1]


def test_feeds_of_sites_without_hls_video_move_to_mp4(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        for collection_id, source, url in (
                (1, "ytdlp", "https://www.youtube.com/@host"), (2, "ytdlp", "https://vimeo.com/host"),
                (3, "dailywire", "https://www.dailywire.com/show/host"), (4, "npo", "https://npo.nl/start/serie/host")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key) VALUES (:id, :uuid, :uuid, 'C', :url, "
                "'free', 'series', 'numbered', 'Host', 'host', :source)"
            ), {"id": collection_id, "uuid": f"c{collection_id}", "url": url, "source": source})
        for stream_id, collection_id, mode in (
                (20, 1, "audio_hls"), (21, 2, "audio_hls"), (22, 2, "mp4_hls"), (23, 3, "mp4_hls"), (24, 4, "audio_hls"),
                (25, 4, "mp4")):
            connection.execute(text(
                "INSERT INTO stream_profiles (id, type, collection_id, enable_profile, token, use_downloads, use_dw_stream, "
                "preferred_format, prefer_exact_match) VALUES (:id, 'rss', :collection, 1, :token, 1, 0, 'format_1080p', 0)"
            ), {"id": stream_id, "collection": collection_id, "token": f"t{stream_id}"})
            connection.execute(text(
                "INSERT INTO stream_profiles_rss (id, feed_url, max_items, video_output_mode) VALUES (:id, :url, 0, :mode)"
            ), {"id": stream_id, "url": f"https://example.test/{stream_id}", "mode": mode})

    command.upgrade(config, VODLOFT_1_0_0RC2_REVISION)

    with engine.connect() as connection:
        # YouTube and The Daily Wire have HLS video; Vimeo and NPO Start do not.
        assert dict(connection.execute(text("SELECT id, video_output_mode FROM stream_profiles_rss")).all()) == {
            20: "audio_hls", 21: "audio_mp4", 22: "mp4", 23: "mp4_hls", 24: "audio_mp4", 25: "mp4",
        }


def test_daily_wire_profiles_get_the_upgrade_check_for_a_different_length(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        for collection_id, source_key in ((1, "dailywire"), (2, "ytdlp")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key) VALUES (:id, :uuid, :uuid, 'C', 'https://example.test/' || :uuid, "
                "'free', 'series', 'numbered', 'Host', 'host', :source)"
            ), {"id": collection_id, "uuid": f"c{collection_id}", "source": source_key})
        connection.execute(text(
            "INSERT INTO local_media_profiles (id, slug, name, type, output_template, preferred_format, video_codecs) "
            "VALUES (1, 'p1', 'p1', 'collection', '/x/{{ title }}.ext', 'format_1080p', '[]')"
        ))
        connection.execute(text("INSERT INTO local_media_profiles_collection (id) VALUES (1)"))
        for profile_id, collection_id in ((7, 1), (8, 2)):
            connection.execute(text(
                "INSERT INTO download_profiles (id, collection_id, local_media_profile_id, enable_profile, ep_id_type_list, "
                "sponsorblock_segments, upgrade_check, upgrade_improvements) "
                "VALUES (:id, :collection, 1, 1, '[]', '{}', 0, '[\"resolution\"]')"
            ), {"id": profile_id, "collection": collection_id})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT id, upgrade_check, upgrade_improvements, upgrade_length_minutes FROM download_profiles ORDER BY id"
        )).all()
        assert [(row[0], row[1], json.loads(row[2]), row[3]) for row in rows] == [
            (7, 1, ["length"], 5),
            (8, 0, ["resolution"], 5),
        ]
        assert connection.execute(text("SELECT duration FROM media_downloads")).all() == []


def test_feeds_proxy_their_sites_video_by_default(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key) VALUES (1, 'c1', 'c1', 'C', 'https://www.youtube.com/@host', "
            "'free', 'series', 'numbered', 'Host', 'host', 'ytdlp')"
        ))
        connection.execute(text(
            "INSERT INTO stream_profiles (id, type, collection_id, enable_profile, token, use_downloads, use_dw_stream, "
            "preferred_format, prefer_exact_match) VALUES (20, 'rss', 1, 1, 't20', 1, 1, 'format_720p', 0)"
        ))
        connection.execute(text("INSERT INTO stream_profiles_rss (id, feed_url, max_items) VALUES (20, 'https://example.test/20', 0)"))

    command.upgrade(config, VODLOFT_0_8_0_REVISION)

    with engine.begin() as connection:
        assert connection.execute(text("SELECT proxy_source_stream FROM stream_profiles_rss")).scalar_one() == 1
        connection.execute(text(
            "INSERT INTO stream_profiles (id, type, collection_id, enable_profile, token, use_downloads, use_source_stream, "
            "preferred_format, prefer_exact_match) VALUES (21, 'rss', 1, 1, 't21', 1, 1, 'format_720p', 0)"
        ))
        connection.execute(text("INSERT INTO stream_profiles_rss (id, feed_url, max_items) VALUES (21, 'https://example.test/21', 0)"))
        assert connection.execute(text("SELECT proxy_source_stream FROM stream_profiles_rss WHERE id = 21")).scalar_one() == 1


def test_collections_keep_the_episode_order_their_identification_gave_them(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        for collection_id, identifier in ((1, "date_based"), (2, "numbered"), (3, "seasonal")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key) VALUES (:id, :uuid, :uuid, 'C', 'https://example.test/' || :uuid, "
                "'free', 'series', :identifier, 'Host', 'host', 'dailywire')"
            ), {"id": collection_id, "uuid": f"c{collection_id}", "identifier": identifier})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT id, episode_order FROM collections ORDER BY id")).all() == [
            (1, "newest_first"), (2, "newest_first"), (3, "oldest_first"),
        ]


def test_imported_downloads_join_the_download_profile_of_their_collection(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key) VALUES (1, 'c1', 'c1', 'C', "
            "'https://example.test/c1', 'free', 'series', 'date_based', 'Host', 'host', 'youtube')"
        ))
        connection.execute(text(
            "INSERT INTO download_profiles (id, collection_id, local_media_profile_id, enable_profile, ep_id_type_list, "
            "sponsorblock_segments) VALUES (7, 1, 5, 1, '[]', '{}')"
        ))
        # 1 imported, 2 imported for a Local Media Profile without a Download Profile,
        # 3 downloaded by hand, 4 imported and already managed by another profile.
        for download_id, profile_id, action, managed in (
            (1, 5, "imported", None), (2, 6, "imported", None), (3, 5, "created", None), (4, 5, "imported", 8),
        ):
            connection.execute(text(
                "INSERT INTO media_items (id, uuid, type, source_key) VALUES (:id, :uuid, 'episode', 'youtube')"
            ), {"id": 10 + download_id, "uuid": f"e{download_id}"})
            connection.execute(text(
                "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, "
                "slug, publish_status, sharing_url, source_slug) VALUES (:id, 1, 1, :id, :identifier, :slug, "
                "'published_final', 'https://example.test', :slug)"
            ), {"id": 10 + download_id, "identifier": f"video.{download_id}", "slug": f"e{download_id}"})
            connection.execute(text(
                "INSERT INTO media_downloads (id, type, media_item_id, local_media_profile_id, file_path, artifact_status) "
                "VALUES (:id, 'episode', :media, :profile, '/downloads/' || :id, 'missing')"
            ), {"id": download_id, "media": 10 + download_id, "profile": profile_id})
            connection.execute(text(
                "INSERT INTO media_downloads_episode (id, download_profile_id) VALUES (:id, :managed)"
            ), {"id": download_id, "managed": managed})
            connection.execute(text(
                "INSERT INTO media_download_history (media_download_id, action, metadata, occurred_at) "
                "VALUES (:id, :action, '{}', '2026-11-04 10:00:00')"
            ), {"id": download_id, "action": action})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        managed = dict(connection.execute(text("SELECT id, download_profile_id FROM media_downloads_episode")).all())
    assert managed == {1: 7, 2: None, 3: None, 4: 8}


def test_media_that_needed_a_subscription_says_which_access_it_needs(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        for media_id, source_key, needs in ((1, "npo", 1), (2, "ytdlp", 1), (3, "dailywire", 1), (4, "ytdlp", 0)):
            connection.execute(text(
                "INSERT INTO media_items (id, uuid, type, source_key, needs_subscription) "
                "VALUES (:id, :uuid, 'video', :source, :needs)"
            ), {"id": media_id, "uuid": f"m{media_id}", "source": source_key, "needs": needs})
            connection.execute(text(
                "INSERT INTO media_downloads (id, type, media_item_id, local_media_profile_id, file_path, "
                "artifact_status, automatic_retry_suppressed) VALUES (:id, 'video', :id, 1, '/d', 'absent', 1)"
            ), {"id": media_id})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        media = {row.id: row for row in connection.execute(text(
            "SELECT id, access, access_refused_at, access_check_at, access_checks FROM media_items"
        ))}
        suppressed = dict(connection.execute(text("SELECT id, automatic_retry_suppressed FROM media_downloads")).all())
    assert {media_id: row.access for media_id, row in media.items()} == {
        1: "npo_plus", 2: "members", 3: "INSIDER", 4: None,
    }
    # NPO knows from the account whether VODLoft may have it; elsewhere a download was refused.
    assert [media_id for media_id, row in media.items() if row.access_refused_at is not None] == [2, 3]
    assert [media_id for media_id, row in media.items() if row.access_check_at is not None] == [2, 3]
    assert suppressed == {1: 0, 2: 0, 3: 0, 4: 1}


def test_every_download_profile_chooses_the_new_sponsorblock_types(migration_database):
    """The new SponsorBlock types reach the Local Media Profile of a YouTube collection that has no Site yet."""
    _database_path, engine = migration_database
    import json

    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key) VALUES (1, 'c1', 'c1', 'C', 'https://www.youtube.com/@host', "
            "'free', 'series', 'date_based', 'Host', 'host', 'ytdlp')"
        ))
        for profile_id, segments in ((5, None), (6, {"sponsor": "cut", "poi_highlight": "keep"})):
            connection.execute(text(
                "INSERT INTO local_media_profiles (id, slug, name, type, output_template, preferred_format, video_codecs) "
                "VALUES (:id, :slug, :slug, 'collection', '/x/' || :slug || '/{{ title }}.ext', 'format_1080p', '[]')"
            ), {"id": profile_id, "slug": f"p{profile_id}"})
            connection.execute(text(
                "INSERT INTO download_profiles (id, collection_id, local_media_profile_id, enable_profile, ep_id_type_list, "
                "sponsorblock_enabled, sponsorblock_segments) VALUES (:id, 1, :local, 1, '[]', 1, :segments)"
            ), {"id": profile_id - 4, "local": profile_id, "segments": json.dumps(segments or {})})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text("SELECT id, sponsorblock_enabled, sponsorblock_segments FROM local_media_profiles"))
        profiles = {profile_id: (bool(enabled), json.loads(value)) for profile_id, enabled, value in rows}
    assert profiles[5][0] and profiles[6][0]
    assert (profiles[5][1]["poi_highlight"], profiles[5][1]["hook"], profiles[5][1]["chapter"]) == ("chapter", "keep", "keep")
    assert (profiles[6][1]["sponsor"], profiles[6][1]["poi_highlight"], profiles[6][1]["hook"]) == ("cut", "keep", "keep")


def test_local_media_profiles_move_from_sources_to_sites(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    with engine.begin() as connection:
        profiles = (
            # id, type, source_keys
            (1, "collection", None),
            (2, "collection", '["dailywire"]'),
            (3, "video", '["ytdlp"]'),
            (4, "collection", '["npo", "ytdlp"]'),
            (5, "movie", None),
        )
        for profile_id, profile_type, source_keys in profiles:
            connection.execute(text(
                "INSERT INTO local_media_profiles (id, slug, name, type, output_template, preferred_format, video_codecs, source_keys) "
                "VALUES (:id, :slug, :slug, :type, '/x/' || :slug || '/{{ title }}.ext', 'format_1080p', '[]', :keys)"
            ), {"id": profile_id, "slug": f"p{profile_id}", "type": profile_type, "keys": source_keys})

    command.upgrade(config, VODLOFT_0_9_0_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text("SELECT id, site_keys, include_upcoming_sites FROM local_media_profiles ORDER BY id")).all()
        sites = {profile_id: (json.loads(keys), bool(upcoming)) for profile_id, keys, upcoming in rows}
        assert sites == {
            1: (["dailywire", "npo", "youtube"], True),
            2: (["dailywire"], False),
            # yt-dlp stands for every Site that is not The Daily Wire or NPO Start, and for Sites to come.
            3: (["youtube"], True),
            4: (["npo", "youtube"], True),
            5: (["dailywire"], True),
        }
        columns = {column["name"] for column in inspect(connection).get_columns("local_media_profiles")}
        assert "source_keys" not in columns


def test_auto_subtitles_and_sponsorblock_move_to_the_local_media_profile(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)
    cut = {"sponsor": "cut"}
    with engine.begin() as connection:
        collections = (
            (1, "ytdlp", "https://www.youtube.com/@one"), (2, "ytdlp", "https://youtu.be/two"),
            (3, "ytdlp", "https://www.youtube.com/@three"), (4, "ytdlp", "https://vimeo.com/four"),
            (5, "dailywire", "https://www.dailywire.com/show/five"),
        )
        for collection_id, source_key, url in collections:
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key) VALUES (:id, :uuid, :uuid, 'C', :url, 'free', 'series', "
                "'numbered', 'Host', 'host', :source)"
            ), {"id": collection_id, "uuid": f"c{collection_id}", "url": url, "source": source_key})
        for profile_id in (1, 2):
            connection.execute(text(
                "INSERT INTO local_media_profiles (id, slug, name, type, output_template, preferred_format, video_codecs) "
                "VALUES (:id, :slug, :slug, 'collection', '/x/' || :slug || '/{{ title }}.ext', 'format_1080p', '[]')"
            ), {"id": profile_id, "slug": f"p{profile_id}"})
        # Two of the three YouTube Download Profiles of profile 1 use auto-generated subtitles always and cut sponsors.
        rows = (
            (1, 1, 1, "always", 1, cut), (2, 2, 1, "always", 1, cut), (3, 3, 1, "never", 0, {}),
            (4, 4, 1, "fallback", 0, {}), (5, 5, 1, "never", 0, {}),
        )
        for download_profile_id, collection_id, profile_id, auto, sponsorblock, segments in rows:
            connection.execute(text(
                "INSERT INTO download_profiles (id, collection_id, local_media_profile_id, enable_profile, ep_id_type_list, "
                "auto_subtitles, sponsorblock_enabled, sponsorblock_segments) "
                "VALUES (:id, :collection, :profile, 1, '[]', :auto, :sb, :segments)"
            ), {"id": download_profile_id, "collection": collection_id, "profile": profile_id, "auto": auto,
                "sb": sponsorblock, "segments": json.dumps(segments)})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        profiles = {
            row.id: (row.auto_subtitles, bool(row.sponsorblock_enabled), json.loads(row.sponsorblock_segments))
            for row in connection.execute(text(
                "SELECT id, auto_subtitles, sponsorblock_enabled, sponsorblock_segments FROM local_media_profiles"
            ))
        }
        columns = {column["name"] for column in inspect(connection).get_columns("download_profiles")}
    default_segments = {
        "sponsor": "chapter", "selfpromo": "keep", "interaction": "keep", "intro": "chapter", "outro": "chapter",
        "preview": "keep", "filler": "keep", "hook": "keep", "music_offtopic": "keep", "poi_highlight": "chapter",
        "chapter": "keep",
    }
    assert profiles == {
        # What most of its Download Profiles on Sites with the setting had: The Daily Wire has neither.
        1: ("always", True, {**default_segments, **cut}),
        # Without Download Profiles: auto-generated subtitles when there are no real ones, and SponsorBlock off.
        2: ("fallback", False, default_segments),
    }
    assert not {"auto_subtitles", "sponsorblock_enabled", "sponsorblock_segments"} & columns


def test_the_database_unlinks_downloads_from_a_deleted_download_profile(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_7_0_REVISION)

    def ondelete() -> str | None:
        with engine.connect() as connection:
            [foreign_key] = [
                key for key in inspect(connection).get_foreign_keys("media_downloads_episode")
                if key["constrained_columns"] == ["download_profile_id"]
            ]
        assert foreign_key["name"] == "fk_media_downloads_episode_download_profile_id_download_profiles"
        return foreign_key["options"].get("ondelete")

    assert ondelete() is None
    command.upgrade(config, HEAD_REVISION)
    assert ondelete() == "SET NULL"


def test_stream_profiles_keep_their_feed_settings_when_every_type_shares_them(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_8_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key, episode_order) VALUES (1, 'c1', 'c1', 'C', "
            "'https://www.dailywire.com/show/c', 'free', 'series', 'numbered', 'Host', 'host', 'dailywire', 'newest_first')"
        ))
        for profile_id, max_items, live, proxy, handoffs in ((20, 25, 1, 0, "[7, 9]"), (21, 0, 0, 1, "[]")):
            connection.execute(text(
                "INSERT INTO stream_profiles (id, type, collection_id, enable_profile, token, use_downloads, "
                "use_source_stream, preferred_format, prefer_exact_match) "
                "VALUES (:id, 'rss', 1, 1, :token, 1, 1, 'format_720p', 0)"
            ), {"id": profile_id, "token": f"t{profile_id}"})
            connection.execute(text(
                "INSERT INTO stream_profiles_rss (id, feed_url, max_items, stream_live_episodes, proxy_source_stream, "
                "live_episode_handoff_ids) VALUES (:id, 'https://example.test/feed', :max_items, :live, :proxy, :handoffs)"
            ), {"id": profile_id, "max_items": max_items, "live": live, "proxy": proxy, "handoffs": handoffs})

    command.upgrade(config, VODLOFT_1_0_0RC2_REVISION)

    with engine.begin() as connection:
        rows = connection.execute(text(
            "SELECT id, max_items, stream_live_episodes, proxy_source_stream, live_episode_handoff_ids "
            "FROM stream_profiles ORDER BY id"
        )).all()
        rss_columns = {column["name"] for column in inspect(connection).get_columns("stream_profiles_rss")}
    assert [(row[0], row[1], bool(row[2]), bool(row[3]), json.loads(row[4])) for row in rows] == [
        (20, 25, True, False, [7, 9]),
        (21, 0, False, True, []),
    ]
    assert rss_columns == {"id", "feed_url", "video_output_mode"}

    command.downgrade(config, VODLOFT_0_8_0_REVISION)
    with engine.begin() as connection:
        assert connection.execute(text(
            "SELECT max_items, proxy_source_stream FROM stream_profiles_rss WHERE id = 20"
        )).one() == (25, 0)


def test_iptv_migration_gives_each_user_and_the_install_a_stream_token(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_8_0_REVISION)
    with engine.begin() as connection:
        for name in ("ann", "bob"):
            connection.execute(text(
                "INSERT INTO users (username, password_hash, session_version, library_collection_sort) "
                "VALUES (:name, 'x', 0, 'name')"
            ), {"name": name})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        tokens = connection.execute(text("SELECT stream_token FROM users")).scalars().all()
        install = connection.execute(text("SELECT stream_token FROM settings")).scalar_one()
    assert len(set(tokens)) == 2 and all(len(token) >= 32 for token in tokens)
    assert install and install not in tokens


def test_0_10_0_episodes_without_usable_media_leave_or_stay_removed_from_their_source(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_1_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key, episode_order) VALUES (1, 'c1', 'c1', 'C', "
            "'https://example.test/c1', 'FREE', 'podcast', 'numbered', 'Host', 'host', 'dailywire', 'newest_first')"
        ))
        # 1 has no files, 2 has files and its old identifier is free, 3 has files and 4 took its old identifier.
        for episode_id, identifier, status in (
            (1, "not-usable.1", "no_usable_media"), (2, "not-usable.2", "no_usable_media"),
            (3, "not-usable.3", "no_usable_media"), (4, "ep.6", "published_final"),
        ):
            connection.execute(text(
                "INSERT INTO media_items (id, uuid, type, source_key) VALUES (:id, :uuid, 'episode', 'dailywire')"
            ), {"id": episode_id, "uuid": f"e{episode_id}"})
            connection.execute(text(
                "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, "
                "slug, publish_status, sharing_url, source_slug) VALUES (:id, 1, 1, :id, :identifier, :slug, :status, "
                "'https://example.test', :slug)"
            ), {"id": episode_id, "identifier": identifier, "slug": f"e{episode_id}", "status": status})
        for episode_id, previous in ((1, "ep.4"), (2, "ep.5"), (3, "ep.6")):
            for key, value in (("no_usable_media.previous_identifier", previous), ("no_usable_media.reason", "not_found")):
                connection.execute(text(
                    "INSERT INTO metadata (parent_table, parent_id, key, value, created_at, updated_at) "
                    "VALUES ('media_items_episode', :id, :key, :value, '2026-11-18', '2026-11-18')"
                ), {"id": episode_id, "key": key, "value": value})
        for key, value in (("ep_id.latest_not_usable_num", "3"), ("ep_id.latest_aux_num", "2")):
            connection.execute(text(
                "INSERT INTO metadata (parent_table, parent_id, key, value, created_at, updated_at) "
                "VALUES ('collections', 1, :key, :value, '2026-11-18', '2026-11-18')"
            ), {"key": key, "value": value})
        for download_id, episode_id in ((1, 2), (2, 3)):
            connection.execute(text(
                "INSERT INTO media_downloads (id, type, media_item_id, local_media_profile_id, file_path, artifact_status) "
                "VALUES (:id, 'episode', :media, 1, '/downloads/' || :id, 'missing')"
            ), {"id": download_id, "media": episode_id})

    command.upgrade(config, VODLOFT_0_10_0_REVISION)

    with engine.connect() as connection:
        episodes = connection.execute(text(
            "SELECT e.id, e.episode_identifier, e.publish_status, m.removed_from_source "
            "FROM media_items_episode e JOIN media_items m ON m.id = e.id ORDER BY e.id"
        )).all()
        assert [tuple(row) for row in episodes] == [
            (2, "ep.5", "published_final", 1), (3, "aux.3", "published_final", 1), (4, "ep.6", "published_final", 0),
        ]
        assert connection.execute(text("SELECT count(*) FROM media_items WHERE id = 1")).scalar_one() == 0
        assert dict(connection.execute(text("SELECT key, value FROM metadata WHERE parent_table = 'collections'")).all()) == {
            "ep_id.latest_aux_num": "3",
        }
        assert connection.execute(text(
            "SELECT count(*) FROM metadata WHERE parent_table = 'media_items_episode'"
        )).scalar_one() == 0


def test_a_webdav_folder_name_becomes_the_profiles_title(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key, episode_order) VALUES (1, 'c1', 'c1', 'The Show', "
            "'https://www.youtube.com/@host', 'free', 'series', 'date_based', 'Host', 'host', 'ytdlp', 'newest_first')"
        ))
        # A folder name of its own, one that is the collection's title, and none beside a title of its own.
        for profile_id, title, folder_name in ((1, "Listed", "Folder"), (2, "Listed", "The Show"), (3, "Listed", None)):
            connection.execute(text(
                "INSERT INTO stream_profiles (id, type, collection_id, overwrite_collection_title, enable_profile, "
                "token, use_downloads, use_source_stream, preferred_format, prefer_exact_match, ep_id_type_list, "
                "max_items, stream_live_episodes, proxy_source_stream, live_episode_handoff_ids) "
                "VALUES (:id, 'webdav', 1, :title, 1, :token, 1, 0, 'best', 0, '[]', 0, 0, 1, '[]')"
            ), {"id": profile_id, "title": title, "token": f"t{profile_id}"})
            connection.execute(text(
                "INSERT INTO stream_profiles_webdav (id, folder_name, season_folders, metadata_files) "
                "VALUES (:id, :folder_name, 'season', 'none')"
            ), {"id": profile_id, "folder_name": folder_name})

    command.upgrade(config, VODLOFT_0_9_1_REVISION)

    with engine.connect() as connection:
        titles = dict(connection.execute(text("SELECT id, overwrite_collection_title FROM stream_profiles")).all())
        columns = [row[1] for row in connection.execute(text("PRAGMA table_info(stream_profiles_webdav)"))]
    assert titles == {1: "Folder", 2: None, 3: "Listed"}
    assert "folder_name" not in columns


def test_webdav_shares_become_downloads_only(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key, episode_order) VALUES (1, 'c1', 'c1', 'The Show', "
            "'https://www.dailywire.com/show/c1', 'free', 'series', 'date_based', 'Host', 'host', 'dailywire', "
            "'newest_first')"
        ))
        # A share that streamed from the Site only, one that did both, and an RSS feed that streams.
        for profile_id, profile_type, use_downloads, use_source_stream in (
            (1, "webdav", 0, 1), (2, "webdav", 1, 1), (3, "rss", 0, 1),
        ):
            connection.execute(text(
                "INSERT INTO stream_profiles (id, type, collection_id, enable_profile, token, use_downloads, "
                "use_source_stream, preferred_format, prefer_exact_match, ep_id_type_list, max_items, "
                "stream_live_episodes, proxy_source_stream, live_episode_handoff_ids) "
                "VALUES (:id, :type, 1, 1, :token, :downloads, :stream, 'format_1080p', 0, '[]', 0, 0, 1, '[]')"
            ), {"id": profile_id, "type": profile_type, "token": f"t{profile_id}", "downloads": use_downloads,
                "stream": use_source_stream})

    command.upgrade(config, VODLOFT_0_9_1_REVISION)

    with engine.connect() as connection:
        sources = connection.execute(text(
            "SELECT id, use_downloads, use_source_stream FROM stream_profiles ORDER BY id"
        )).all()
    assert [tuple(row) for row in sources] == [(1, 1, 0), (2, 1, 0), (3, 0, 1)]


def test_every_collection_numbers_its_extras_in_episode_index_order(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_0_REVISION)
    with engine.begin() as connection:
        for collection_id in (1, 2):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key, episode_order) VALUES (:id, :slug, :slug, 'Show', "
                "'https://example.test/' || :slug, 'free', 'series', 'numbered', 'Host', 'host', 'dailywire', 'newest_first')"
            ), {"id": collection_id, "slug": f"c{collection_id}"})
        for season_id, collection_id, season_type in ((1, 1, "normal"), (2, 1, "extra"), (3, 2, "normal")):
            connection.execute(text(
                "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
                "VALUES (:id, :collection, :id, :slug, :slug, :type, :id)"
            ), {"id": season_id, "collection": collection_id, "slug": f"s{season_id}", "type": season_type})
        # Listed out of index order: the numbers follow the index, and each collection counts on its own.
        for episode_id, collection_id, season_id, index, identifier in (
            (10, 1, 1, 4, "aux.1"), (11, 1, 1, 1, "ep.1"), (12, 1, 2, 2, "ep.2"), (13, 1, 1, 3, "ep-extra.trailer.1.1"),
            (14, 1, 1, 5, "ep.3"), (15, 2, 3, 1, "short.1"),
        ):
            connection.execute(text(
                "INSERT INTO media_items (id, uuid, type, source_key) VALUES (:id, :uuid, 'episode', 'dailywire')"
            ), {"id": episode_id, "uuid": f"episode-{episode_id}"})
            connection.execute(text(
                "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, slug, "
                "publish_status, sharing_url, source_slug) VALUES (:id, :collection, :season, :index, :identifier, "
                ":slug, 'published_final', 'https://example.test', :slug)"
            ), {"id": episode_id, "collection": collection_id, "season": season_id, "index": index,
                "identifier": identifier, "slug": f"e{episode_id}"})

    command.upgrade(config, VODLOFT_0_9_1_REVISION)

    with engine.connect() as connection:
        numbers = dict(connection.execute(text("SELECT id, extra_index FROM media_items_episode")).all())
    assert numbers == {10: 3, 11: None, 12: 1, 13: 2, 14: None, 15: 1}


def test_0_10_0_movie_profiles_become_video_profiles_that_say_what_they_are_for(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_1_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        profiles = (
            # id, slug, type, template, Sites
            (1, "vodloft-movies", "movie", "/downloads/movies/{{ movie_title }}/{{ title }}.ext", '["dailywire"]'),
            (2, "vodloft-videos", "video", "/downloads/videos/{{ title }} [{{ slug }}].ext", '["youtube"]'),
            # The same template and format as profile 2.
            (3, "clash", "movie", "/downloads/videos/{{ title }} [{{ slug }}].ext", '["dailywire"]'),
            (4, "own", "video", "/downloads/own/{{ title }}.ext", '["youtube"]'),
        )
        for profile_id, slug, profile_type, path, site_keys in profiles:
            connection.execute(text(
                "INSERT INTO local_media_profiles (id, slug, name, type, output_template, preferred_format, video_codecs, "
                "site_keys, include_upcoming_sites) VALUES (:id, :slug, :slug, :type, :path, 'format_1080p', '[]', :keys, 1)"
            ), {"id": profile_id, "slug": slug, "type": profile_type, "path": path, "keys": site_keys})
            connection.execute(text(f"INSERT INTO local_media_profiles_{profile_type} (id) VALUES (:id)"), {"id": profile_id})
        # The seeded Videos profile already holds a movie, so it stays available for movies too.
        connection.execute(text(
            "INSERT INTO media_downloads (id, type, local_media_profile_id, media_item_id, file_path) "
            "VALUES (1, 'movie', 2, 1, '/downloads/movie.mp4')"
        ))

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = {
            row.id: row for row in connection.execute(text(
                "SELECT p.id, p.type, p.output_template, p.site_keys, p.include_upcoming_sites, v.video_scope "
                "FROM local_media_profiles p JOIN local_media_profiles_video v ON v.id = p.id"
            ))
        }
        assert "local_media_profiles_movie" not in inspect(connection).get_table_names()
    assert sorted(rows) == [1, 2, 3, 4]
    assert {row.type for row in rows.values()} == {"video"}
    # Former Movie profiles keep their Sites and stop taking new ones; the Video profiles are left as they were.
    assert [(json.loads(rows[key].site_keys), bool(rows[key].include_upcoming_sites)) for key in (1, 2, 3, 4)] == [
        (["dailywire"], False), (["youtube"], True), (["dailywire"], False), (["youtube"], True),
    ]
    assert rows[1].output_template == "/downloads/movies/{{ movie_title }}/{{ title }}.ext"
    # A Jinja comment keeps the clashing template apart without naming any file differently.
    assert rows[3].output_template == "/downloads/videos/{{ title }} [{{ slug }}].ext{# kept apart from vodloft-videos #}"
    assert {key: row.video_scope for key, row in rows.items()} == {1: "movies", 2: "both", 3: "both", 4: "both"}


def test_0_10_0_a_profile_for_podcasts_and_series_is_stored_under_its_own_name(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_1_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        for profile_id, scope in ((1, "both"), (2, "podcast"), (3, "series")):
            connection.execute(text(
                "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, video_codecs, type) "
                "VALUES (:id, :id, :id, '/downloads/' || :id || '.ext', 'format_1080p', '[]', 'collection')"
            ), {"id": profile_id})
            connection.execute(text(
                "INSERT INTO local_media_profiles_collection (id, collection_scope) VALUES (:id, :scope)"
            ), {"id": profile_id, "scope": scope})

    def scopes():
        with engine.connect() as connection:
            return connection.execute(text("SELECT collection_scope FROM local_media_profiles_collection ORDER BY id")).scalars().all()

    def scope_default():
        column = next(c for c in inspect(engine).get_columns("local_media_profiles_collection") if c["name"] == "collection_scope")
        return column["default"]

    command.upgrade(config, HEAD_REVISION)
    assert scopes() == ["podcast-and-series", "podcast", "series"]
    assert "podcast-and-series" in scope_default()

    command.downgrade(config, VODLOFT_0_9_1_REVISION)
    assert scopes() == ["both", "podcast", "series"]
    assert "both" in scope_default()


def test_0_10_0_the_sites_get_their_order_and_the_always_listed_sites_become_rows(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_1_REVISION)
    with engine.begin() as connection:
        for key, name, domain in (("youtube", "YouTube", "youtube.com"), ("twitch", "Twitch", "twitch.tv")):
            connection.execute(text("INSERT INTO sites (key, name, domains) VALUES (:key, :name, :domains)"), {
                "key": key, "name": name, "domains": json.dumps([domain]),
            })

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text("SELECT key, domains FROM sites ORDER BY position")).all()
    # Numbered by name, with The Daily Wire and NPO Start added beside the YouTube row the installation had.
    assert [key for key, _ in rows] == ["npo", "dailywire", "twitch", "youtube"]
    assert json.loads(dict(rows)["npo"]) == ["npo.nl"]


def test_0_10_0_installations_with_notification_rules_get_the_new_lists_rule(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_1_REVISION)
    with engine.connect() as connection:
        before = connection.execute(text("SELECT default_key FROM notification_rules ORDER BY position")).scalars().all()

    command.upgrade(config, "4c7e19a2b6d0")

    with engine.connect() as connection:
        rules = connection.execute(text(
            "SELECT default_key, event, position, push FROM notification_rules ORDER BY position"
        )).all()
    assert before and "new_lists_found" not in before
    assert [rule.default_key for rule in rules] == [*before, "new_lists_found"]
    assert tuple(rules[-1]) == ("new_lists_found", "new_lists_found", rules[-2].position + 1, 1)


def test_0_10_0_seasons_of_sites_with_their_own_seasons_came_from_the_site(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_1_REVISION)
    with engine.begin() as connection:
        # A Daily Wire show and a YouTube channel.
        for collection_id, source_key in ((1, "dailywire"), (2, "ytdlp")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key, episode_order) VALUES (:id, 'uuid-' || :id, 'c' || :id, 'C', "
                "'https://example.test/' || :id, 'free', 'series', 'seasonal', 'Host', 'host', :source, 'oldest_first')"
            ), {"id": collection_id, "source": source_key})
        for season_id, collection_id, slug in ((1, 1, "season-1"), (2, 1, "2024"), (3, 2, "2023"), (4, 2, "vlogs")):
            connection.execute(text(
                "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
                "VALUES (:id, :collection, :id, :slug, :slug, 'normal', :id)"
            ), {"id": season_id, "collection": collection_id, "slug": slug})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT id, origin FROM seasons ORDER BY id")).all() == [
            (1, "site"), (2, "vodloft"), (3, "vodloft"), (4, "vodloft"),
        ]
        collection = connection.execute(text(
            "SELECT kind, link_seasons, loose_videos, repeat_videos, new_lists, creator_id FROM collections WHERE id = 2"
        )).one()
    # Every collection starts as a channel collection without lists, its videos in a season per year; a background
    # migration tells its kind.
    assert tuple(collection) == ("channel", "off", "by_year", "one_season", "{}", None)


def test_0_10_0_downgrades_to_0_9_1_and_upgrades_again(migration_database):
    _database_path, _engine = migration_database
    from backend.db.migrations import check_database, get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, HEAD_REVISION)
    command.downgrade(config, VODLOFT_0_9_1_REVISION)
    command.upgrade(config, HEAD_REVISION)

    check_database()


def test_dw_episode_number_becomes_source_number_in_episodes_and_saved_templates(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_9_1_REVISION)
    template = "/downloads/{{ dw_episode_number }} {{ title | default('dw_episode_number') }} dw_episode_number.ext"
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, video_codecs, type) "
            "VALUES (5, 'p', 'P', :template, 'format_1080p', '[]', 'collection')"
        ), {"template": template})

    command.upgrade(config, VODLOFT_0_10_0_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT output_template FROM local_media_profiles")).scalar_one() == (
            "/downloads/{{ source_number }} {{ title | default('dw_episode_number') }} dw_episode_number.ext"
        )
    assert "source_number" in {column["name"] for column in inspect(engine).get_columns("media_items_episode")}

    command.downgrade(config, VODLOFT_0_9_1_REVISION)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT output_template FROM local_media_profiles")).scalar_one() == template
    assert "dw_episode_number" in {column["name"] for column in inspect(engine).get_columns("media_items_episode")}


def test_yt_dlp_options_vodloft_now_refuses_become_comments(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config
    from sources.ytdlp_options import check_ytdlp_options

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_0_REVISION)
    collection_options = "--concurrent-fragments 4\n--limit-rate 2M\n# --test\n--remove-chapters Intro --no-mtime"
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key, episode_order, ytdlp_options) VALUES (1, 'c1', 'c1', 'Channel', "
            "'https://example.test/c1', 'free', 'series', 'seasonal', 'Author', 'author', 'ytdlp', 'newest_first', "
            ":options)"
        ), {"options": collection_options})
        connection.execute(text("UPDATE settings SET ytdlp_options = :options"), {"options": "--no-warn\n-N 4"})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        collection = connection.execute(text("SELECT ytdlp_options FROM collections")).scalar_one()
        source = connection.execute(text("SELECT ytdlp_options FROM settings")).scalar()
    note = "# Turned off by VODLoft, which no longer takes this option here: "
    assert collection.splitlines() == [
        "--concurrent-fragments 4", f"{note}--limit-rate 2M", "# --test", f"{note}--remove-chapters Intro --no-mtime",
    ]
    # An abbreviated option is matched the way yt-dlp matches it.
    assert source.splitlines() == [f"{note}--no-warn", "-N 4"]
    # What is left passes VODLoft's check, so downloads keep working.
    assert all(line.status == "valid" for line in check_ytdlp_options(collection))
    assert all(line.status == "valid" for line in check_ytdlp_options(source))

    command.downgrade(config, VODLOFT_0_10_0_REVISION)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT ytdlp_options FROM collections")).scalar_one() == collection_options


def test_1_0_0_downgrades_to_0_10_1_and_upgrades_again(migration_database):
    _database_path, _engine = migration_database
    from backend.db.migrations import check_database, get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, HEAD_REVISION)
    command.downgrade(config, VODLOFT_0_10_1_REVISION)
    command.upgrade(config, HEAD_REVISION)

    check_database()


def test_0_10_1_downgrades_to_0_10_0_and_upgrades_again(migration_database):
    _database_path, _engine = migration_database
    from backend.db.migrations import check_database, get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, HEAD_REVISION)
    command.downgrade(config, VODLOFT_0_10_0_REVISION)
    command.upgrade(config, HEAD_REVISION)

    check_database()


def test_downloads_get_the_time_of_their_first_download(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_0_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        # 1 was downloaded twice, 2 is an adopted file without a completed attempt, 3 has no file.
        for download_id, downloaded_at in ((1, "2026-11-20 10:00:00"), (2, "2026-11-01 10:00:00"), (3, None)):
            connection.execute(text(
                "INSERT INTO media_downloads (id, type, media_item_id, local_media_profile_id, file_path, "
                "artifact_status, automatic_retry_suppressed, downloaded_at) "
                "VALUES (:id, 'episode', :id, 1, '', 'absent', 0, :downloaded_at)"
            ), {"id": download_id, "downloaded_at": downloaded_at})
        for history_id, occurred_at in ((1, "2026-11-04 10:00:00"), (2, "2026-11-20 10:00:00")):
            connection.execute(text(
                "INSERT INTO media_download_history (id, media_download_id, action, metadata, occurred_at) "
                "VALUES (:id, 1, 'completed', '{}', :occurred_at)"
            ), {"id": history_id, "occurred_at": occurred_at})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        first = dict(connection.execute(text("SELECT id, first_downloaded_at FROM media_downloads")).all())
    assert first == {1: "2026-11-04 10:00:00", 2: "2026-11-01 10:00:00", 3: None}


def test_what_the_channel_season_holds_and_where_videos_in_no_list_go_become_one_setting(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_0_REVISION)
    rows = (
        # Playlists off: a season per year, whatever the channel season would have held.
        (1, "channel", "off", "one_season", "everything"),
        (2, "channel", "all", "one_season", "everything"),
        (3, "channel", "selected", "one_season", "unlisted"),
        (4, "channel", "all", "by_year", "everything"),
        (5, "list", "off", "one_season", "everything"),
    )
    with engine.begin() as connection:
        for collection_id, kind, link_seasons, loose, channel in rows:
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key, episode_order, kind, link_seasons, loose_videos, channel_season) "
                "VALUES (:id, 'uuid-' || :id, 'c' || :id, 'C', 'https://example.test/' || :id, 'free', 'series', "
                "'seasonal', 'Host', 'host', 'ytdlp', 'oldest_first', :kind, :link_seasons, :loose, :channel)"
            ), {"id": collection_id, "kind": kind, "link_seasons": link_seasons, "loose": loose, "channel": channel})

    command.upgrade(config, VODLOFT_0_10_1_REVISION)

    with engine.connect() as connection:
        grouping = dict(connection.execute(text("SELECT id, loose_videos FROM collections")).all())
    assert grouping == {1: "by_year", 2: "everything", 3: "one_season", 4: "by_year", 5: "one_season"}
    assert "channel_season" not in {column["name"] for column in inspect(engine).get_columns("collections")}


def test_odysee_site_becomes_the_lbry_site_its_links_have(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_0_REVISION)
    with engine.begin() as connection:
        # Odysee added by its home page, and an Odysee channel added by its link before that.
        connection.execute(text(
            "INSERT INTO sites (key, name, domains, position) VALUES ('odysee', 'Odysee', '[\"odysee.com\"]', 1), "
            "('lbry', 'odysee.com', '[]', 2)"
        ))
        for collection_id, site_key in ((1, "odysee"), (2, "lbry")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key, episode_order, site_key) VALUES (:id, 'uuid-' || :id, 'c' || :id, 'C', "
                "'https://odysee.com/@c' || :id, 'free', 'series', 'numbered', 'Host', 'host', 'ytdlp', 'oldest_first', "
                ":site_key)"
            ), {"id": collection_id, "site_key": site_key})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT key, name, domains FROM sites WHERE key IN ('odysee', 'lbry')"
        )).all() == [("lbry", "Odysee", '["odysee.com"]')]
        assert connection.execute(text("SELECT site_key FROM collections ORDER BY id")).scalars().all() == ["lbry", "lbry"]


def test_each_list_has_its_own_choice_and_lists_laid_out_by_year_are_part_of_the_collection(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_0_REVISION)
    rows = (
        # Every list in as seasons, every list in laid out by year, a few picked laid out by year, a collection of
        # only its lists laid out by year, lists off, and a few picked as seasons.
        (1, "list", "all", "add", "season_each", '{"playlist": "ask"}'),
        (2, "list", "all", "add", "by_year", '{"playlist": "ignore"}'),
        (3, "list", "selected", "add", "by_year", '{"playlist": "ask"}'),
        (4, "custom", "all", "only", "by_year", '{}'),
        (5, "list", "off", "add", "by_year", '{}'),
        (6, "list", "selected", "add", "season_each", '{"playlist": "ask"}'),
    )
    with engine.begin() as connection:
        for collection_id, kind, link_seasons, outside, layout, new_lists in rows:
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key, episode_order, kind, link_seasons, outside_videos, list_layout, "
                "new_lists) VALUES (:id, 'uuid-' || :id, 'c' || :id, 'C', 'https://example.test/' || :id, 'free', "
                "'series', 'seasonal', 'Host', 'host', 'ytdlp', 'oldest_first', :kind, :link_seasons, :outside, :layout, "
                ":new_lists)"
            ), {"id": collection_id, "kind": kind, "link_seasons": link_seasons, "outside": outside, "layout": layout,
                "new_lists": new_lists})
            # A list switched off, which waits for the user's choice.
            connection.execute(text(
                "INSERT INTO collection_lists (collection_id, ref, source_key, url, title, as_season, enabled, status) "
                "VALUES (:id, 'PL' || :id, 'ytdlp', 'https://example.test/PL' || :id, 'List', 1, 0, 'new')"
            ), {"id": collection_id})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        found = {row[0]: tuple(row[1:]) for row in connection.execute(text(
            "SELECT c.id, c.link_seasons, c.loose_videos, c.new_lists, l.enabled, l.status, l.as_season FROM collections c "
            "JOIN collection_lists l ON l.collection_id = c.id"
        )).all()}
        columns = {column["name"] for column in inspect(engine).get_columns("collections")}
    assert found == {
        # Every list was in, and new ones come in the same way.
        1: ("on", "one_season", '{"playlist": "add"}', 1, "known", 1),
        # Lists laid out by year beside the collection's own videos are part of it, with every video by year.
        2: ("on", "by_year", '{"playlist": "contents"}', 1, "known", 0),
        # A list that was not picked stays off.
        3: ("on", "by_year", '{"playlist": "ask"}', 0, "new", 0),
        # The lists decide what is in, and what is part of the collection goes in a season per year.
        4: ("on", "by_year", "{}", 1, "known", 0),
        5: ("off", "one_season", "{}", 0, "new", 1),
        6: ("on", "one_season", '{"playlist": "ask"}', 0, "new", 1),
    }
    assert {"lists_as_seasons", "list_layout"}.isdisjoint(columns) and "feed_seasons" in columns


def _own_integer_id_tables() -> list:
    from backend.db.core import Base, load_database_models

    load_database_models()
    return [
        table for table in Base.metadata.sorted_tables
        if [column.name for column in table.primary_key.columns] == ["id"]
        and table.c.id.type.python_type is int and not table.c.id.foreign_keys
    ]


def test_every_table_with_its_own_integer_id_never_reuses_an_id(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import upgrade_database

    tables = _own_integer_id_tables()
    assert tables
    upgrade_database()

    with engine.connect() as connection:
        created = dict(connection.exec_driver_sql("SELECT name, sql FROM sqlite_master WHERE type = 'table'").all())
    for table in tables:
        assert table.dialect_options["sqlite"]["autoincrement"], table.name
        assert "PRIMARY KEY AUTOINCREMENT" in created[table.name], table.name


def test_existing_tables_keep_their_rows_and_never_give_a_deleted_id_again(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_0_REVISION)
    with engine.begin() as connection:
        for user_id in (1, 2, 3):
            connection.execute(
                text("INSERT INTO users (id, username, password_hash, stream_token) VALUES (:id, :name, 'x', :name)"),
                {"id": user_id, "name": f"user-{user_id}"},
            )
        connection.execute(text("DELETE FROM users WHERE id = 3"))
        indexes_before = connection.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'users' ORDER BY name"
        ).all()

    command.upgrade(config, HEAD_REVISION)

    with engine.begin() as connection:
        assert connection.execute(text("SELECT id FROM users ORDER BY id")).scalars().all() == [1, 2]
        connection.execute(text("INSERT INTO users (username, password_hash, stream_token) VALUES ('user-4', 'x', 'user-4')"))
        connection.execute(text("DELETE FROM users WHERE username = 'user-4'"))
        connection.execute(text("INSERT INTO users (username, password_hash, stream_token) VALUES ('user-5', 'x', 'user-5')"))
        # The upgrade counts on from the highest id still there; from then on a deleted id never comes back.
        assert connection.execute(text("SELECT id FROM users WHERE username = 'user-5'")).scalar_one() == 4
        indexes_after = connection.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'users' ORDER BY name"
        ).all()
        # Besides the one index added since: a user's identity at the OpenID Connect provider.
        assert [index for index in indexes_after if index[0] != "uq_users_oidc_identity"] == indexes_before
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []


def test_source_number_is_called_site_number_in_saved_templates(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    template = "/downloads/{{ source_number }} {{ title | default('source_number') }} source_number.ext"
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, video_codecs, type) "
            "VALUES (5, 'p', 'P', :template, 'format_1080p', '[]', 'collection')"
        ), {"template": template})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT output_template FROM local_media_profiles")).scalar_one() == (
            "/downloads/{{ site_number }} {{ title | default('source_number') }} source_number.ext"
        )

    command.downgrade(config, VODLOFT_0_10_1_REVISION)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT output_template FROM local_media_profiles")).scalar_one() == template


def test_collections_no_longer_keep_episode_number_counters(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    with engine.begin() as connection:
        for parent_table, key in (
            ("collections", "ep_id.latest_aux_num"), ("collections", "ep_id.latest_trailer_num"),
            ("collections", "ep_id.latest_ep_date"), ("collections", "other.setting"),
            ("media_items_episode", "ep_id.latest_aux_num"),
        ):
            connection.execute(text(
                "INSERT INTO metadata (parent_table, parent_id, key, value, created_at, updated_at) "
                "VALUES (:parent_table, 1, :key, '2', '2026-11-27', '2026-11-27')"
            ), {"parent_table": parent_table, "key": key})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT parent_table, key FROM metadata ORDER BY parent_table")).all() == [
            ("collections", "other.setting"), ("media_items_episode", "ep_id.latest_aux_num"),
        ]


def test_events_get_their_severity_and_failing_destinations_their_default_rule(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    with engine.begin() as connection:
        for event in ("disk_almost_full", "new_lists_found", "episode_downloaded"):
            connection.execute(text(
                "INSERT INTO notification_events (event, occurred_at, title, body, data) "
                "VALUES (:event, '2026-11-27 10:00:00', 'x', '', '{}')"
            ), {"event": event})
        connection.execute(text(
            "INSERT INTO notification_rules (position, personal, default_key, enabled, event, collection_scope, "
            "collection_ids, push, destination_ids, delivery, summary_time) "
            "VALUES (4, 0, 'task_failing', 1, 'task_failing', 'any', '[]', 1, '[]', 'now', '08:00')"
        ))

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert dict(connection.execute(text("SELECT event, severity FROM notification_events")).all()) == {
            "disk_almost_full": "problem", "new_lists_found": "needs_you", "episode_downloaded": "news",
        }
        # Not every old default rule was there as it came, so the failing destinations rule stays one of its own.
        assert connection.execute(text(
            "SELECT event, push, position = (SELECT max(position) FROM notification_rules) FROM notification_rules "
            "WHERE event = 'destination_failing'"
        )).one() == ("destination_failing", 1, 1)


def test_stored_collection_health_and_put_off_suggestions_become_attention_states(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    with engine.begin() as connection:
        for collection_id, issues in ((1, '{"moves": 3}'), (2, '{"new_lists": 1}'), (3, '{}')):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key, episode_order, healthy, health_issues) VALUES (:id, 'uuid-' || :id, "
                "'c' || :id, 'C' || :id, 'https://example.test/' || :id, 'free', 'series', 'seasonal', 'Host', 'host', "
                "'ytdlp', 'oldest_first', :healthy, :issues)"
            ), {"id": collection_id, "healthy": issues == "{}", "issues": issues})
        connection.execute(text(
            "INSERT INTO collection_lists (collection_id, ref, source_key, url, title, as_season, enabled, status) "
            "VALUES (2, 'PLnew', 'ytdlp', 'https://example.test/PLnew', 'Fresh', 1, 0, 'new')"
        ))
        connection.execute(text(
            "INSERT INTO health_dismissals (kind, subject, until) VALUES ('creators', 'youtube:UCann', NULL), "
            "('creators', 'youtube:UCbob', '2026-12-05 10:00:00')"
        ))

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT kind, subject_key, collection_id, title, url, data, put_off_until FROM attention_states "
            "WHERE resolved_at IS NULL ORDER BY kind, subject_key"
        )).all()
        assert [row[:5] for row in rows] == [
            ("creators_to_group", "youtube:UCann", None, "Group a creator's collections", None),
            ("creators_to_group", "youtube:UCbob", None, "Group a creator's collections", None),
            ("moves_waiting", "collection:1", 1, "3 to move in C1", "/collection/c1?move=1"),
            ("new_lists_found", "collection:2", 2, "New lists for C2", "/edit-collection/2?seasons=1"),
        ]
        assert [json.loads(row[5]) for row in rows[2:]] == [{"count": 3}, {"count": 1, "lists": ["Fresh"]}]
        assert [str(row[6])[:4] for row in rows[:2]] == ["9999", "2026"]
        assert "health_dismissals" not in inspect(connection).get_table_names()
        assert "health_issues" not in {column["name"] for column in inspect(connection).get_columns("collections")}


def _shared_rule(connection, key: str, *, enabled: int = 1, position: int = 1, destinations: str = "[]") -> None:
    connection.execute(text(
        "INSERT INTO notification_rules (position, personal, default_key, enabled, event, collection_scope, "
        "collection_ids, push, destination_ids, delivery, summary_time) "
        "VALUES (:position, 0, :key, :enabled, :key, 'any', '[]', 1, :destinations, 'now', '08:00')"
    ), {"key": key, "enabled": enabled, "position": position, "destinations": destinations})


_OLD_PROBLEM_DEFAULTS = ("download_failed", "sign_in_needed", "disk_almost_full", "task_failing", "destination_failing")


def test_untouched_default_rules_become_one_rule_per_severity(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM notification_rules"))
        for position, key in enumerate((*_OLD_PROBLEM_DEFAULTS, "update_available", "new_lists_found"), start=1):
            _shared_rule(connection, key, position=position)

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT default_key, event, enabled, push, remind_daily FROM notification_rules ORDER BY position"
        )).all() == [
            ("problems", "any_problem", 1, 1, 0), ("update_available", "update_available", 1, 1, 0),
            ("choices", "any_needs_you", 1, 1, 0),
        ]


def test_changed_default_rules_stay_as_they_are_beside_the_new_ones_switched_off(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM notification_rules"))
        for position, key in enumerate(_OLD_PROBLEM_DEFAULTS, start=1):
            _shared_rule(connection, key, position=position, enabled=0 if key == "disk_almost_full" else 1)
        _shared_rule(connection, "new_lists_found", position=9, destinations="[3]")

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT default_key, event, enabled FROM notification_rules ORDER BY position, id"
        )).all()
        assert ("problems", "any_problem", 0) in rows and ("choices", "any_needs_you", 0) in rows
        assert (None, "disk_almost_full", 0) in rows and (None, "new_lists_found", 1) in rows
        assert len(rows) == len(_OLD_PROBLEM_DEFAULTS) + 3

    command.downgrade(config, VODLOFT_0_10_1_REVISION)
    command.upgrade(config, HEAD_REVISION)


def test_users_limited_to_sources_and_domains_get_the_same_sites(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO sites (key, name, domains, position) VALUES "
            "('vimeo', 'Vimeo', '[\"vimeo.com\"]', 6)"
        ))
        for user_id, all_sources in ((1, 1), (2, 0), (3, 0), (4, 0)):
            connection.execute(text(
                "INSERT INTO users (id, username, password_hash, stream_token, all_sources) "
                "VALUES (:id, :name, 'x', :name, :all_sources)"
            ), {"id": user_id, "name": f"user-{user_id}", "all_sources": all_sources})
        for user_id, source_key, domains in (
            (2, "ytdlp", '["www.youtube.com", "rumble.com"]'),
            (2, "npo", None),
            (3, "ytdlp", None),
            (3, "dailywire", None),
            (4, "dailywire", None),
        ):
            connection.execute(text(
                "INSERT INTO user_source_access (user_id, source_key, domains) VALUES (:user_id, :source_key, :domains)"
            ), {"user_id": user_id, "source_key": source_key, "domains": domains})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT id, all_sites, other_sites FROM users ORDER BY id")).all() == [
            (1, 1, 0), (2, 0, 0), (3, 0, 1), (4, 0, 0),
        ]
        assert connection.execute(text(
            "SELECT user_id, site_key, allowed FROM user_site_access ORDER BY user_id, site_key"
        )).all() == [
            # rumble.com is on no Site VODLoft knows, so it is left out.
            (2, "npo", 1), (2, "youtube", 1),
            (3, "dailywire", 1), (3, "npo", 0),
            (4, "dailywire", 1),
        ]

    command.downgrade(config, VODLOFT_0_10_1_REVISION)
    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT user_id, source_key, domains FROM user_source_access ORDER BY user_id, source_key"
        )).all() == [
            (2, "npo", None), (2, "ytdlp", '["youtube.com"]'),
            (3, "dailywire", None), (3, "ytdlp", None),
            (4, "dailywire", None),
        ]
    command.upgrade(config, HEAD_REVISION)


def test_request_waits_are_no_longer_named_for_the_daily_wire(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    old_meta = {
        "_operation_wait_state": {
            "reason": "daily_wire_request_queue", "message": "Waiting for a turn to request The Daily Wire",
        },
        "_progress_meta": {"stages": [
            {"id": "prepare", "wait": {"reason": "daily_wire_request_cooldown"}},
            {"id": "media", "wait": {"reason": "upstream_retry", "message": "Waiting for The Daily Wire retry interval"}},
        ]},
        "title": "daily_wire_request_queue explained",
    }
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        connection.execute(text(
            "INSERT INTO task_definitions (id, key, title, allowed_resource_types, default_max_retries) "
            "VALUES (9, 'download_media', 'Download', '[]', 0)"
        ))
        connection.execute(text(
            "INSERT INTO task_runs (id, definition_id, resource_type, resource_id, status, attempt_count, "
            "max_retries, meta) VALUES (1, 9, 'SYSTEM', NULL, 'RUNNING', 0, 0, :meta)"
        ), {"meta": json.dumps(old_meta)})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        meta = json.loads(connection.execute(text("SELECT meta FROM task_runs WHERE id = 1")).scalar_one())
    assert meta == {
        "_operation_wait_state": {"reason": "request_queue", "message": "Waiting for a turn to make a request"},
        "_progress_meta": {"stages": [
            {"id": "prepare", "wait": {"reason": "request_cooldown"}},
            {"id": "media", "wait": {"reason": "upstream_retry", "message": "Waiting for the server's retry interval"}},
        ]},
        "title": "daily_wire_request_queue explained",
    }

    command.downgrade(config, VODLOFT_0_10_1_REVISION)
    with engine.connect() as connection:
        assert json.loads(connection.execute(text("SELECT meta FROM task_runs WHERE id = 1")).scalar_one()) == old_meta


def test_a_channel_season_that_held_everything_holds_what_is_in_no_list(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    grouping = {"origin": "seasons", "setting": "loose_videos", "subject_id": None, "title": None}
    causes = {
        # The change only switched what the channel season held: it changes nothing now.
        1: [{**grouping, "before": "everything", "after": "one_season"}],
        2: [{**grouping, "before": "everything", "after": "by_year"},
            {**grouping, "setting": "link_seasons", "before": "off", "after": "on"}],
        3: [],
    }
    with engine.begin() as connection:
        for collection_id, loose in ((1, "one_season"), (2, "by_year"), (3, "everything")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key, episode_order, kind, link_seasons, loose_videos, move_causes) "
                "VALUES (:id, 'uuid-' || :id, 'c' || :id, 'C', 'https://example.test/' || :id, 'free', 'series', "
                "'numbered', 'Host', 'host', 'ytdlp', 'oldest_first', 'channel', 'all', :loose, :causes)"
            ), {"id": collection_id, "loose": loose, "causes": json.dumps(causes[collection_id])})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text("SELECT id, loose_videos, move_causes, show_seasons FROM collections")).all()
    assert {row.id: row.loose_videos for row in rows} == {1: "one_season", 2: "by_year", 3: "one_season"}
    assert {row.id: json.loads(row.move_causes) for row in rows} == {
        1: [],
        2: [{**grouping, "before": "one_season", "after": "by_year"},
            {**grouping, "setting": "link_seasons", "before": "off", "after": "on"}],
        3: [],
    }
    assert not any(row.show_seasons for row in rows)


def test_videos_that_left_their_collection_are_no_longer_marked_removed_from_their_site(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, "53ccf2a15914")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key, episode_order, kind) VALUES (1, 'uuid-1', 'c', 'C', "
            "'https://example.test/c', 'free', 'series', 'numbered', 'Host', 'host', 'ytdlp', 'oldest_first', 'channel')"
        ))
        connection.execute(text(
            "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
            "VALUES (1, 1, 1, 'loose', 'Not in playlist', 'season', 1), (2, 1, 2, 'pl', 'Playlist', 'season', 2)"
        ))
        # id, video, removed, from a playlist: 1 is a second copy of 2; 3 left a playlist; 4 is gone from its Site, as
        # both copies of 5 and 6 are.
        rows = ((1, "a", True, False), (2, "a", False, False), (3, "b", True, True), (4, "c", True, False),
                (5, "d", True, False), (6, "d", True, False))
        for episode_id, video, removed, from_list in rows:
            connection.execute(text(
                "INSERT INTO media_items (id, uuid, type, source_key, removed_from_source) "
                "VALUES (:id, 'e-' || :id, 'episode', 'ytdlp', :removed)"
            ), {"id": episode_id, "removed": removed})
            connection.execute(text(
                "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, slug, "
                "publish_status, sharing_url, source_slug, from_link_season) VALUES (:id, 1, :season, :id, 'ep.' || :id, "
                "'e' || :id, 'published_final', 'https://example.test', :video, :from_list)"
            ), {"id": episode_id, "video": video, "from_list": from_list, "season": 1 + episode_id % 2})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        found = connection.execute(text(
            "SELECT e.id, m.removed_from_source, e.left_collection FROM media_items_episode e "
            "JOIN media_items m ON m.id = e.id ORDER BY e.id"
        )).all()
    assert [(row.id, bool(row.removed_from_source), bool(row.left_collection)) for row in found] == [
        (1, False, True), (2, False, False), (3, False, True), (4, True, False), (5, True, False), (6, True, False),
    ]


def test_collections_listed_before_remember_that_their_first_search_finished(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_1_0_0_REVISION)
    with engine.begin() as connection:
        # 1 has episodes; 2 has a first index that succeeded; 3 has none yet, its first index failed.
        for collection_id in (1, 2, 3):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
                "author_name, author_slug, source_key, episode_order) VALUES (:id, :slug, :slug, 'Show', "
                "'https://example.test/' || :slug, 'free', 'series', 'numbered', 'Host', 'host', 'ytdlp', 'newest_first')"
            ), {"id": collection_id, "slug": f"c{collection_id}"})
        connection.execute(text(
            "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
            "VALUES (1, 1, 1, 's1', 'One', 'normal', 1)"
        ))
        connection.execute(text("INSERT INTO media_items (id, uuid, type, source_key) VALUES (10, 'e10', 'episode', 'ytdlp')"))
        connection.execute(text(
            "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, slug, "
            "publish_status, sharing_url, source_slug) VALUES (10, 1, 1, 1, 'ep.1', 'e10', 'published_final', "
            "'https://example.test', 'e10')"
        ))
        for operation_id, collection_id, status in (("index-2", 2, "SUCCEEDED"), ("index-3", 3, "FAILED")):
            connection.execute(text(
                "INSERT INTO task_operations (id, kind, source, resource_type, resource_id, title, status) "
                "VALUES (:id, 'collection.index', 'ui', 'collection', :collection, 'Index', :status)"
            ), {"id": operation_id, "collection": collection_id, "status": status})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        indexed = dict(connection.execute(text(
            "SELECT id, first_indexed_at IS NOT NULL FROM collections ORDER BY id"
        )).all())
    assert indexed == {1: 1, 2: 1, 3: 0}


def test_a_migration_that_fails_part_way_on_sqlite_leaves_the_database_as_it_was(migration_database, monkeypatch):
    _database_path, engine = migration_database
    from alembic.operations import Operations

    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_0_10_1_REVISION)
    template = "/downloads/{{ source_number }}.ext"
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO local_media_profiles (id, slug, name, output_template, preferred_format, video_codecs, type) "
            "VALUES (5, 'p', 'P', :template, 'format_1080p', '[]', 'collection')"
        ), {"template": template})

    create_index = Operations.create_index

    def failing(self, index_name, table_name, *args, **kwargs):
        # The container stops, or a later step meets data it did not expect, after the first new table was made.
        if table_name == "attention_states":
            raise RuntimeError("stopped part way")
        return create_index(self, index_name, table_name, *args, **kwargs)

    monkeypatch.setattr(Operations, "create_index", failing)
    with pytest.raises(RuntimeError, match="stopped part way"):
        command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert "attention_states" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT alembic_version_num FROM settings")).scalar_one() == VODLOFT_0_10_1_REVISION
        assert connection.execute(text("SELECT output_template FROM local_media_profiles")).scalar_one() == template

    # So the next start upgrades it as if nothing happened.
    monkeypatch.setattr(Operations, "create_index", create_index)
    command.upgrade(config, HEAD_REVISION)
    with engine.connect() as connection:
        assert "attention_states" in inspect(connection).get_table_names()


def test_the_episode_number_its_site_writes_is_called_site_number(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_1_0_0_REVISION)
    with engine.connect() as connection:
        assert "source_number" in {column["name"] for column in inspect(connection).get_columns("media_items_episode")}

    command.upgrade(config, HEAD_REVISION)
    with engine.connect() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns("media_items_episode")}
    assert "site_number" in columns and "source_number" not in columns

    command.downgrade(config, VODLOFT_1_0_0RC2_REVISION)
    with engine.connect() as connection:
        assert "source_number" in {column["name"] for column in inspect(connection).get_columns("media_items_episode")}


def test_the_debug_tasks_vodloft_no_longer_has_are_forgotten(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_1_0_0RC2_REVISION)
    with engine.begin() as connection:
        for definition_id, key in ((1, "debug_ep_details"), (2, "trigger_task_worker"), (3, "file_watcher")):
            connection.execute(text(
                "INSERT INTO task_definitions (id, key, title, allowed_resource_types, default_max_retries) "
                "VALUES (:id, :key, :key, '[]', 0)"
            ), {"id": definition_id, "key": key})
            connection.execute(text(
                "INSERT INTO task_runs (id, definition_id, resource_type, resource_id, status, attempt_count, max_retries) "
                "VALUES (:id, :id, 'SYSTEM', 0, 'FAILED', 1, 0)"
            ), {"id": definition_id})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT key FROM task_definitions")).scalars().all() == ["file_watcher"]
        assert connection.execute(text("SELECT id FROM task_runs")).scalars().all() == [3]


def test_episodes_on_their_collections_site_get_it_and_the_others_wait_for_their_link(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_1_0_0RC2_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO sites (key, name, domains, position) VALUES ('mytube', 'MyTube', '[\"mytube.example\"]', 9)"
        ))
        # 1 is a channel collection on a Site; 2 a custom collection, which is on no Site of its own.
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, site_key, membership_level, type, "
            "episode_identifier, author_name, author_slug, source_key, episode_order, kind, outside_videos) VALUES "
            "(1, 'uuid-1', 'c', 'C', 'https://mytube.example/@c', 'mytube', 'free', 'series', 'numbered', 'Host', 'host', "
            "'ytdlp', 'oldest_first', 'channel', 'add'), "
            "(2, 'uuid-2', 'mix', 'Mix', NULL, NULL, 'free', 'series', 'numbered', 'Mix', 'mix', 'ytdlp', "
            "'oldest_first', 'custom', 'only')"
        ))
        connection.execute(text(
            "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
            "VALUES (1, 1, 1, 'c-1', 'Videos', 'season', 1), (2, 2, 1, 'mix-1', 'Playlist', 'season', 1)"
        ))
        # 3 is in the channel collection, but came through another Source, so it waits for its link like 2.
        for episode_id, collection_id, source_key in ((1, 1, "ytdlp"), (2, 2, "ytdlp"), (3, 1, "other")):
            connection.execute(text(
                "INSERT INTO media_items (id, uuid, type, source_key) VALUES (:id, 'e-' || :id, 'episode', :source)"
            ), {"id": episode_id, "source": source_key})
            connection.execute(text(
                "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, slug, "
                "publish_status, sharing_url, source_slug) VALUES (:id, :collection, :collection, :id, 'ep.' || :id, "
                "'e' || :id, 'published_final', 'https://mytube.example/v' || :id, 'v' || :id)"
            ), {"id": episode_id, "collection": collection_id})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        found = connection.execute(text("SELECT id, site_key FROM media_items_episode ORDER BY id")).all()
    assert [tuple(row) for row in found] == [(1, "mytube"), (2, None), (3, None)]


def test_stream_profiles_keep_their_settings_for_their_collections_site(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, VODLOFT_1_0_0RC2_REVISION)
    with engine.begin() as connection:
        connection.execute(text("PRAGMA foreign_keys = OFF"))
        connection.execute(text("INSERT OR IGNORE INTO sites (key, name, domains) VALUES ('youtube', 'YouTube', '[]'), ('vimeo', 'Vimeo', '[]')"))
        # A channel on YouTube, and a custom collection whose first link is a Vimeo showcase.
        for collection_id, url, site_key, outside in ((1, "https://www.youtube.com/@c1", "youtube", "add"),
                                                       (2, None, None, "only")):
            connection.execute(text(
                "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, "
                "episode_identifier, author_name, author_slug, source_key, site_key, episode_order, outside_videos) "
                "VALUES (:id, :uuid, :uuid, 'C', :url, 'free', 'series', 'date_based', 'Host', 'host', 'ytdlp', "
                ":site, 'newest_first', :outside)"
            ), {"id": collection_id, "uuid": f"c{collection_id}", "url": url, "site": site_key, "outside": outside})
        for list_id, site_key in ((7, "vimeo"), (8, "youtube")):
            connection.execute(text(
                "INSERT INTO collection_lists (id, collection_id, ref, source_key, url, title, site_key) "
                "VALUES (:id, 2, :url, 'ytdlp', :url, 'List', :site)"
            ), {"id": list_id, "url": f"https://example.com/{list_id}", "site": site_key})
        for profile_id, collection_id, output in ((1, 1, "mp4_hls"), (2, 2, "audio_mp4")):
            connection.execute(text(
                "INSERT INTO stream_profiles (id, type, collection_id, enable_profile, token, use_downloads, "
                "use_source_stream, preferred_format, prefer_exact_match, ep_id_type_list, max_items, "
                "stream_live_episodes, proxy_source_stream, live_episode_handoff_ids) "
                "VALUES (:id, 'rss', :collection, 1, :token, 1, :stream, 'format_720p', 0, '[\"ep\", \"short\"]', 0, "
                "0, 1, '[]')"
            ), {"id": profile_id, "collection": collection_id, "token": f"t{profile_id}", "stream": profile_id == 1})
            connection.execute(text(
                "INSERT INTO stream_profiles_rss (id, feed_url, video_output_mode) VALUES (:id, :token, :output)"
            ), {"id": profile_id, "token": f"t{profile_id}", "output": output})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT stream_profile_id, site_key, use_source_stream, preferred_format, video_output_mode, "
            "ep_id_type_list FROM stream_profile_sites ORDER BY stream_profile_id"
        )).all()
    assert [tuple(row[:5]) for row in rows] == [
        (1, "youtube", 1, "format_720p", "mp4_hls"),
        (2, "vimeo", 0, "format_720p", "audio_mp4"),
    ]
    assert [json.loads(row[5]) for row in rows] == [["ep", "short"], ["ep", "short"]]


def test_npo_start_moves_to_the_yt_dlp_source_with_its_slugs_and_downloads(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, BEFORE_NPO_THROUGH_YTDLP_REVISION)
    with engine.begin() as connection:
        for key, preferred in (("npo", "npo"), ("dailywire", "ytdlp")):
            connection.execute(
                text("UPDATE sites SET preferred_source_key = :preferred WHERE key = :key"), {"key": key, "preferred": preferred},
            )
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, site_key, site_ref, membership_level, type, "
            "episode_identifier, author_name, author_slug, source_key, episode_order, kind, outside_videos) VALUES "
            "(1, 'uuid-1', 'een-huis-vol', 'Een huis vol', 'https://npo.nl/start/serie/een-huis-vol/afleveringen', 'npo', "
            "'een-huis-vol', 'free', 'series', 'seasonal', 'NCRV', 'ncrv', 'npo', 'oldest_first', 'channel', 'add'), "
            "(2, 'uuid-2', 'c', 'C', 'https://www.dailywire.com/show/c', 'dailywire', 'c', 'free', 'series', 'numbered', "
            "'Host', 'host', 'dailywire', 'oldest_first', 'channel', 'add')"
        ))
        connection.execute(text(
            "INSERT INTO seasons (id, collection_id, \"index\", slug, name, season_type, season_number) "
            "VALUES (1, 1, 1, 'seizoen-2', 'Season 2', 'season', 2), (2, 2, 1, 'c-1', 'Season 1', 'season', 1)"
        ))
        for episode_id, collection_id, source_key in ((1, 1, "npo"), (2, 2, "dailywire")):
            connection.execute(text(
                "INSERT INTO media_items (id, uuid, type, source_key) VALUES (:id, 'e-' || :id, 'episode', :source)"
            ), {"id": episode_id, "source": source_key})
            connection.execute(text(
                "INSERT INTO media_items_episode (id, collection_id, season_id, \"index\", episode_identifier, slug, "
                "publish_status, sharing_url, source_slug, site_key) VALUES (:id, :collection, :collection, :id, "
                "'ep.' || :id, 'een-huis-vol_' || :id, 'published_final', 'https://npo.nl/start/afspelen/een-huis-vol_' || :id, "
                "'een-huis-vol_' || :id, (SELECT site_key FROM collections WHERE id = :collection))"
            ), {"id": episode_id, "collection": collection_id})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        collections = connection.execute(text("SELECT id, source_key, slug FROM collections ORDER BY id")).all()
        media = connection.execute(text(
            "SELECT m.id, m.source_key, e.slug FROM media_items m JOIN media_items_episode e ON e.id = m.id ORDER BY m.id"
        )).all()
        preferred = connection.execute(text(
            "SELECT key, preferred_source_key FROM sites WHERE key IN ('npo', 'dailywire') ORDER BY key"
        )).all()
    assert [tuple(row) for row in collections] == [(1, "ytdlp", "een-huis-vol"), (2, "dailywire", "c")]
    # The programmes keep NPO Start's own slugs, which the yt-dlp Source's NPO Start implementation gives them too.
    assert [tuple(row) for row in media] == [(1, "ytdlp", "een-huis-vol_1"), (2, "dailywire", "een-huis-vol_2")]
    assert [tuple(row) for row in preferred] == [("dailywire", "ytdlp"), ("npo", None)]

    command.downgrade(config, BEFORE_NPO_THROUGH_YTDLP_REVISION)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT source_key FROM collections WHERE id = 1")).scalar_one() == "npo"
        assert connection.execute(text("SELECT source_key FROM media_items WHERE id = 1")).scalar_one() == "npo"


def test_stream_profiles_keep_their_one_collection_and_own_title_when_they_get_a_scope(migration_database):
    _database_path, engine = migration_database
    from backend.db.migrations import get_alembic_config

    config = get_alembic_config()
    command.upgrade(config, BEFORE_STREAM_PROFILE_SCOPES_REVISION)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO collections (id, uuid, slug, title, sharing_url, membership_level, type, episode_identifier, "
            "author_name, author_slug, source_key, episode_order, outside_videos) VALUES (1, 'c1', 'c1', 'C', "
            "'https://www.youtube.com/@c1', 'free', 'series', 'date_based', 'Host', 'host', 'ytdlp', 'newest_first', "
            "'add')"
        ))
        for profile_id, title in ((1, "My feed"), (2, None)):
            connection.execute(text(
                "INSERT INTO stream_profiles (id, type, collection_id, enable_profile, token, max_items, "
                "overwrite_collection_title, live_episode_handoff_ids) VALUES (:id, 'rss', 1, 1, :token, 0, :title, '[]')"
            ), {"id": profile_id, "token": f"t{profile_id}", "title": title})
            connection.execute(text(
                "INSERT INTO stream_profiles_rss (id, feed_url) VALUES (:id, :token)"
            ), {"id": profile_id, "token": f"t{profile_id}"})

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT id, scope, collection_id, site_key, title FROM stream_profiles ORDER BY id"
        )).all()
    assert [tuple(row) for row in rows] == [(1, "collection", 1, None, "My feed"), (2, "collection", 1, None, None)]
