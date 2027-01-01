"""Needs attention: states that open once, tell once, refresh quietly and resolve themselves."""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select

from test_notifications import NOW, _device, db  # noqa: F401


def _states(session, *, open_only=True):
    from backend.db.models import AttentionState

    query = select(AttentionState).order_by(AttentionState.id)
    if open_only:
        query = query.where(AttentionState.resolved_at.is_(None))
    return list(session.scalars(query))


def _told(session, kind):
    from backend.db.models import NotificationEvent

    return list(session.scalars(select(NotificationEvent).where(NotificationEvent.event == kind.value)))


def _access(levels):
    from backend.security.access import Access

    return Access.for_user(
        user_id=7, username="viewer", levels=levels, site_rules=None, members_only=False, delete_files=False,
        must_change_password=False, template_key=None, session_version=0,
    )


def test_an_almost_full_disk_is_one_problem_until_there_is_room_again(db, monkeypatch):
    from config import get_settings
    from backend.services.notifications.checks import disk_check
    from backend.types.happenings import Happening

    monkeypatch.setattr(get_settings().health, "min_free_disk_mb", 1024)
    assert disk_check(db, SimpleNamespace(free_bytes=100 * 1024 ** 2))
    assert disk_check(db, SimpleNamespace(free_bytes=50 * 1024 ** 2))
    (state,) = _states(db)
    assert (state.kind, state.severity, state.title) == ("disk_almost_full", "problem", "The disk is almost full")
    assert "0.0 GB" in state.body
    assert [event.severity for event in _told(db, Happening.DISK_ALMOST_FULL)] == ["problem"]

    assert disk_check(db, SimpleNamespace(free_bytes=2048 * 1024 ** 2))
    assert _states(db) == []
    # Once it has room, there is nothing left to write.
    assert not disk_check(db, SimpleNamespace(free_bytes=2048 * 1024 ** 2))

    disk_check(db, SimpleNamespace(free_bytes=0))
    assert len(_states(db)) == 1 and len(_states(db, open_only=False)) == 2
    assert len(_told(db, Happening.DISK_ALMOST_FULL)) == 2


def test_a_failing_task_stays_a_problem_until_a_run_succeeds(db):
    from task_manager.scheduler.db import TaskDefinition, TaskRun
    from task_manager.scheduler.types import ResourceType, TaskStatus
    from backend.services.notifications.checks import failing_tasks
    from backend.types.happenings import Happening

    definition = TaskDefinition(key="collection_health", title="Collection health")
    db.add(definition)
    db.flush()

    def run(status, minutes):
        at = NOW + timedelta(minutes=minutes)
        db.add(TaskRun(
            definition=definition, resource_type=ResourceType("system"), status=TaskStatus(status),
            started_at=at, finished_at=at, created_at=at, last_error="It broke",
        ))
        db.flush()

    for minute in range(2):
        run("FAILED", minute)
    failing_tasks(db, NOW + timedelta(minutes=5))
    assert _states(db) == []

    run("FAILED", 2)
    failing_tasks(db, NOW + timedelta(minutes=5))
    (state,) = _states(db)
    assert (state.subject_key, state.title, state.url) == ("task:collection_health", "Collection health keeps failing", "/tasks")
    # Long after its last failed run, it still fails: nothing ran fine since.
    failing_tasks(db, NOW + timedelta(days=3))
    assert len(_states(db)) == 1 and len(_told(db, Happening.TASK_FAILING)) == 1

    run("SUCCEEDED", 10)
    failing_tasks(db, NOW + timedelta(minutes=15))
    assert _states(db) == []


def test_home_shows_a_state_only_to_whoever_may_see_it(db):
    from backend.security.access import Access, Area, Level
    from backend.services.attention import open_state, open_states
    from backend.types.happenings import Happening

    open_state(db, Happening.DISK_ALMOST_FULL, "disk", title="The disk is almost full", now=NOW)
    open_state(db, Happening.TASK_FAILING, "task:x", title="X keeps failing", now=NOW + timedelta(minutes=1))

    assert [state.kind for state in open_states(db, Access.full())] == ["task_failing", "disk_almost_full"]
    tasks_only = _access({Area.TASKS: Level.VIEW})
    assert [state.kind for state in open_states(db, tasks_only)] == ["task_failing"]
    assert open_states(db, _access({Area.LIBRARY: Level.VIEW})) == []


def test_an_open_state_tells_the_default_rule_once(db):
    from backend.db.models import NotificationDelivery
    from backend.services.attention import open_state, resolve_state
    from backend.services.notifications.rules import restore_default_rules
    from backend.types.happenings import Happening

    restore_default_rules(db)
    _device(db)
    for _ in range(3):
        open_state(db, Happening.DESTINATION_FAILING, "destination:1", title="Plex keeps failing", now=NOW)
    assert len(list(db.scalars(select(NotificationDelivery)))) == 1
    assert resolve_state(db, Happening.DESTINATION_FAILING, "destination:1")
    assert not resolve_state(db, Happening.DESTINATION_FAILING, "destination:1")


def test_no_local_media_profile_is_a_problem_until_there_is_one(db):
    from backend.db.models import LocalMediaProfileBase
    from backend.services.attention_checks import local_media_profiles

    db.query(LocalMediaProfileBase).delete()
    local_media_profiles(db, NOW)
    (state,) = _states(db)
    assert (state.kind, state.url) == ("no_local_media_profile", "/add-local-media-profile")
    local_media_profiles(db, NOW)
    assert len(_states(db, open_only=False)) == 1


def test_a_failed_movie_lookup_is_a_problem_until_a_lookup_succeeds(db):
    from backend.db.models import Movie
    from backend.services.attention_checks import movie_metadata
    from backend.types.media_types import MediaType

    movie = Movie(
        source_key="ytdlp", uuid="m", type=MediaType.MOVIE.value, slug="a-movie", title="A Movie", duration=100,
        release_date_lookup_status="error", release_date_lookup_error="TMDB did not answer",
    )
    db.add(movie)
    db.flush()
    movie_metadata(db, NOW)
    (state,) = _states(db)
    assert (state.subject_key, state.title, state.body, state.url) == (
        f"movie:{movie.id}", "A Movie metadata", "TMDB did not answer", "/movie/a-movie",
    )
    movie.release_date_lookup_status = "found"
    movie_metadata(db, NOW)
    assert _states(db) == []


def test_a_tip_may_be_put_off_from_home_but_a_problem_may_not(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.endpoints.attention import router
    from backend.services.attention import open_state
    from backend.types.happenings import Happening

    tip = open_state(db, Happening.CREATORS_TO_GROUP, "youtube:UCann", title="Group Ann's collections").id
    problem = open_state(db, Happening.DISK_ALMOST_FULL, "disk", title="The disk is almost full").id
    db.commit()

    app = FastAPI()
    app.include_router(router.router, prefix="/api/v1")
    with TestClient(app) as client:
        assert [item["mayPutOff"] for item in client.get("/api/v1/attention").json()] == [False, True]
        assert client.post(f"/api/v1/attention/{problem}/put-off", json={"until": "dismiss"}).status_code == 409
        assert client.post(f"/api/v1/attention/{tip}/put-off", json={"until": "later"}).status_code == 204
        assert [item["kind"] for item in client.get("/api/v1/attention").json()] == ["disk_almost_full"]



def test_a_source_that_does_not_answer_once_keeps_its_sign_in_alert(db):
    from backend.services.notifications.checks import source_problems
    from backend.types.happenings import Happening

    expired = SimpleNamespace(title="Sign in again", detail="Your sign-in expired.")
    wire = SimpleNamespace(id="dailywire", name="The Daily Wire")
    other = SimpleNamespace(id="ytdlp", name="yt-dlp")

    source_problems(db, [(wire, [expired]), (other, [])])
    (state,) = _states(db)
    # The Daily Wire could not be asked this time: its alert stays open, and nobody is told again.
    source_problems(db, [(wire, None), (other, [])])
    assert [row.id for row in _states(db)] == [state.id]
    source_problems(db, [(wire, [expired]), (other, [])])
    assert [row.id for row in _states(db)] == [state.id]
    assert len(_told(db, Happening.SIGN_IN_NEEDED)) == 1

    # Once it answers without the problem, the alert closes.
    source_problems(db, [(wire, []), (other, None)])
    assert _states(db) == []


def test_a_download_that_needs_a_sign_in_names_the_site_on_home(db):
    from datetime import date

    from task_manager.scheduler.db import TaskDefinition, TaskRun
    from task_manager.scheduler.types import ResourceType, TaskStatus
    from backend.db.models import Movie, VideoLocalMediaProfile
    from backend.db.models.media_download import MovieMediaDownload
    from backend.services.attention_checks import failed_downloads

    profile = VideoLocalMediaProfile(slug="movies", name="Movies", preferred_format="format_1080p",
                                     output_template="/downloads/{{ title }}.ext")
    definition = TaskDefinition(key="download_movie", title="Download movie")
    db.add_all([profile, definition])
    db.flush()
    message = "YouTube only shows this video to someone who is signed in, and VODLoft is not signed in on YouTube."
    results = {
        "signed-in": {"summary": message, "data": {"sign_in": {"site_key": "youtube", "site_name": "YouTube", "message": message}}},
        "broken": {"summary": "HTTP Error 404", "data": {}},
    }
    for slug, result in results.items():
        movie = Movie(source_key="ytdlp", uuid=slug, type="movie", slug=slug, title=slug, release_date=date(2020, 1, 1))
        db.add(movie)
        db.flush()
        download = MovieMediaDownload(type="movie", media_item_id=movie.id, local_media_profile_id=profile.id,
                                      artifact_status="absent", file_path=f"/downloads/{slug}.mp4")
        db.add(download)
        db.flush()
        db.add(TaskRun(
            definition=definition, resource_type=ResourceType.MEDIA_DOWNLOAD, resource_id=download.id,
            status=TaskStatus.FAILED, started_at=NOW, finished_at=NOW, created_at=NOW,
            last_error=result["summary"], result=result,
        ))
    db.flush()

    failed_downloads(db, NOW, look_back=None)
    states = {state.title: state for state in _states(db)}
    assert states["Download failed: signed-in"].data["signIn"] == {"siteKey": "youtube", "siteName": "YouTube"}
    assert states["Download failed: signed-in"].body == message
    assert "signIn" not in states["Download failed: broken"].data
