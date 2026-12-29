from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace


NOW = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)


def test_collection_view_maps_nested_orm_source_through_aliases():
    from backend.api.models.collection import CollectionAPIReadView

    collection = SimpleNamespace(
        id=1,
        uuid="collection-uuid",
        source_key="dailywire",
        slug="collection",
        membership_level="FREE",
        type="podcast",
        episode_identifier="numbered",
        episode_order="newest_first",
        author_slug="host",
        title="Collection",
        description="Description",
        sharing_url="https://example.test/collection",
        author_name="Host",
        author_headshot_path=None,
        background_image_path=None,
        logo_image_path=None,
        thumbnail_landscape_path=None,
        thumbnail_portrait_path=None,
        thumbnail_square_path=None,
        created_at=NOW,
        updated_at=NOW,
        open_count=3,
        meta_items=[],
    )
    source = SimpleNamespace(
        collection=collection,
        episode_count=12,
        years="2025-2026",
    )

    view = CollectionAPIReadView.model_validate(source)

    assert view.id == 1
    assert view.title == "Collection"
    assert view.episode_count == 12
    assert view.years == "2025-2026"
    assert view.open_count == 3


def test_download_profile_view_uses_relationship_aliases():
    from backend.api.models.download_profile_view import DownloadProfileAPIReadView

    profile = SimpleNamespace(
        id=4,
        collection_id=1,
        local_media_profile_id=2,
        enable_profile=True,
        created_at=NOW,
        updated_at=NOW,
        collection=SimpleNamespace(
            title="Collection", slug="collection", type="series", source_key="ytdlp", site_key="youtube",
            episode_identifier="seasonal",
        ),
        local_media_profile=SimpleNamespace(
            name="Audio", preferred_format="audio", output_template="/downloads/{{ collection_title }}/{{ title }}.ext",
        ),
        download_with_countdown=False,
        redownload_final=False,
        delete_older_episodes=True,
        retention_includes_manual=False,
        auto_subtitles="fallback",
        sponsorblock_enabled=False,
        sponsorblock_segments={},
        upgrade_check=False,
        upgrade_after_days=7,
        upgrade_repeat="once",
        upgrade_improvements=["resolution"],
        upgrade_length_minutes=5,
        filters=[SimpleNamespace(
            id=7, action="only", field="published", pattern=None, duration_operator=None, duration_seconds=None,
            episode_types=None, season_slugs=None, include_upcoming=False, days=None, count=25, starting_from=None, until=None,
        )],
    )

    view = DownloadProfileAPIReadView.model_validate(
        SimpleNamespace(profile=profile, storage_size_bytes=2048)
    )

    assert view.collection_title == "Collection"
    assert view.local_media_profile_name == "Audio"
    assert view.local_media_profile_output_template == "/downloads/{{ collection_title }}/{{ title }}.ext"
    assert view.collection_episode_identifier == "seasonal"
    assert view.collection_site_key == "youtube"
    assert view.collection_source_key == "ytdlp"
    assert view.filters[0].count == 25
    assert view.storage_size_bytes == 2048


def test_stream_profile_view_uses_relationship_aliases():
    from backend.api.models.stream_profile import StreamProfileAPIReadView

    profile = SimpleNamespace(
        id=5,
        scope="collection",
        collection_id=1,
        chosen_collection_ids=[1],
        site_key=None,
        effective_title="Collection",
        filters=[],
        enable_profile=True,
        sites=[SimpleNamespace(
            site_key="dailywire", use_downloads=True, use_source_stream=False, preferred_format="format_audio_only",
            prefer_exact_match=False, ep_id_type_list=["ep"], video_output_mode=None, stream_live_episodes=False,
            proxy_source_stream=False,
        )],
        type="rss",
        created_at=NOW,
        updated_at=NOW,
        collection=SimpleNamespace(title="Collection", slug="collection", source_key="dailywire"),
        feed_url="https://example.test/feed",
        title=None,
        max_items=200,
        require_sign_in=False,
        sign_in_username="vodloft",
        sign_in_password="password",
    )

    view = StreamProfileAPIReadView.model_validate(SimpleNamespace(profile=profile, covered_collections=1))

    assert view.collection_slug == "collection"
    assert view.stream_profile_impl.feed_url == "https://example.test/feed"
    assert view.sites[0].site_key == "dailywire"


def test_media_download_view_maps_composed_sources_without_manual_serialization():
    from backend.api.models.media_download import MediaDownloadAPIReadView
    from task_manager.scheduler.types import TaskStatus

    episode = SimpleNamespace(
        slug="episode",
        source_key="dailywire",
        title="Episode",
        episode_identifier="ep.42",
        collection=SimpleNamespace(slug="collection", title="Collection"),
    )
    download = SimpleNamespace(
        id=7,
        type="episode",
        media_item_id=8,
        local_media_profile_id=9,
        file_path="/downloads/episode.mp4",
        thumbnail_path=None,
        artifact_status="available",
        artifact_error=None,
        automatic_retry_suppressed=False,
        downloaded_bytes=123,
        artifact_size_bytes=123,
        format_downloaded="1080p",
        downloaded_at=NOW,
        first_downloaded_at=NOW,
        created_at=NOW,
        updated_at=NOW,
        downloaded_publish_status="published_final",
    )
    source = SimpleNamespace(
        download=download,
        media=episode,
        episode=episode,
        movie=None,
        movie_extra=None,
        collection=episode.collection,
        profile=SimpleNamespace(name="Video", preferred_format="1080p"),
        latest_run=SimpleNamespace(
            status=TaskStatus.SUCCEEDED,
            last_error=None,
            started_at=NOW,
            finished_at=NOW,
        ),
        latest_task_is_redownload=True,
        queue_position=None,
    )

    view = MediaDownloadAPIReadView.model_validate(source)

    assert view.id == 7
    assert view.episode_identifier == "ep.42"
    assert view.collection_title == "Collection"
    assert view.latest_task_status == TaskStatus.SUCCEEDED.value
    assert view.latest_task_is_redownload is True


def test_task_models_follow_relationship_aliases():
    from backend.api.models.tasks import TaskLedgerEntryRead

    run = SimpleNamespace(
        id=10,
        definition=SimpleNamespace(key="worker", title="Worker"),
        resource_type="collection",
        resource_id=3,
        status="RUNNING",
        progress=35,
        wait_state={
            "reason": "request_queue",
            "message": "Waiting for a turn to make a request",
            "until": None,
        },
        message="Done",
        last_error=None,
        meta={"inputs": {"refresh": True}},
        result=None,
        attempt_count=1,
        max_retries=3,
        next_retry_at=None,
        started_at=NOW,
        finished_at=None,
        runtime_ms=None,
        created_at=NOW,
        updated_at=NOW,
    )

    item = TaskLedgerEntryRead.model_validate(run)

    assert item.definition_key == "worker"
    assert item.definition_title == "Worker"
    assert item.progress == 35
    assert item.wait_state is not None
    assert item.wait_state.reason == "request_queue"
    assert item.wait_state.message == "Waiting for a turn to make a request"
    assert item.inputs == {"refresh": True}


def test_a_download_its_site_refused_for_lack_of_a_sign_in_names_the_site():
    from backend.api.endpoints.media_downloads.service import _MediaDownloadViewSource
    from backend.api.models.media_download import SignInNeededAPIRead
    from task_manager.scheduler.types import TaskStatus

    def view(status, result):
        run = SimpleNamespace(status=status, result=result)
        return _MediaDownloadViewSource(download=SimpleNamespace(), media=None, latest_run=run, queue_position=None)

    needed = {"site_key": "reddit", "site_name": "Reddit", "message": "Reddit only shows this video to someone who is signed in"}
    found = view(TaskStatus.FAILED, {"summary": needed["message"], "data": {"sign_in": needed}}).sign_in
    assert SignInNeededAPIRead.model_validate(found).model_dump(by_alias=True) == {"siteKey": "reddit", "siteName": "Reddit"}
    # Any other failure, or an attempt that did not fail, names no Site.
    assert view(TaskStatus.FAILED, {"summary": "HTTP Error 404", "data": {}}).sign_in is None
    assert view(TaskStatus.FAILED, None).sign_in is None
    assert view(TaskStatus.SUCCEEDED, {"summary": "ok", "data": {"sign_in": needed}}).sign_in is None
