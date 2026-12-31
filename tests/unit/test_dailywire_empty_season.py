"""A Daily Wire season's first request: only the answer of an empty season counts as no episodes."""
from __future__ import annotations

import pytest

from sources.dailywire.api.dw_api.client import ByNextPage, ByShowSeason, MiddlewareAPIError, MiddlewareClient


def _client_answering(error: MiddlewareAPIError) -> MiddlewareClient:
    client = MiddlewareClient(base_url="https://middleware.example")

    def refuse(_endpoint, _params):
        raise error

    client._get = refuse
    return client


@pytest.mark.parametrize("code", [400, 404])
def test_a_season_that_answers_its_first_request_with_a_client_error_is_empty(code):
    client = _client_answering(MiddlewareAPIError("no episodes", status_code=code))

    result = client.get_episodes_paginated("show", ByShowSeason("season-1"))

    assert result.items == [] and result.has_next is False


@pytest.mark.parametrize("code", [401, 403, 429, 500, 503, None])
def test_a_refused_sign_in_a_limit_or_a_server_or_network_error_is_not_an_empty_season(code):
    client = _client_answering(MiddlewareAPIError("failed", status_code=code))

    with pytest.raises(MiddlewareAPIError):
        client.get_episodes_paginated("show", ByShowSeason("season-1"))


def test_a_failing_next_page_is_never_an_empty_season():
    client = _client_answering(MiddlewareAPIError("no episodes", status_code=404))

    with pytest.raises(MiddlewareAPIError):
        client.get_episodes_paginated("show", ByNextPage("https://middleware.example/v4/getPaginatedEpisodes?page=2"))
