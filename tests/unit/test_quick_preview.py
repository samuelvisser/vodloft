"""A link's title and thumbnail first, while the full Quick download lookup runs."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
import requests

from backend.security.access import TEMPLATES, Access
from backend.types.site_rules import SiteRules
from sources import LinkKind


def _ytdlp():
    from sources.ytdlp.source import YtDlpSource

    return YtDlpSource()


class _Response:
    def __init__(self, data, status=200):
        self._data, self.status_code = data, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def json(self):
        return self._data


def test_youtube_videos_preview_through_oembed(monkeypatch):
    from sources.ytdlp import source as module

    asked = []

    def fake_get(url, params, timeout):
        asked.append(params["url"])
        return _Response({"title": "A video", "author_name": "A channel", "thumbnail_url": "https://i.ytimg.com/x.jpg"})

    monkeypatch.setattr(module.requests, "get", fake_get)
    preview = _ytdlp().preview("https://youtu.be/dQw4w9WgXcQ")
    assert (preview.title, preview.author_name, preview.image_url, preview.site) == (
        "A video", "A channel", "https://i.ytimg.com/x.jpg", "YouTube",
    )
    assert asked == ["https://youtu.be/dQw4w9WgXcQ"]


def test_other_links_and_failures_have_no_preview(monkeypatch):
    from sources.ytdlp import source as module

    def failing_get(url, params, timeout):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(module.requests, "get", failing_get)
    source = _ytdlp()
    assert source.preview("https://youtu.be/dQw4w9WgXcQ") is None
    assert source.preview("https://vimeo.com/1") is None
    # A playlist's oEmbed failed like the video's. A channel has none, but its link says it is a collection.
    assert source.preview("https://www.youtube.com/playlist?list=PL1") is None
    channel = source.preview("https://www.youtube.com/@channel")
    assert (channel.title, channel.kind, channel.url) == (None, LinkKind.COLLECTION, "https://www.youtube.com/@channel/videos")


def test_a_link_already_looked_up_previews_from_that_lookup(monkeypatch):
    from sources.ytdlp import source as module

    monkeypatch.setattr(module.requests, "get", lambda *a, **k: pytest.fail("no request expected"))
    source = _ytdlp()
    source._infos.get("https://vimeo.com/1", lambda: {
        "id": "1", "title": "Cached", "uploader": "Someone", "extractor_key": "Vimeo", "thumbnail": "https://x/t.jpg",
    })
    preview = source.preview("https://vimeo.com/1")
    assert (preview.title, preview.kind, preview.slug) == ("Cached", LinkKind.VIDEO, "vimeo-1")


def _limited(*sites):
    return Access.for_user(
        user_id=7, username="tim", levels=TEMPLATES["downloader"].levels,
        site_rules=SiteRules.of(dict.fromkeys(sites, True), False), members_only=False, delete_files=False,
        must_change_password=False, template_key="downloader", session_version=1,
    )


def test_the_preview_respects_site_limits(monkeypatch):
    from backend.api.endpoints.quick_downloads import service
    from backend.api.models.quick_download import QuickDownloadOptionsAPIRequest
    from sources.ytdlp import source as module

    monkeypatch.setattr(service, "preferred_sources", lambda s: {})
    monkeypatch.setattr(module.requests, "get", lambda *a, **k: _Response({"title": "A video"}))
    body = QuickDownloadOptionsAPIRequest(url="https://youtu.be/dQw4w9WgXcQ")
    assert service.quick_download_preview(None, _limited("youtube"), body).title == "A video"
    assert service.quick_download_preview(None, _limited("vimeo"), body) is None
    assert service.quick_download_preview(None, Access.full(), body).source_key == "ytdlp"
