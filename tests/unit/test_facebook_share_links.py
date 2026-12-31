"""Facebook: the links its Share button gives (facebook.com/share/v/, /share/r/, /share/p/, fb.watch) lead to the
video, reel or post they stand for."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from sources import ytdlp_runner as runner
from sources.ytdlp import sites
from sources.ytdlp.site_implementations import IMPLEMENTATIONS
from sources.ytdlp.site_implementations import other_sites


class _Redirect:
    def __init__(self, location: str):
        self.headers = {"Location": location}
        self.is_redirect = True


def _full_link(monkeypatch, link: str, location: str) -> str:
    monkeypatch.setattr(other_sites.requests, "head", lambda url, **kwargs: _Redirect(location))
    site = sites.site_for(link)
    assert site.key == "facebook"
    return IMPLEMENTATIONS[site.key](site, SimpleNamespace(info=runner.run_json)).full_link(link)


@pytest.mark.parametrize(("link", "location", "page"), [
    (
        "https://www.facebook.com/share/v/1FbVn5wSZY/",
        "https://www.facebook.com/SomePage/videos/4563718623843367/?rdid=pMzatvsSeter3l5v"
        "&share_url=https%3A%2F%2Fwww.facebook.com%2Fshare%2Fv%2F1FbVn5wSZY%2F",
        "https://www.facebook.com/SomePage/videos/4563718623843367/",
    ),
    (
        "https://m.facebook.com/share/r/1AbCdEfGhI/",
        "https://www.facebook.com/reel/1234567890123456/?rdid=x1&share_url=https%3A%2F%2Fm.facebook.com%2Fshare%2Fr%2F1AbCdEfGhI%2F",
        "https://www.facebook.com/reel/1234567890123456/",
    ),
    (
        "https://www.facebook.com/share/p/1XyZ123456/",
        "https://www.facebook.com/SomePage/posts/pfbid02abcDEF/?rdid=x2&share_url=https%3A%2F%2Fwww.facebook.com%2Fshare%2Fp%2F1XyZ123456%2F",
        "https://www.facebook.com/SomePage/posts/pfbid02abcDEF/",
    ),
    (
        "https://fb.watch/v8bKQ8d3sW/",
        "https://www.facebook.com/watch/?v=1234567890&rdid=x3",
        "https://www.facebook.com/watch/?v=1234567890",
    ),
])
def test_a_share_link_is_the_page_it_leads_to_without_the_shares_parameters(monkeypatch, link, location, page):
    assert not sites.no_page_of_its_site(link)
    assert _full_link(monkeypatch, link, location) == page


def test_a_share_link_that_leads_to_a_sign_in_page_is_left_for_yt_dlp_to_follow(monkeypatch):
    link = "https://fb.watch/v8bKQ8d3sW/"
    assert _full_link(monkeypatch, link, "https://www.fb.watch/login/?next=https%3A%2F%2Ffb.watch%2Fv8bKQ8d3sW%2F") == link


def test_other_facebook_pages_without_media_are_still_refused():
    assert sites.no_page_of_its_site("https://www.facebook.com/")
    assert sites.share_link_site("https://www.facebook.com/sharer/sharer.php?u=x") is None
    # Only Facebook's own domains have its share paths.
    assert sites.share_link_site("https://example.com/share/v/1FbVn5wSZY/") is None
