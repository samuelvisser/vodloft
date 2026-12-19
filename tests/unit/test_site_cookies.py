"""A cookies file per Site: which file a lookup signs in with, sorting one file into Sites, and the migration."""
from __future__ import annotations

import asyncio
import importlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from conftest import use_database
from sources import SignInKind

YOUTUBE = "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tyoutube"
TWITCH = ".twitch.tv\tTRUE\t/\tTRUE\t0\tauth-token\ttwitch"
GOOGLE = ".google.com\tTRUE\t/\tTRUE\t0\tNID\tgoogle"
NPO = ".npo.nl\tTRUE\t/\tTRUE\t0\tsession\tnpo"


def _file(*lines: str) -> bytes:
    return ("# Netscape HTTP Cookie File\n" + "".join(f"{line}\n" for line in lines)).encode()


@pytest.fixture
def session():
    from backend.db.core import Base
    import backend.db.models  # noqa: F401  (registers every table)

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    use_database(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()
    engine.dispose()


def _site(session, key: str, name: str, *domains: str) -> None:
    from backend.db.models import Site

    session.add(Site(key=key, name=name, domains=list(domains)))
    session.commit()


def _fresh(session) -> None:
    """The Sites a user picked in onboarding."""
    from backend.services.sites import add_picked_sites

    add_picked_sites(session, ("youtube", "twitch", "tiktok", "soundcloud", "dailywire"))
    session.commit()


def _stored(site_key: str) -> list[str] | None:
    from sources import cookies

    path = cookies.site_cookies(site_key)
    return cookies.cookie_lines(path.read_text()) if path is not None else None


def test_yt_dlp_signs_in_with_the_cookies_file_of_the_links_site():
    from sources import cookies
    from sources.ytdlp.sites import cookies_for

    cookies.store_site_cookies("youtube", [YOUTUBE])
    cookies.store_site_cookies("npo", [NPO])
    assert cookies_for("https://www.youtube.com/watch?v=abc") == cookies.site_cookies_path("youtube")
    assert cookies_for("https://www.youtube.com/watch?v=abc", use=False) is None
    assert cookies_for("https://www.twitch.tv/videos/1") is None
    # A Site a Source is made for has its cookies file whichever Source fetches it.
    assert cookies_for("https://npo.nl/start/afspelen/een-huis-vol_2") == cookies.site_cookies_path("npo")


def test_lookups_pass_the_sites_cookies_file_to_yt_dlp(monkeypatch):
    from sources import YtDlpSource, cookies, ytdlp_runner as runner

    cookies.store_site_cookies("twitch", [TWITCH])
    asked = []

    def run_json(*args, cookies=None, **_kwargs):
        asked.append((args[-1], cookies))
        return {"id": "1", "title": "A stream", "webpage_url": args[-1], "extractor_key": "TwitchVod"}

    monkeypatch.setattr(runner, "run_json", run_json)
    YtDlpSource().resolve("https://www.twitch.tv/videos/1")
    assert asked == [("https://www.twitch.tv/videos/1", cookies.site_cookies_path("twitch"))]


def test_a_sites_cookies_file_keeps_only_its_own_cookies(session):
    from backend.services import site_cookies

    _site(session, "twitch", "Twitch", "twitch.tv")
    listing = site_cookies.save_site_cookies(session, "twitch", _file(YOUTUBE, TWITCH))
    assert (listing.has_cookies, listing.cookie_count) == (True, 1)
    assert _stored("twitch") == [TWITCH]
    with pytest.raises(ValueError, match="no cookies for twitch.tv"):
        site_cookies.save_site_cookies(session, "twitch", _file(YOUTUBE))
    with pytest.raises(site_cookies.SiteNotKnownError):
        site_cookies.save_site_cookies(session, "vimeo", _file(TWITCH))
    assert site_cookies.remove_site_cookies(session, "twitch").has_cookies is False
    assert _stored("twitch") is None


def test_a_site_first_seen_through_a_short_link_takes_cookies_of_its_own_domain(session):
    from backend.services import site_cookies

    # YouTube added by a youtu.be link, such as one pasted in onboarding: its cookies are on youtube.com.
    _site(session, "youtube", "YouTube", "youtu.be")
    listing = site_cookies.save_site_cookies(session, "youtube", _file(YOUTUBE))
    assert listing.domains[0] == "youtube.com"
    assert _stored("youtube") == [YOUTUBE]


def test_one_cookies_file_is_sorted_into_the_sites(session):
    from backend.services import site_cookies
    from sources import cookies

    _site(session, "youtube", "YouTube", "youtube.com")
    _site(session, "twitch", "Twitch", "twitch.tv")
    cookies.store_site_cookies("npo", [NPO])
    result = site_cookies.sort_cookies(session, _file(YOUTUBE, TWITCH, GOOGLE))
    assert [(site.name, site.cookie_count) for site in result.sites] == [("Twitch", 1), ("YouTube", 1)]
    assert result.other_domains == ("google.com",)
    assert (_stored("youtube"), _stored("twitch")) == ([YOUTUBE], [TWITCH])
    # A Site without cookies in the file keeps its own file.
    assert _stored("npo") == [NPO]
    with pytest.raises(ValueError, match="Netscape"):
        site_cookies.sort_cookies(session, b"not a cookies file")


def test_a_cookies_file_goes_to_the_sites_its_domains_tell(session):
    from backend.services import site_cookies

    result = site_cookies.add_cookies_file(_file(YOUTUBE, TWITCH, GOOGLE))
    # youtube.com and twitch.tv are their Sites' own domains, so YouTube and Twitch are added for their
    # cookies. google.com tells no Site, so it waits for a link.
    assert sorted(site.name for site in result.sites) == ["Twitch", "YouTube"]
    assert result.other_domains == ("google.com",)


def test_a_site_is_added_by_its_address_or_a_link(session):
    from fastapi import HTTPException

    from backend.api.endpoints.sources import router
    from backend.api.models.source import SiteAddAPIRequest

    for url in ("twitch.tv", "https://www.twitch.tv", "https://www.twitch.tv/somechannel"):
        added = router.add_site_by_link(SiteAddAPIRequest(url=url))
        assert (added.key, added.name) == ("twitch", "Twitch")
    # A site's home page is on its own Site, not a Site named after its domain.
    added = router.add_site_by_link(SiteAddAPIRequest(url="Instagram.com"))
    assert (added.key, added.name) == ("instagram", "Instagram")
    for url in ("ftp://example.com", "nonsense"):
        with pytest.raises(HTTPException):
            router.add_site_by_link(SiteAddAPIRequest(url=url))


def test_a_site_without_anything_in_vodloft_can_be_removed(session):
    from backend.db.models import LocalMediaProfileBase, Site
    from backend.services import site_cookies
    from sources import cookies

    _site(session, "twitch", "Twitch", "twitch.tv")
    _site(session, "youtube", "YouTube", "youtube.com")
    cookies.store_site_cookies("twitch", [TWITCH])
    assert {site.key: site.removable for site in site_cookies.list_site_authentication(session)} == {
        "twitch": True, "youtube": True,
    }

    site_cookies.remove_known_site("twitch")
    session.expire_all()
    assert session.get(Site, "twitch") is None
    assert _stored("twitch") is None
    assert "twitch" not in {site.key for site in site_cookies.list_site_authentication(session)}
    assert all("twitch" not in profile.site_keys for profile in session.query(LocalMediaProfileBase))
    with pytest.raises(site_cookies.SiteNotKnownError):
        site_cookies.remove_known_site("twitch")


def test_the_last_site_stays(session):
    from backend.db.models import Site
    from backend.services import site_cookies, site_settings
    from backend.services.errors import ServiceError

    _site(session, "twitch", "Twitch", "twitch.tv")
    _site(session, "youtube", "YouTube", "youtube.com")
    site_cookies.remove_known_site("twitch")
    session.expire_all()

    # VODLoft always keeps one Site, also when nothing in it is from that Site.
    assert {site.key: site.removable for site in site_cookies.list_site_authentication(session)} == {"youtube": False}
    assert [listing.removable for listing in site_settings.list_sites_settings(session)] == [False]
    with pytest.raises(ServiceError, match="at least one site"):
        site_cookies.remove_known_site("youtube")
    session.expire_all()
    assert session.get(Site, "youtube") is not None


@pytest.mark.parametrize(("key", "address"), [
    ("youtube", "youtube.com"), ("dailywire", "dailywire.com"), ("soundcloud", "soundcloud.com"), ("npo", "npo.nl"),
])
def test_a_site_vodloft_starts_with_comes_back_whole(session, key, address):
    from backend.api.endpoints.sources import router
    from backend.api.models.source import SiteAddAPIRequest
    from backend.services import site_cookies

    _fresh(session)
    _site(session, "npo", "NPO Start", "npo.nl")
    before = {site.key: site for site in site_cookies.list_site_authentication(session)}[key]
    assert before.removable

    site_cookies.remove_known_site(key)
    session.expire_all()
    assert key not in {site.key for site in site_cookies.list_site_authentication(session)}

    router.add_site_by_link(SiteAddAPIRequest(url=address))
    session.expire_all()
    after = {site.key: site for site in site_cookies.list_site_authentication(session)}[key]
    # The Daily Wire's own sign-in, YouTube's API key and NPO Start's cookies file all come back. A Site added
    # again comes last.
    assert after == before


def test_a_site_with_a_video_stays(session):
    from backend.db.models import Video
    from backend.services import site_cookies
    from backend.services.errors import ServiceError

    _site(session, "twitch", "Twitch", "twitch.tv")
    from backend.utils.helpers import generate_uuid

    session.add(Video(
        uuid=generate_uuid(), type="video", source_key="ytdlp", slug="a-clip", title="A clip", duration=0,
        sharing_url="https://www.twitch.tv/videos/1", site_key="twitch",
    ))
    session.commit()
    assert {site.key: site.removable for site in site_cookies.list_site_authentication(session)}["twitch"] is False
    with pytest.raises(ServiceError):
        site_cookies.remove_known_site("twitch")


def test_every_site_lists_how_it_authenticates(session):
    from backend.services import site_cookies

    _fresh(session)
    _site(session, "npo", "NPO Start", "npo.nl")
    site_cookies.save_site_cookies(session, "youtube", _file(YOUTUBE))
    sites = {site.key: site for site in site_cookies.list_site_authentication(session)}
    # The Daily Wire signs in with the user's account only, so no Source uses a cookies file there.
    assert sites["dailywire"].account_source_key == "dailywire"
    assert sites["dailywire"].account_sign_in.kind is SignInKind.DEVICE_CODE
    assert sites["dailywire"].account_status.signed_in is False
    assert sites["dailywire"].cookie_source_names == ()
    assert sites["npo"].cookie_source_names == ("NPO Start", "yt-dlp") and sites["npo"].cookies_help
    assert (sites["youtube"].cookie_source_names, sites["youtube"].cookie_count) == (("yt-dlp",), 1)
    # yt-dlp's API key is the YouTube Data API key, so it shows on YouTube only.
    assert sites["youtube"].api_key_source_key == "ytdlp"
    assert sites["npo"].api_key_source_key is None


def test_youtube_is_listed_for_its_api_key_before_anything_from_it(session):
    from backend.services import site_cookies

    _fresh(session)
    # A fresh install has seen no YouTube video yet, but onboarding still offers the YouTube API key.
    youtube = {site.key: site for site in site_cookies.list_site_authentication(session)}["youtube"]
    assert (youtube.name, youtube.domains, youtube.api_key_source_key) == ("YouTube", ("youtube.com", "youtu.be"), "ytdlp")
    assert youtube.cookie_source_names == ("yt-dlp",)


def test_the_migration_gives_each_site_its_own_cookies_file(session, tmp_path, monkeypatch):
    migration = importlib.import_module(
        "backend.db.background_migrations.versions.305a9510537f_cookies_per_site",
    )
    monkeypatch.setattr(migration, "get_config_path", lambda: tmp_path / "config" / "config.yml")
    old_ytdlp = tmp_path / "config" / "yt-dlp" / "cookies.txt"
    old_npo = tmp_path / "config" / "npo" / "cookies.txt"
    old_ytdlp.parent.mkdir(parents=True)
    old_npo.parent.mkdir(parents=True)
    old_ytdlp.write_bytes(_file(YOUTUBE, TWITCH, GOOGLE, ".npo.nl\tTRUE\t/\tTRUE\t0\tsession\tfrom-yt-dlp"))
    old_npo.write_bytes(_file(NPO))

    class Context:
        def update_progress(self, *args):
            pass

        def raise_if_canceled(self):
            pass

    asyncio.run(migration.migrate(Context()))
    # twitch.tv is Twitch's own domain, so Twitch gets its cookies; google.com tells no Site.
    assert (_stored("youtube"), _stored("twitch"), _stored("npo")) == ([YOUTUBE], [TWITCH], [NPO])
    assert not old_ytdlp.exists() and not old_npo.exists()
    kept = old_ytdlp.with_name("cookies-not-sorted.txt").read_text()
    assert GOOGLE in kept and TWITCH not in kept and YOUTUBE not in kept


def test_pinchflats_cookies_file_is_sorted_into_the_sites(session):
    from backend.services import imports

    imports._import_cookies(session, _file(YOUTUBE, GOOGLE))
    session.commit()
    assert _stored("youtube") == [YOUTUBE]
    with pytest.raises(imports.ImportServiceError, match="no cookies for a Site"):
        imports._import_cookies(session, _file(GOOGLE))


def test_a_site_that_takes_no_cookies_never_gets_a_cookies_file(session):
    from backend.services import site_cookies
    from sources.ytdlp.sites import cookies_for

    _fresh(session)
    dailywire = ".dailywire.com\tTRUE\t/\tTRUE\t0\tsession\tdw"
    with pytest.raises(ValueError, match="takes no cookies file"):
        site_cookies.save_site_cookies(session, "dailywire", _file(dailywire))
    result = site_cookies.add_cookies_file(_file(dailywire, YOUTUBE))
    assert [site.name for site in result.sites] == ["YouTube"]
    assert result.other_domains == ("dailywire.com",)
    assert _stored("dailywire") is None
    # yt-dlp fetching a Daily Wire link signs in with nothing.
    assert cookies_for("https://www.dailywire.com/episode/an-episode") is None


def test_onboarding_suggests_popular_sites_then_every_site_with_a_contract_and_any_other_site_vodloft_knows(session):
    from backend.services.sites import site_choices
    from sources import contract_sites

    _site(session, "generic:example.com", "example.com", "example.com")
    _site(session, "twitch", "Twitch", "twitch.tv")
    choices = site_choices(session)
    suggested = ["youtube", "twitch", "dailywire", "soundcloud", "tiktok", "vimeo"]

    assert [choice.key for choice in choices][:6] == suggested
    assert [choice.key for choice in choices if choice.suggested] == suggested
    # Every Site with a contract of its own says in a few words what VODLoft adds from it.
    assert all(site.pitch for site in contract_sites())
    assert all(choice.pitch for choice in choices if choice.listed)
    # Every Site with a contract and a domain of its own is listed once, such as Nebula and NPO Start; PeerTube is on
    # many servers and is only added by a link.
    listed = [choice.key for choice in choices if choice.listed]
    assert sorted(listed) == sorted(site.key for site in contract_sites() if site.domains)
    assert len(listed) == len(set(listed))
    assert {"nebula", "npo", "bbc"} <= set(listed) and "peertube" not in listed
    # A Site the user added by its address comes last and is not listed.
    assert choices[-1].key == "generic:example.com" and not choices[-1].listed
    assert [choice.key for choice in choices if choice.added] == ["twitch", "generic:example.com"]
    # Only YouTube starts picked, also where an older VODLoft added other Sites.
    assert [choice.key for choice in choices if choice.picked] == ["youtube"]


def test_picking_sites_keeps_only_those(session):
    from backend.db.models import Site
    from backend.services import site_cookies

    _site(session, "nebula", "Nebula", "nebula.tv")
    site_cookies.pick_sites(["youtube", "dailywire"])
    session.expire_all()
    assert {site.key for site in session.query(Site)} == {"youtube", "dailywire"}

    # A Site from the list of every Site VODLoft has a contract for is added the same way.
    site_cookies.pick_sites(["youtube", "nebula", "npo"])
    session.expire_all()
    assert {site.key for site in session.query(Site)} == {"youtube", "nebula", "npo"}

    # Going back and picking again adds and drops Sites the same way.
    site_cookies.pick_sites(["youtube"])
    session.expire_all()
    assert {site.key for site in session.query(Site)} == {"youtube"}


@pytest.mark.parametrize("keys, message", [([], "Pick at least one site"), (["nowhere"], "does not know the site")])
def test_picking_sites_needs_at_least_one_known_site(session, keys, message):
    from backend.db.models import Site
    from backend.services import site_cookies
    from backend.services.errors import ServiceError

    _site(session, "nebula", "Nebula", "nebula.tv")
    with pytest.raises(ServiceError, match=message) as error:
        site_cookies.pick_sites(keys)
    assert error.value.field == "keys"
    session.expire_all()
    assert {site.key for site in session.query(Site)} == {"nebula"}
