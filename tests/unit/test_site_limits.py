"""Site limits: what a limited user may look up, search, add and quick download."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.security.access import TEMPLATES, Access, LinkNotAllowed
from backend.types.site_rules import SiteRules
from sources import ANY_DOMAIN, Feature, LinkKind, ResolvedLink, SearchResults, Site, Source, registry
from sources.contract import link_host, on_domain

YOUTUBE = Site("youtube", "YouTube", ("youtube.com", "youtu.be"), searchable=True)


class FakeYtdlp(Source):
    """Any site, as yt-dlp; ``/redirect`` links resolve to another site."""

    id = "fake_ytdlp"
    name = "Fake yt-dlp"
    domains = (ANY_DOMAIN,)
    features = frozenset({Feature.SEARCH})
    search_sites = (YOUTUBE,)

    def site_of(self, site_key):
        return YOUTUBE if site_key == YOUTUBE.key else None

    def site_for(self, url):
        return YOUTUBE if any(on_domain(link_host(url), domain) for domain in YOUTUBE.domains) else None

    def resolve(self, url, plan=None):
        if url.endswith("/redirect"):
            return ResolvedLink(kind=LinkKind.VIDEO, slug="away", url="https://vimeo.com/123", title="Away")
        if "youtu.be/" in url:
            return ResolvedLink(
                kind=LinkKind.VIDEO, slug="short", url="https://www.youtube.com/watch?v=short", title="Short",
            )
        return ResolvedLink(kind=LinkKind.VIDEO, slug="v", url=url, title="Video")

    def search(self, site, query):
        return SearchResults(results=[
            ResolvedLink(kind=LinkKind.VIDEO, slug="a", url="https://www.youtube.com/watch?v=a", title="A"),
            ResolvedLink(kind=LinkKind.VIDEO, slug="b", url="https://vimeo.com/b", title="B"),
        ])


class FakeMembers(Source):
    id = "fake_members"
    name = "Fake Members"
    domains = ("members.example",)
    features = frozenset({Feature.MEMBERSHIP_LEVELS})
    sites = (Site("members", "Members Site", ("members.example",)),)

    def resolve(self, url, plan=None):
        return ResolvedLink(kind=LinkKind.EPISODE, slug="ep", url=url, title="Episode")


@pytest.fixture
def fake_sources(monkeypatch):
    sources = {key: source for key, source in registry._sources.items() if ANY_DOMAIN not in source.domains}
    monkeypatch.setattr(registry, "_sources", sources)
    return registry.register(FakeYtdlp()), registry.register(FakeMembers())


@pytest.fixture
def session():
    from backend.db.core import Base
    import backend.db.models  # noqa: F401  (registers every table)

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()
    engine.dispose()


def _user(sites: dict[str, bool] | None, other_sites: bool = False, *, members_only: bool = False) -> Access:
    template = TEMPLATES["downloader"]
    return Access.for_user(
        user_id=7, username="tim", levels=template.levels,
        site_rules=None if sites is None else SiteRules.of(sites, other_sites),
        members_only=members_only, delete_files=False, must_change_password=False,
        template_key="downloader", session_version=1,
    )


YOUTUBE_ONLY = {"youtube": True}


def test_a_site_counts_on_each_of_its_domains(fake_sources):
    access = _user(YOUTUBE_ONLY)
    assert access.allows_link("fake_ytdlp", "https://www.youtube.com/watch?v=x")
    assert access.allows_link("fake_ytdlp", "https://m.youtube.com/watch?v=x")
    assert access.allows_link("fake_ytdlp", "https://youtu.be/x")
    assert not access.allows_link("fake_ytdlp", "https://notyoutube.com/x")
    assert not access.allows_link("fake_ytdlp", "https://vimeo.com/1")
    assert not access.allows_link("fake_members", "https://members.example/ep")


def test_a_site_is_the_same_whichever_source_fetches_it(fake_sources):
    access = _user({"members": True})
    assert access.allows_link("fake_members", "https://members.example/ep")
    assert access.allows_link("fake_ytdlp", "https://members.example/ep")
    assert not access.allows_link("fake_ytdlp", "https://www.youtube.com/watch?v=x")


def test_other_sites_cover_every_site_without_a_switch(fake_sources):
    access = _user({"youtube": False}, other_sites=True)
    assert access.allows_link("fake_ytdlp", "https://vimeo.com/1")
    assert access.allows_link("fake_members", "https://members.example/ep")
    assert not access.allows_link("fake_ytdlp", "https://www.youtube.com/watch?v=x")
    # Something on no Site, such as a collection of the user's own lists, is not limited by Site.
    assert access.allows_site(None)


def test_everyone_without_limits_may_use_every_link(fake_sources):
    assert Access.full().allows_link("fake_ytdlp", "https://vimeo.com/1")
    assert _user(None).allows_link("fake_ytdlp", "https://vimeo.com/1")


def _resolve(session, access, url, source_key=None):
    from backend.api.endpoints.sources.service import link_question, resolve_link

    return resolve_link(session, access, link_question(session, access, url, source_key))


def test_a_youtube_only_user_may_look_up_youtube_and_short_links(fake_sources, session):
    access = _user(YOUTUBE_ONLY)
    assert _resolve(session, access, "https://www.youtube.com/watch?v=x").source.id == "fake_ytdlp"
    resolved = _resolve(session, access, "youtu.be/short")
    assert resolved.url == "https://www.youtube.com/watch?v=short"
    assert (resolved.site_key, resolved.site_name) == ("youtube", "YouTube")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://vimeo.com/1", "may not use vimeo.com"),
        ("https://members.example/ep", "may not use Members Site"),
        # The pasted link is allowed, but it resolves to another site.
        ("https://www.youtube.com/redirect", "may not use vimeo.com"),
    ],
)
def test_a_youtube_only_user_is_refused_other_links_with_the_reason(fake_sources, session, url, expected):
    with pytest.raises(LinkNotAllowed) as refused:
        _resolve(session, _user(YOUTUBE_ONLY), url)
    assert expected in str(refused.value)
    assert "You may use YouTube." in str(refused.value)


def test_what_a_user_may_use_names_other_sites(fake_sources):
    assert _user({"youtube": True, "members": True}, other_sites=True).what_you_may_use() == (
        "You may use Members Site, YouTube and other sites."
    )
    assert _user({}).what_you_may_use() == "Your account may not use any site."


def test_other_candidate_sources_are_still_offered_on_an_allowed_site(fake_sources, session):
    full = _resolve(session, Access.full(), "https://members.example/ep")
    assert [candidate.id for candidate in full.candidates] == ["fake_members", "fake_ytdlp"]
    limited = _resolve(session, _user({"members": True}), "https://members.example/ep")
    assert [candidate.id for candidate in limited.candidates] == ["fake_members", "fake_ytdlp"]


def test_search_leaves_out_results_on_other_sites(fake_sources):
    from backend.api.endpoints.sources.service import search_source

    ytdlp, members = fake_sources
    assert [r.slug for r in search_source(Access.full(), ytdlp, "youtube", "x").results] == ["a", "b"]
    assert [r.slug for r in search_source(_user(YOUTUBE_ONLY), ytdlp, "youtube", "x").results] == ["a"]
    with pytest.raises(LinkNotAllowed):
        search_source(_user({"members": True}), ytdlp, "youtube", "x")


def test_adding_media_checks_the_link(fake_sources):
    access = _user(YOUTUBE_ONLY)
    access.check_link_at("fake_ytdlp", "https://www.youtube.com/@channel")
    with pytest.raises(LinkNotAllowed):
        access.check_link_at("fake_ytdlp", "https://vimeo.com/channel")
    # Without a link, the one Site a Source is made for is checked.
    with pytest.raises(LinkNotAllowed):
        access.check_link_at("fake_members", None)
    # An unknown Source is for the create route itself to refuse.
    access.check_link_at("no_such_source", "https://example.com")


def test_administrators_ignore_site_limits():
    admin = Access.for_user(
        user_id=1, username="admin", levels=TEMPLATES["administrator"].levels,
        site_rules=SiteRules.of({"members": True}, False), members_only=False,
        delete_files=False, must_change_password=False, template_key="administrator", session_version=1,
    )
    assert admin.site_rules is None
    assert admin.members_only


# Members-only media ----------------------------------------------------------


class _Tracker:
    def preparing(self, _step):
        pass

    def ensure_active(self):
        pass

    def is_canceled(self):
        return False


def _members_request(kind: LinkKind, members_only: bool):
    from backend.services.quick_downloads import QuickDownloadRequest

    return QuickDownloadRequest(
        id="q1", source_key="fake_members", kind=kind, slug="ep", url="https://members.example/ep",
        title="Episode", members_only=members_only,
    )


def test_users_without_the_switch_only_get_what_a_free_account_gets(fake_sources, monkeypatch):
    from downloader import AccessRequiredError
    from backend.services import quick_downloads

    _, members = fake_sources
    asked: list[bool] = []

    def episode_media(*, slug, members_only, interactive=False):
        asked.append(members_only)
        return SimpleNamespace(video_url=None, audio_url=None, drm_protected=False)

    monkeypatch.setattr(members, "episode_media", episode_media)
    monkeypatch.setattr(quick_downloads, "get_settings", lambda: SimpleNamespace(download_settings=SimpleNamespace()))
    rules = quick_downloads.QuickRules()
    with pytest.raises(AccessRequiredError, match="may not use members-only Fake Members media"):
        quick_downloads._resolve_source(members, _members_request(LinkKind.EPISODE, False), _Tracker(), rules)
    assert asked == [False]
    with pytest.raises(AccessRequiredError):
        quick_downloads._resolve_source(members, _members_request(LinkKind.MOVIE, False), _Tracker(), rules)

    asked.clear()
    with pytest.raises(Exception):
        quick_downloads._resolve_source(members, _members_request(LinkKind.EPISODE, True), _Tracker(), rules)
    assert asked == [False, True]


def test_quick_download_requests_carry_the_switch():
    from backend.services.quick_downloads import QuickDownloadRequest

    request = _members_request(LinkKind.EPISODE, False)
    assert QuickDownloadRequest.from_task_input(request.task_input()).members_only is False



def _real_ytdlp(monkeypatch, resolve):
    """The real yt-dlp Source and its Site contracts, answering lookups with ``resolve``."""
    from contextlib import nullcontext

    from backend.api.endpoints.sources import service
    from sources.ytdlp.source import YtDlpSource

    monkeypatch.setattr(YtDlpSource, "resolve", resolve)
    monkeypatch.setattr(service, "ytdlp_call_options", lambda source: nullcontext())


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # yt-dlp reads single X posts, never an account's posts.
        ("https://x.com/SomeShow", "VODLoft can add single X posts with a video, but not X accounts."),
        ("https://www.facebook.com/SomePage", "but not Facebook pages."),
        ("https://vimeo.com/nothing", "Check that the link is complete."),
    ],
)
def test_a_link_that_finds_nothing_says_what_its_site_can_add(session, monkeypatch, url, expected):
    from backend.api.endpoints.sources.service import LinkNotRecognisedError

    _real_ytdlp(monkeypatch, lambda self, url, plan=None: None)
    with pytest.raises(LinkNotRecognisedError) as refused:
        _resolve(session, Access.full(), url)
    assert str(refused.value).startswith("VODLoft finds no video, channel or playlist at this link. ")
    assert str(refused.value).endswith(expected)


def _failing_lookup(self, url, plan=None):
    raise RuntimeError("[instagram:user] someone: Unable to extract data")


@pytest.mark.parametrize(
    ("url", "starts"),
    [
        # yt-dlp's reader of Instagram accounts is broken: what Instagram lets VODLoft add comes first.
        ("https://www.instagram.com/someone/", "VODLoft can add single Instagram posts and reels, but not Instagram accounts. "),
        ("https://vimeo.com/broken", ""),
    ],
)
def test_a_failed_lookup_says_first_what_its_site_can_add(session, monkeypatch, url, starts):
    from backend.services.source_requests import SourceRequestError

    _real_ytdlp(monkeypatch, _failing_lookup)
    with pytest.raises(SourceRequestError) as failed:
        _resolve(session, Access.full(), url)
    assert str(failed.value) == f"{starts}yt-dlp could not look up this link: [instagram:user] someone: Unable to extract data"
