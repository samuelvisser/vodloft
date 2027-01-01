"""What Home's Needs attention finds on its own: checks that keep a kind of state what it is.

Each check works out what is true now and makes the open states of its kind match (``sync_states``): it opens what
is new, refreshes what changed and resolves what is over. They are cheap, so the notification worker runs them on
every pass, inside ``write_when_changed``: a pass that finds the same as last time only reads.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db.models import AttentionState, Episode, LocalMediaProfileBase, MediaDownloadBase, Movie, MovieExtra
from backend.services.attention import Found, sync_states
from backend.services.media_access import media_locked
from backend.services.media_download_collection import latest_download_runs
from backend.services.removed_downloads import downloads_awaiting_keep_answer
from backend.services.sign_in_needed import result_sign_in, sign_in_data
from backend.services.sites import episode_site
from backend.types.download_profile_types import MediaDownloadArtifactStatus
from backend.types.happenings import Happening
from task_manager.scheduler.db.TaskDefinition import TaskDefinition
from task_manager.scheduler.db.TaskRun import TaskRun
from task_manager.scheduler.types import TaskStatus

DOWNLOAD_TASKS = ("download_episode", "download_movie")
LOOK_BACK = timedelta(hours=2)
"""How long ago a download may have failed for a check to still find it the first time."""
_BROKEN_FILES = {
    MediaDownloadArtifactStatus.MISSING.value: "Its file is missing",
    MediaDownloadArtifactStatus.CORRUPTED.value: "Its file is damaged",
}


def media_url(media) -> str:
    """The page in VODLoft of an episode, a movie or a movie's extra."""
    if isinstance(media, Episode):
        return f"/collection/{media.collection.slug}/episode/{media.slug}"
    if isinstance(media, Movie):
        return f"/movie/{media.slug}"
    if isinstance(media, MovieExtra):
        return f"/movie/{media.movie.slug}"
    return "/downloads"


def failed_downloads(
    session: Session, now: datetime, *, look_back: timedelta | None = LOOK_BACK, tell: bool = True,
) -> None:
    """A download whose last try failed after its retries, or whose file is missing or damaged, until it is retried,
    downloads, or is deleted. Media the Source keeps for members or subscribers is not a failure.

    It looks only at downloads that failed within ``look_back``, besides the ones already open, because every pass
    runs it; ``look_back=None`` looks at every download that ever failed."""
    open_ids = {
        int(subject.removeprefix("download:")) for subject in session.scalars(select(AttentionState.subject_key).where(
            AttentionState.kind == Happening.DOWNLOAD_FAILED.value, AttentionState.resolved_at.is_(None),
        ))
    }
    failed_lately = set(session.scalars(
        select(TaskRun.resource_id)
        .join(TaskDefinition, TaskDefinition.id == TaskRun.definition_id)
        .where(
            TaskDefinition.key.in_(DOWNLOAD_TASKS), TaskRun.status == TaskStatus.FAILED,
            TaskRun.resource_id.is_not(None),
            *([] if look_back is None else [TaskRun.finished_at >= now - look_back]),
        )
    ))
    broken = set(session.scalars(select(MediaDownloadBase.id).where(
        MediaDownloadBase.artifact_status.in_(tuple(_BROKEN_FILES)),
    )))
    ids = sorted(open_ids | failed_lately | broken)
    runs = latest_download_runs(session, ids)
    found: dict[str, Found] = {}
    for download in session.scalars(select(MediaDownloadBase).where(MediaDownloadBase.id.in_(ids))):
        reason = _BROKEN_FILES.get(download.artifact_status)
        needed = None
        if reason is None:
            run = runs.get(download.id)
            if (
                download.artifact_status == MediaDownloadArtifactStatus.AVAILABLE.value or run is None
                or run.status != TaskStatus.FAILED or download.automatic_retry_suppressed
                or media_locked(download.media)
            ):
                continue
            reason = (run.last_error or "").strip().splitlines()[0][:160] if run.last_error else "It failed"
            needed = result_sign_in(run.result)
        media = download.media
        collection = media.collection if isinstance(media, Episode) else None
        found[f"download:{download.id}"] = Found(
            f"Download failed: {media.title}", reason, media_url(media), collection.id if collection else None,
            {
                "collection": collection.title if collection else None, "episode": media.title,
                **sign_in_data(needed),
            },
            dedupe_key=f"download_failed:{collection.id if collection else media.id}:{reason[:80]}",
        )
    sync_states(session, Happening.DOWNLOAD_FAILED, found, tell=tell, now=now)


def keep_questions(session: Session, now: datetime) -> None:
    """A downloaded episode its Source no longer has, or that left its collection on its own: whether to keep it,
    until someone answers. ``reason`` says which: ``site``, ``list`` (the creator took it out of a playlist), ``copy``
    (a second copy of a video the collection has in another season) or ``collection`` (it no longer belongs in it)."""
    found: dict[str, Found] = {}
    for download in downloads_awaiting_keep_answer(session):
        episode = download.media
        subject = f"episode:{episode.id}"
        if subject in found:
            found[subject].data["profiles"].append(download.local_media_profile.name)
            continue
        collection = episode.collection
        site = episode_site(episode).name
        left = also_in = None
        if episode.removed_from_source and not episode.removed_by_retention:
            reason, body = "site", f"{site} no longer has it."
        elif episode.from_link_season and episode.season:
            # A video the collection had from a playlist, which the creator took out of it.
            left = episode.season.name
            reason, body = "list", f"The creator took it out of {left}."
        elif (copy := _staying_copy(session, episode)) is not None:
            also_in = copy.season.name if copy.season else collection.title
            reason, body = "copy", f"A second copy: the collection keeps this video in {also_in}."
        else:
            reason, body = "collection", "It no longer belongs in the collection."
        found[subject] = Found(
            episode.title, f"{collection.title}. {body}", media_url(episode), collection.id,
            {
                "episodeId": episode.id, "site": site, "reason": reason, "leftList": left, "alsoIn": also_in,
                "profiles": [download.local_media_profile.name],
            },
        )
    sync_states(session, Happening.KEEP_QUESTION, found, now=now)


def _staying_copy(session: Session, episode: Episode) -> Episode | None:
    """The collection's episode of the same video that stays, for one that left it."""
    return session.scalar(select(Episode).where(
        Episode.collection_id == episode.collection_id, Episode.source_slug == episode.source_slug,
        Episode.id != episode.id, Episode.left_collection.is_(False),
    ).order_by(Episode.id).limit(1))


def local_media_profiles(session: Session, now: datetime) -> None:
    """Nothing can download before there is a Local Media Profile."""
    none = not session.scalar(select(func.count()).select_from(LocalMediaProfileBase))
    sync_states(session, Happening.NO_LOCAL_MEDIA_PROFILE, {"profiles": Found(
        "No Local Media Profile", "Create one before downloading episodes or movies.", "/add-local-media-profile",
    )} if none else {}, now=now)


def movie_metadata(session: Session, now: datetime) -> None:
    """A movie whose release date lookup failed, until a lookup succeeds."""
    sync_states(session, Happening.MOVIE_METADATA_FAILED, {
        f"movie:{movie.id}": Found(
            f"{movie.title} metadata", movie.release_date_lookup_error
            or "The TMDB release date lookup failed. Open the movie to try again.", f"/movie/{movie.slug}",
        )
        for movie in session.scalars(select(Movie).where(Movie.release_date_lookup_status == "error"))
    }, now=now)


def creator_suggestions(session: Session, now: datetime) -> None:
    """Collections that could be grouped under their creator."""
    from backend.services.collection_health import sync_creator_suggestions

    sync_creator_suggestions(session)


CHECKS = (failed_downloads, keep_questions, local_media_profiles, movie_metadata, creator_suggestions)
