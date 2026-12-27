from __future__ import annotations

from types import SimpleNamespace

import pytest


def test_dailywire_square_show_thumbnail_lookup_uses_square_carousel(monkeypatch):
    from sources.dailywire.api.dw_api.client import MiddlewareClient

    payload = {
        "components": [
            {
                "renderType": "portraitShowCarousel",
                "items": [{
                    "show": {
                        "slug": "ignored",
                        "images": {"thumbnail": {"land": "wrong.jpg"}},
                    },
                }],
            },
            {
                "renderType": "squareShowCarousel",
                "items": [
                    {
                        "show": {
                            "slug": "explicit-square",
                            "images": {
                                "thumbnail": {
                                    "square": "square.jpg",
                                    "land": "land.jpg",
                                    "port": "port.jpg",
                                },
                            },
                        },
                    },
                    {
                        "show": {
                            "slug": "duplicate-fallback",
                            "images": {
                                "thumbnail": {
                                    "square": "",
                                    "land": "carousel-square.jpg",
                                    "port": "carousel-square.jpg",
                                },
                            },
                        },
                    },
                    {
                        "show": {
                            "slug": "distinct-orientations",
                            "images": {
                                "thumbnail": {
                                    "square": "",
                                    "land": "landscape.jpg",
                                    "port": "portrait.jpg",
                                },
                            },
                        },
                    },
                ],
            },
        ],
    }
    captured = {}

    def fake_get(endpoint, params):
        captured["endpoint"] = endpoint
        captured["params"] = params
        return payload

    client = MiddlewareClient(base_url="https://example.invalid", pace_requests=False)
    monkeypatch.setattr(client, "_get", fake_get)

    result = client.get_square_show_thumbnails(membership_plan="ALL_ACCESS")

    assert captured == {
        "endpoint": "v4/getPage",
        "params": {
            "slug": "watch-page",
            "membershipPlan": "ALL_ACCESS",
        },
    }
    assert result == {
        "explicit-square": "square.jpg",
        "duplicate-fallback": "carousel-square.jpg",
    }


def test_dailywire_square_show_thumbnail_lookup_allows_missing_carousel(monkeypatch):
    from sources.dailywire.api.dw_api.client import MiddlewareClient

    client = MiddlewareClient(base_url="https://example.invalid", pace_requests=False)
    monkeypatch.setattr(
        client,
        "_get",
        lambda _endpoint, _params: {"components": []},
    )

    assert client.get_square_show_thumbnails() == {}


@pytest.mark.parametrize(
    (
        "api_square",
        "remote_thumbnails",
        "expected",
        "expected_square_calls",
    ),
    [
        (None, {"test-collection": "watch-square.jpg"}, "watch-square.jpg", 1),
        ("api-square.jpg", {"test-collection": "watch-square.jpg"}, "api-square.jpg", 0),
        (None, {}, None, 1),
    ],
)
def test_initial_index_queries_watch_page_only_when_normalized_square_is_missing(
    monkeypatch,
    api_square,
    remote_thumbnails,
    expected,
    expected_square_calls,
):
    from sources.dailywire import source

    class FakeClient:
        square_calls = 0

        def __init__(self, **_kwargs):
            pass

        def get_square_show_thumbnails(self):
            FakeClient.square_calls += 1
            return remote_thumbnails

        def get_show_page(self, slug):
            assert slug == "test-collection"
            return SimpleNamespace(
                thumbnail_square_path=api_square, thumbnail_portrait_path=None, thumbnail_landscape_path=None,
                background_image_path=None, logo_image_path=None,
            )

    monkeypatch.setattr(source, "MiddlewareClient", FakeClient)
    monkeypatch.setattr(source, "_access_token", lambda: None)

    artwork = source.DailyWireSource().collection_artwork(
        "https://www.dailywire.com/show/test-collection", first=True,
    )

    assert artwork.square == expected
    assert FakeClient.square_calls == expected_square_calls


def test_collection_added_marks_episode_scan_as_initial_index():
    from backend.services.collections import CollectionAdded

    event = CollectionAdded(
        SimpleNamespace(
            id=7,
            slug="test-collection",
            title="Test Show",
        )
    )

    assert event["initial_index"] is True


def test_collection_index_operation_persists_initial_index_worker_input():
    from backend.operations.collections import CollectionIndexOperation

    operation = CollectionIndexOperation(
        SimpleNamespace(
            id=7,
            slug="test-collection",
            title="Test Show",
        )
    )

    [target] = operation.targets()
    assert target.task_kwargs == {"initial_index": True}

