from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.api.models.source import (
    DownloadOptionsAPIRead, DownloadProfileDefaultsAPIRead, SiteOptionsAPIRead, UpgradeChecksAPIRead,
    ApiKeyNoteAPIRead, ApiStatusAPIRead, LinkFirstLookAPIRead, ProgramStatusAPIRead, SourceProblemAPIRead, ResolvedLinkAPIRead, ResolvedLinkPreviewAPIRead, SearchResultsAPIRead, CollectionDetailsAPIRead,
    SourceAPIRead, SourceSiteAPIRead,
)
from backend.db.models import Collection, CreatorAccount, Episode, MediaItemBase, Settings, Site as SiteRecord
from backend.security.access import Access
from backend.types.collection_types import CollectionType
from backend.services.collections import set_kind
from backend.services.creators import takes_creators
from backend.services.link_seasons import seasons_plan
from backend.services.media_access import access_locked, link_access
from backend.services.local_media_profile_sites import known_site_keys
from backend.services.sites import collection_kind, preferred_sources, site_record
from backend.services.site_settings import download_profile_defaults, offered_settings, profile_seasons
from config.settings.site_settings import SiteSettingGroup
from backend.services.sign_in_needed import sign_in_needed
from backend.services.source_requests import SourceRequestError, asking_source
from config.network import is_no_internet_error
from progress_plan import PlanTracker, StageSpec
from backend.services.users import settings_row
from backend.services.check_frequency import joins_regular_checks, quick_check_plan
from backend.utils.helpers import slugify
from backend.services.source_options import ytdlp_call_options
from sources import (
    FREE_LEVEL, HIGHEST_LEVEL, MembershipLevel, Feature, LinkKind, QuickCheckCollection, ResolvedLink, Site, Source, UnknownSourceError, all_sources, get_source, named_sites, names_a_podcast, site_for, source_site, sources_for,
)


logger = logging.getLogger(__name__)

_HIGHEST = MembershipLevel(HIGHEST_LEVEL, "Highest allowed", "Whatever the membership you are signed in with allows")


class LinkNotRecognisedError(LookupError):
    pass


def site_options_read(site: Site, source: Source) -> SiteOptionsAPIRead:
    """What a Site offers its collections beyond the usual choices of the Source that reads them."""
    return SiteOptionsAPIRead(
        settings=offered_settings(site, SiteSettingGroup.DOWNLOAD_PROFILE),
        profile_defaults=DownloadProfileDefaultsAPIRead.model_validate(download_profile_defaults(site)),
        profile_seasons=profile_seasons(site, source),
        upgrade_checks=UpgradeChecksAPIRead.model_validate(site.upgrade_checks), site_key=site.key, site_name=site.name,
        stream_methods=site.stream_methods,
        stream_video_heights=site.stream_video_heights, stream_file_height=site.stream_file_height,
        stream_proxy_choice=site.stream_proxy_choice,
        video_output_help=site.video_output_help,
        downloads=DownloadOptionsAPIRead.model_validate(site.downloads),
    )


def list_sources(s: Session) -> list[SourceAPIRead]:
    """Every Source, with which of the Sites it searches are added to VODLoft, and which it can search now."""
    added = set(s.scalars(select(SiteRecord.key)))
    return [
        SourceAPIRead.model_validate(source, context={
            "added_sites": added,
            "ready_sites": {site.key for site in source.search_sites if source.search_ready(site)},
        })
        for source in all_sources()
    ]


def sources_in_use(s: Session) -> list[str]:
    """The ids of the Sources the Library has collections, creators, movies or videos from."""
    return sorted(s.scalars(
        select(Collection.source_key)
        .union(select(CreatorAccount.source_key), select(MediaItemBase.source_key))
    ).all())


class SourceFeatureMissingError(LookupError):
    pass


def source_with(source_id: str, feature: Feature) -> Source:
    try:
        source = get_source(source_id)
    except UnknownSourceError as exc:
        raise SourceFeatureMissingError(str(exc)) from exc
    if not source.has(feature):
        raise SourceFeatureMissingError(f"{source.name} does not support this")
    return source


def lookup_show_details(access: Access, source: Source, url: str) -> CollectionDetailsAPIRead:
    """Look up a collection to add, shaped like the fields of a new collection."""
    access.check_link(source, url)
    with asking_source(f"{source.name} could not look up this collection"), ytdlp_call_options(source):
        details = source.collection_details(url)
    try:
        music = source.music_reason(url, details)
    except Exception as exc:  # A guess: a failed look leaves the type to the name.
        if is_no_internet_error(exc):
            raise
        logger.info("Could not tell whether %s is music: %s", url, exc)
        music = None
    author = details.author_name or details.title
    site = source_site(details.url, source.id)
    levels = (_HIGHEST, *source.membership_levels) if source.has(Feature.MEMBERSHIP_LEVELS) else ()
    probable = CollectionType(details.probable_type) if details.probable_type else (
        CollectionType.PODCAST if names_a_podcast(details.title) else CollectionType.SERIES
    )
    return CollectionDetailsAPIRead(
        source_key=source.id,
        slug=details.slug,
        title=details.title,
        description=details.description,
        sharing_url=details.url,
        author_name=author,
        author_slug=slugify(author) or details.slug,
        thumbnail_landscape_path=details.image_url,
        author_headshot_path=details.author_image_url,
        probable_collection_type=CollectionType.MUSIC if music else probable,
        music_reason=music,
        seasons=details.seasons,
        audio_only=site.audio_only,
        show_numbers=site.show_numbers,
        list_order=site.list_order,
        playlist=source.is_list(details.url),
        membership_level=(details.membership_level or FREE_LEVEL) if levels else FREE_LEVEL,
        membership_levels=levels,
        kind=collection_kind(details.url, source.id),
        list_type=details.list_type,
        seasons_plans={type_.value: _seasons_plan(source, details.url, type_) for type_ in CollectionType},
    )


def _seasons_plan(source: Source, url: str, type_: CollectionType) -> str:
    """What the collection's seasons will be once it is added as the type, as adding it sets it up."""
    collection = Collection(sharing_url=url, source_key=source.id, type=type_.value)
    set_kind(collection)
    return seasons_plan(collection)


def search_source(access: Access, source: Source, site_key: str, query: str) -> SearchResultsAPIRead:
    """Search one of a Source's search Sites, leaving out results on Sites the user may not use."""
    site = next((site for site in source.search_sites if site.key == site_key), None)
    if site is None:
        raise SourceFeatureMissingError(f"{source.name} cannot search {site_key}")
    access.check_site(site.key)
    with asking_source(f"{site.name} could not be searched"):
        answer = source.search(site, query)
    results = SearchResultsAPIRead.model_validate(answer)
    return results.model_copy(update={
        "results": [
            result.model_copy(update={
                "access_label": _access_label(source, result.url, result.access),
            })
            for result in results.results if access.allows_link(source.id, result.url)
        ],
    })


def _access_label(source: Source, url: str, key: str | None) -> str | None:
    found = link_access(source.id, url, key)
    return found.label if found is not None else None


def get_program_status(source: Source) -> ProgramStatusAPIRead:
    return ProgramStatusAPIRead.model_validate(source.program_status())


def update_source_program(source: Source) -> ProgramStatusAPIRead:
    with asking_source(f"Could not update {source.name}"):
        status = source.update_program()
    return ProgramStatusAPIRead.model_validate(status)


def list_source_problems() -> list[SourceProblemAPIRead]:
    return [
        SourceProblemAPIRead(source_key=source.id, source_name=source.name, **vars(problem))
        for source in all_sources()
        for problem in source.problems()
    ]


def get_api_status(s: Session, source: Source) -> ApiStatusAPIRead:
    """The Source's API status, given the collections it checks so it can say what checking them costs."""
    counts = dict(
        s.query(Episode.collection_id, func.count(Episode.id))
        .join(Collection, Collection.id == Episode.collection_id)
        .filter(Collection.source_key == source.id)
        .group_by(Episode.collection_id)
        .all()
    )
    collections = s.scalars(
        select(Collection).where(Collection.source_key == source.id, Collection.sharing_url.is_not(None))
    ).all()
    plans = [
        quick_check_plan(collection, counts.get(collection.id, 0))
        for collection in collections if joins_regular_checks(collection)
    ]
    return ApiStatusAPIRead.model_validate(source.api_status(plans))


API_KEY_NOTE_PAUSE = timedelta(days=7)
"""How long Remind me later puts off the note that asks for an API key."""


def api_key_notes(s: Session) -> list[ApiKeyNoteAPIRead]:
    """The Sources whose API key would speed up collections or creators in the Library while they have none, unless
    the user put the note off or turned it off."""
    settings = s.scalars(select(Settings).order_by(Settings.id).limit(1)).first()
    if settings is not None and (
        settings.api_key_note_off
        or (settings.api_key_note_after is not None and settings.api_key_note_after > datetime.now(timezone.utc))
    ):
        return []
    notes = []
    for source in all_sources():
        if not source.has(Feature.API_KEY):
            continue
        links = s.scalars(
            select(Collection.sharing_url).where(Collection.source_key == source.id, Collection.sharing_url.is_not(None))
            .union(select(CreatorAccount.url).where(CreatorAccount.source_key == source.id, CreatorAccount.url.is_not(None)))
        ).all()
        status = source.api_status([QuickCheckCollection(link) for link in links])
        site = next((site for link in links if (site := source.site_for(link)) is not None and site.takes_api_key), None)
        if status.key_hint is None and status.collection_count and site is not None:
            notes.append(ApiKeyNoteAPIRead(source_key=source.id, site_name=site.name))
    return notes


def put_off_api_key_note(s: Session, action: str) -> None:
    """Put the note that asks for an API key off for a while, or turn it off."""
    settings = settings_row(s)
    if action == "never":
        settings.api_key_note_off = True
    else:
        settings.api_key_note_after = datetime.now(timezone.utc) + API_KEY_NOTE_PAUSE


def _collection_of_local_episode(s: Session, source: Source, episode_slug: str) -> Collection | None:
    episode = (
        s.query(Episode)
        .filter(Episode.source_key == source.id, Episode.slug == episode_slug)
        .one_or_none()
    )
    return episode.collection if episode is not None else None


def _to_read(s: Session, source: Source, link: ResolvedLink, candidates: list[Source]) -> ResolvedLinkAPIRead:
    collection_slug, collection_url = link.collection_slug, link.collection_url
    if link.kind is LinkKind.EPISODE and collection_slug is None:
        local_collection = _collection_of_local_episode(s, source, link.slug)
        if local_collection is not None:
            collection_slug, collection_url = local_collection.slug, local_collection.sharing_url
    found = link_access(source.id, link.url, link.access)
    kind = collection_kind(link.url, source.id) if link.kind is LinkKind.COLLECTION else None
    site = source_site(link.url, source.id) if kind is not None else None
    on_site = site_for(link.url, source.id)
    return ResolvedLinkAPIRead(
        source=SourceAPIRead.model_validate(source),
        kind=link.kind,
        slug=link.slug,
        url=link.url,
        collection_slug=collection_slug,
        collection_url=collection_url,
        site=link.site,
        site_key=on_site.key,
        site_name=on_site.name,
        drm_protected=link.drm_protected,
        live=link.live,
        access=link.access,
        access_label=found.label if found is not None else None,
        access_description=found.description if found is not None else None,
        access_locked=access_locked(source.id, link.access, None),
        preview=ResolvedLinkPreviewAPIRead.model_validate(link),
        collection_kind=kind,
        creator_names=site.creator_names if site is not None and takes_creators(source.id, site) else None,
        candidates=[SourceAPIRead.model_validate(candidate) for candidate in candidates],
    )


@dataclass(frozen=True)
class LinkQuestion:
    """A link and the Sources to ask about it, preferred first, as the user may use them."""
    url: str
    asked: list[Source]
    allowed: list[Source]
    """Every Source the user may look the link up with, which the UI offers to try instead."""
    one_source: bool
    """Only the Source the user picked is asked."""


def link_question(s: Session, access: Access, url: str, source_key: str | None = None) -> LinkQuestion:
    """Which Sources to ask about a link: each that claims it, preferred first, or only ``source_key``.

    Only Sources of Sites the user may use are asked; the link the Source resolves to is checked too, by
    ``resolve_link``, so a link cannot redirect them somewhere else.
    """
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    candidates = sources_for(url, preferred_sources(s))
    allowed = [source for source in candidates if access.allows_link(source.id, url)]
    if source_key is not None:
        asked = [source for source in candidates if source.id == source_key]
        if not asked:
            raise LinkNotRecognisedError(f"Source '{source_key}' does not handle links on this site")
        access.check_link(asked[0], url)
    else:
        if candidates and not allowed:
            # Say which Site the user may not use.
            access.check_link(candidates[0], url)
        if not allowed:
            raise LinkNotRecognisedError("No Source recognises this link")
        asked = allowed
    return LinkQuestion(url, asked, allowed, source_key is not None)


def link_preview(question: LinkQuestion) -> LinkFirstLookAPIRead | None:
    """A first look at the link from the first Source asked, such as YouTube's title and thumbnail in well under a
    second, to show while the full lookup runs, and what the link is when the Source can tell from the link alone. None
    when that Source has no faster way, or it failed: the full lookup reports problems."""
    source = question.asked[0]
    try:
        preview = source.preview(question.url)
    except Exception:  # noqa: BLE001 - a preview is a nicety.
        logger.debug("No quick preview from %s for %s", source.id, question.url, exc_info=True)
        return None
    if preview is None:
        return None
    return LinkFirstLookAPIRead.model_validate(SimpleNamespace(**vars(preview), source=source))


def resolve_link(s: Session, access: Access, question: LinkQuestion, plan: PlanTracker | None = None) -> ResolvedLinkAPIRead:
    """Ask each Source of the question in turn until one recognises the link. Each Source reports what it asks its
    Site as steps of ``plan``."""
    plan = plan or PlanTracker()
    # The Sources were found from the link before any was asked; the plan starts with that done.
    plan.add(StageSpec(id="find_service", code="find_service", label="Finding the service the link comes from"))
    plan.complete("find_service")
    found = _first_resolved(access, question, plan)
    if found is not None:
        source, link = found
        with plan.step("check_library", "Checking what is in your library already"):
            return _to_read(s, source, link, question.allowed)
    if question.one_source:
        raise LinkNotRecognisedError(f"{question.asked[0].name} does not recognise this link")
    note = _links_note(question.url, question.asked[0]) or "Check that the link is complete."
    raise LinkNotRecognisedError(f"VODLoft finds no video, channel or playlist at this link. {note}")


def _links_note(url: str, source: Source) -> str | None:
    """What the link's Site lets VODLoft add, for a Site whose Sources only read some of its links, such as X's posts
    but not its accounts."""
    return source_site(url, source.id).links_note


def _first_resolved(access: Access, question: LinkQuestion, plan: PlanTracker) -> tuple[Source, ResolvedLink] | None:
    """The first Source of the question that resolves the link, with what it found there, as the user may use it."""
    for source in question.asked:
        try:
            with asking_source(f"{source.name} could not look up this link"), ytdlp_call_options(source):
                link = source.resolve(question.url, plan)
        except SourceRequestError as exc:
            # A link only someone signed in may see says so, with the Site to sign in on.
            if (needed := sign_in_needed(source, question.url, exc.__cause__ or exc)) is not None:
                raise needed
            # Such as yt-dlp's broken reader of Instagram accounts: say first what the Site lets VODLoft add.
            if (note := _links_note(question.url, source)) is None:
                raise
            raise SourceRequestError(f"{note} {exc}") from exc
        if link is not None:
            access.check_link(source, link.url)
            return source, link
    return None


_LINK_CHECK_SECONDS = 6 * 3600
"""How long the answer to whether a link looks up is kept. What a link points to seldom changes."""
_FAILED_LINK_CHECK_SECONDS = 600
"""How long a lookup that failed, such as when the Site did not answer, is kept before it is tried again."""
_LINK_CHECK_WORKERS = 2
"""How many links are looked up at once, so a description full of links never floods a Site with lookups."""


class LinkChecks:
    """Whether links look up in Add media, checked in the background a few at a time and kept for a while.

    A check is the lookup Add media does, so a link that is opened afterwards is answered from what the Source kept
    of it. A link being checked is checked once, however many pages ask for it.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kept: dict[tuple[str, tuple[str, ...]], tuple[float, bool]] = {}
        self._running: dict[tuple[str, tuple[str, ...]], Future[bool]] = {}
        self._pool = ThreadPoolExecutor(max_workers=_LINK_CHECK_WORKERS, thread_name_prefix="link-check")

    def check(self, access: Access, question: LinkQuestion) -> Future[bool]:
        """Whether the link of the question looks up with its Sources."""
        key = (question.url, tuple(source.id for source in question.asked))
        now = time.monotonic()
        with self._lock:
            kept = self._kept.get(key)
            if kept is not None and kept[0] > now:
                done: Future[bool] = Future()
                done.set_result(kept[1])
                return done
            running = self._running.get(key)
            if running is None:
                running = self._running[key] = self._pool.submit(self._look_up, key, access, question)
            return running

    def _look_up(self, key: tuple[str, tuple[str, ...]], access: Access, question: LinkQuestion) -> bool:
        keep_for = _LINK_CHECK_SECONDS
        try:
            works = _finds_something(access, question)
        except Exception as exc:  # noqa: BLE001 - a link that cannot be looked up is not linked; Add media reports why.
            logger.debug("Could not check %s: %s", question.url, exc)
            works = False
            keep_for = 0 if is_no_internet_error(exc) else _FAILED_LINK_CHECK_SECONDS
        with self._lock:
            now = time.monotonic()
            self._kept = {kept: value for kept, value in self._kept.items() if value[0] > now}
            if keep_for:
                self._kept[key] = (now + keep_for, works)
            self._running.pop(key, None)
        return works


def _finds_something(access: Access, question: LinkQuestion) -> bool:
    """Whether Add media finds something to add at the link. The quick first look Add media shows, such as YouTube's
    title from oEmbed, already says so where the Source has one, without the full lookup that a Site may count
    against the user, such as YouTube asking to confirm they are not a bot."""
    source = question.asked[0]
    try:
        with ytdlp_call_options(source):
            preview = source.preview(question.url)
    except Exception:  # noqa: BLE001 - the full lookup says what is wrong.
        preview = None
    if preview is not None and preview.title:
        return True
    return _first_resolved(access, question, PlanTracker()) is not None


link_checks = LinkChecks()


def _site_read(site: Site, preferred: dict[str, str]) -> SourceSiteAPIRead:
    candidates = sources_for(f"https://{site.domains[0]}/")
    return SourceSiteAPIRead(
        key=site.key,
        name=site.name,
        domains=list(site.domains),
        source_keys=[source.id for source in candidates],
        default_source_key=candidates[0].id,
        preferred_source_key=preferred.get(site.key),
    )


def list_source_sites(s: Session) -> list[SourceSiteAPIRead]:
    """Every Site a Source is made for that is added to VODLoft, with the Sources that can handle its links."""
    preferred = preferred_sources(s)
    known = known_site_keys(s)
    return [_site_read(site, preferred) for site in named_sites() if site.key in known]


class UnknownSiteError(LookupError):
    pass


def set_site_preference(s: Session, key: str, source_key: str | None) -> SourceSiteAPIRead:
    site = next((site for site in named_sites() if site.key == key), None)
    if site is None:
        raise UnknownSiteError(f"No Source is made for the Site '{key}'")
    if source_key is not None and source_key not in [source.id for source in sources_for(f"https://{site.domains[0]}/")]:
        raise UnknownSiteError(f"Source '{source_key}' does not handle links on {site.name}")
    site_record(s, site).preferred_source_key = source_key
    s.flush()
    return _site_read(site, preferred_sources(s))
