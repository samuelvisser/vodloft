"""Toasts: how an action someone started ended is an event of theirs, shown once."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path


def _operation(session, *, source: str = "UI", kind: str = "collection.sync", requester: int | None = 7, context=None):
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.types import OperationStatus

    operation = TaskOperation(
        id=f"op-{source}-{kind}", kind=kind, source=source, resource_type="collection", resource_id=3,
        title="Test Show", status=OperationStatus.RUNNING.value, progress=10, message="Working", result=None,
        context=context or {}, error=None, started_at=datetime.now(timezone.utc), finished_at=None,
        requested_by_user_id=requester,
    )
    session.add(operation)
    session.flush()
    return operation


def _events(session):
    from sqlalchemy import select

    from backend.db.models import NotificationEvent

    return list(session.scalars(select(NotificationEvent).order_by(NotificationEvent.id)))


def test_an_action_started_from_vodloft_tells_whoever_started_it_how_it_ended(task_database):
    from task_manager.scheduler.operations import complete_operation

    session = task_database()
    _operation(session)
    complete_operation(session, "op-UI-collection.sync", summary="Synced")
    [event] = _events(session)
    assert (event.event, event.severity, event.user_id) == ("operation_finished", "news", 7)
    assert event.title == "Sync finished for Test Show: 0 new episodes found"
    assert event.data == {"operationId": "op-UI-collection.sync", "kind": "collection.sync", "outcome": "succeeded"}
    assert event.toast_seen_at is None


def test_work_vodloft_or_the_api_started_tells_nobody(task_database):
    from task_manager.scheduler.operations import complete_operation

    session = task_database()
    _operation(session, source="SYSTEM")
    complete_operation(session, "op-SYSTEM-collection.sync", summary="Synced")
    assert _events(session) == []


def test_a_canceled_action_tells_only_when_someone_else_canceled_it(task_database):
    from task_manager.scheduler.operation_control import cancel_operation

    session = task_database()
    _operation(session)
    _operation(session, kind="collection.index")
    session.commit()
    cancel_operation("op-UI-collection.sync")
    cancel_operation("op-UI-collection.index", reason="Canceled after 20 minutes without progress", acknowledge=False)
    session.expire_all()
    [event] = _events(session)
    assert event.event == "operation_finished"
    assert event.data["outcome"] == "canceled"
    assert event.data["operationId"] == "op-UI-collection.index"


def test_a_failed_action_is_a_problem_of_whoever_started_it(task_database):
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.operations import tell_finished
    from task_manager.scheduler.types import OperationStatus

    session = task_database()
    operation = _operation(session)
    operation.status, operation.error = OperationStatus.FAILED.value, "The site refused"
    tell_finished(session, session.get(TaskOperation, operation.id), OperationStatus.RUNNING.value)
    [event] = _events(session)
    assert (event.event, event.severity, event.user_id) == ("operation_failed", "problem", 7)
    assert "The site refused" in event.body or "The site refused" in event.title


def test_quick_downloads_tell_their_owner_themselves(task_database):
    from backend.services.operation_toasts import WORDS

    assert WORDS["quick.download"].tell_success is False


def test_a_person_sees_only_their_own_unseen_recent_toasts(task_database):
    from backend.db.models import NotificationEvent
    from backend.security.access import Access
    from backend.services.notifications import emit
    from backend.services.toasts import mark_toasts_seen, unseen_toasts
    from backend.types.happenings import Happening

    session = task_database()
    long_ago = datetime.now(timezone.utc) - timedelta(days=8)
    mine = emit(session, Happening.OPERATION_FINISHED, title="Mine", user_id=None)
    emit(session, Happening.OPERATION_FINISHED, title="Old", user_id=None, occurred_at=long_ago)
    emit(session, Happening.EPISODE_DOWNLOADED, title="Not a toast", user_id=None)
    everyone = Access.full()
    assert [toast.title for toast in unseen_toasts(session, everyone)] == ["Mine"]
    mark_toasts_seen(session, everyone, [mine.id])
    session.expire_all()
    assert session.get(NotificationEvent, mine.id).toast_seen_at is not None
    assert unseen_toasts(session, everyone) == []


def test_a_file_rename_says_which_files_kept_their_old_name(task_database):
    from task_manager.scheduler.operations import complete_operation

    session = task_database()
    _operation(session, kind="collection.rename_files", context={"collection_title": "Cursed Controls"})
    complete_operation(session, "op-UI-collection.rename_files", summary="Renamed 0 file(s)", data={
        "files_considered": 2, "files_renamed": 0, "files_unchanged": 0, "files_skipped_existing": 2,
    })
    [event] = _events(session)
    assert event.title == (
        "File Rename finished for Cursed Controls: 0 files renamed; 2 files kept their old name, as another file has the "
        "new one"
    )


def test_a_file_rename_that_found_every_name_right_says_so(task_database):
    from backend.services.operation_toasts import outcome_words

    session = task_database()
    operation = _operation(session, kind="collection.rename_files", context={"collection_title": "Cursed Controls"})
    operation.status = "SUCCEEDED"
    operation.result = {"summary": "Files already have the expected names", "data": {"files_considered": 3, "files_unchanged": 3}}
    assert outcome_words(operation) == "The files of Cursed Controls already had the right names"


def test_an_info_refresh_lists_what_it_changed(task_database):
    from task_manager.scheduler.operations import complete_operation

    session = task_database()
    _operation(session, kind="episode.refresh_metadata", context={"episode_title": "Pilot"})
    complete_operation(session, "op-UI-episode.refresh_metadata", summary="Tube: looked up 1, 1 changed", data={
        "failed": 0, "not_looked_up": 0, "changed_title": 1, "changed_duration": 1, "changed_chapters": 1,
        "changes": [
            {"what": "title", "before": "Pilot (live)", "after": "Pilot"},
            {"what": "duration", "before": 8400.4, "after": 8683},
            {"what": "chapters", "before": None, "after": 12},
        ],
        "files_retagged": 2,
    })
    [event] = _events(session)
    changes = ["Title: “Pilot (live)” → “Pilot”", "Length: 2:20:00 → 2:24:43", "Chapters added (12)", "Tags updated in 2 files"]
    assert event.title == "Info refresh completed for Pilot"
    assert event.data["changes"] == changes
    # Where a list cannot be shown, such as in a push, the body tells them.
    assert event.body == "\n".join(f"• {change}" for change in changes)


def test_an_info_refresh_that_changed_nothing_says_so(task_database):
    from task_manager.scheduler.operations import complete_operation

    session = task_database()
    _operation(session, kind="episode.refresh_metadata", context={"episode_title": "Pilot"})
    complete_operation(session, "op-UI-episode.refresh_metadata", summary="Tube: looked up 1, 0 changed", data={
        "failed": 0, "not_looked_up": 0, "changes": [],
    })
    [event] = _events(session)
    assert event.title == "Info refresh completed for Pilot: nothing changed"
    assert "changes" not in event.data and event.body == ""


def test_a_collections_info_refresh_counts_what_it_changed(task_database):
    from backend.services.operation_toasts import outcome_changes, outcome_words

    session = task_database()
    operation = _operation(session, kind="collection.refresh_metadata", context={"collection_title": "Test Show"})
    operation.status, operation.progress_total = "SUCCEEDED", 5
    # What the episodes' refreshes said, added up.
    operation.result = {"summary": "Completed 5 tasks", "data": {
        "completed": 5, "failed": 1, "total": 5, "not_looked_up": 1, "changed_title": 3, "changed_picture": 1,
        "nfos_written": 1,
    }}
    assert outcome_words(operation) == "Info refresh completed for 5 episodes in Test Show"
    assert outcome_changes(operation) == [
        "New title: 3 episodes", "New thumbnail: 1 episode", "Could not be looked up at their Site: 1 episode",
        "NFO written for 1 file",
    ]


def test_a_toast_about_files_vodloft_may_not_change_has_the_access_steps_for_them(task_database):
    from backend.services.download_ownership import RefusedFile, report_unchangeable
    from task_manager.scheduler.operations import complete_operation

    session = task_database()
    _operation(session, kind="collection.delete_downloads")
    # What Home said before, and what this action ran into.
    now = datetime.now(UTC)
    report_unchangeable(session, [
        RefusedFile(Path("/downloads/Refused.mp4"), "1026:100", False, now, 5),
        RefusedFile(Path("/downloads/Earlier.mp4"), "1026:100", False, now - timedelta(days=1), 6),
    ])
    complete_operation(session, "op-UI-collection.delete_downloads", summary="Deleted", data={
        "episode_files": 2, "local_media_profiles": 1, "files_kept": 3, "files_refused": 2, "files_refused_adopted": 1,
    })
    [event] = [event for event in _events(session) if event.event == "operation_finished"]
    assert event.title.endswith(
        "; 1 file could not be deleted. VODLoft has no permission to delete 2 files, 1 of which it adopted"
    )
    assert event.data["fileAccess"]["paths"] == ["/downloads/Refused.mp4"]
    # Who wanted them deleted gets the command for that.
    assert event.data["fileAccess"]["deletes"] == [5]


def _finished(kind: str, status: str, data: dict, *, summary: str = "", error: str | None = None):
    from types import SimpleNamespace

    return SimpleNamespace(
        id="op", kind=kind, title="Test Show", status=status, message=None, error=error, progress_current=1,
        progress_total=1, requested_by_user_id=7, context={}, result={"summary": summary, "data": data},
    )


def test_info_refresh_says_which_files_it_had_no_permission_to_update():
    from backend.services.operation_toasts import outcome_changes, outcome_words

    refused = _finished("collection.refresh_metadata", "SUCCEEDED", {
        "files_retagged": 1, "files_failed": 0, "files_refused": 3, "files_refused_adopted": 2,
    })
    assert outcome_changes(refused) == [
        "Tags updated in 1 file", "VODLoft has no permission to update 3 files, 2 of which it adopted",
    ]
    episode = _finished("episode.refresh_metadata", "SUCCEEDED", {"files_refused": 1, "files_refused_adopted": 1})
    assert outcome_changes(episode) == ["VODLoft has no permission to update 1 file it adopted"]
    assert "nothing changed" not in outcome_words(episode)


def test_a_rename_or_new_numbering_says_which_files_kept_their_old_metadata():
    from backend.services.operation_toasts import outcome_words

    data = {"files_renamed": 2, "files_considered": 2, "files_refused": 1, "files_refused_adopted": 0}
    assert outcome_words(_finished("collection.rename_files", "PARTIAL", data)) == (
        "File Rename finished for Test Show: 2 files renamed. VODLoft has no permission to update 1 file"
    )
    summary = "Numbered 2 episode(s) again. VODLoft has no permission to update 1 file it adopted"
    assert outcome_words(_finished("collection.change_identification", "PARTIAL", {}, summary=summary)).endswith(summary)


def test_a_download_that_needs_a_sign_in_names_the_site_in_its_toast(task_database):
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.operations import tell_finished
    from task_manager.scheduler.types import OperationStatus

    session = task_database()
    operation = _operation(session, kind="media.download")
    message = "YouTube only shows this video to someone who is signed in, and VODLoft is not signed in on YouTube."
    operation.status, operation.error = OperationStatus.FAILED.value, message
    operation.result = {"summary": message, "data": {"sign_in": {"site_key": "youtube", "site_name": "YouTube", "message": message}}}
    tell_finished(session, session.get(TaskOperation, operation.id), OperationStatus.RUNNING.value)
    [event] = _events(session)
    assert event.event == "operation_failed"
    assert event.data["signIn"] == {"siteKey": "youtube", "siteName": "YouTube"}


def test_a_download_that_failed_for_another_reason_has_no_sign_in(task_database):
    from task_manager.scheduler.db import TaskOperation
    from task_manager.scheduler.operations import tell_finished
    from task_manager.scheduler.types import OperationStatus

    session = task_database()
    operation = _operation(session, kind="media.download")
    operation.status, operation.error = OperationStatus.FAILED.value, "HTTP Error 404"
    operation.result = {"summary": "HTTP Error 404", "data": {}}
    tell_finished(session, session.get(TaskOperation, operation.id), OperationStatus.RUNNING.value)
    [event] = _events(session)
    assert "signIn" not in event.data
