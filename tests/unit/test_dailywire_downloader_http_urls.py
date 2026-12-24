from __future__ import annotations


def test_http_get_encodes_raw_spaces_without_touching_existing_percent_encoding(monkeypatch) -> None:
    import downloader.http as http_module

    requested_urls: list[str] = []

    class FakeResponse:
        status = 200
        headers = {}

        def read(self) -> bytes:
            return b""

        def close(self) -> None:
            pass

    def fake_urlopen(request, timeout):
        requested_urls.append(request.full_url)
        return FakeResponse()

    monkeypatch.setattr(http_module, "urlopen", fake_urlopen)

    raw_url = (
        "https://daily-wire-production.imgix.net/clips/example/"
        "John Matthews Thumbnail.png?auto=compress&cs=origin"
    )
    encoded_url = (
        "https://daily-wire-production.imgix.net/clips/example/"
        "John%20Matthews%20Thumbnail.png?auto=compress&cs=origin"
    )

    with http_module.http_get(raw_url, retries=0):
        pass
    with http_module.http_get(encoded_url, retries=0):
        pass

    assert requested_urls == [encoded_url, encoded_url]


def test_movie_extra_sync_preserves_encoded_thumbnail_url() -> None:
    import backend.db.models  # noqa: F401
    from backend.api.endpoints.movie_extras.service import sync_movie_extras
    from backend.db import Base
    from backend.db.models import Movie, MovieExtraSource
    from backend.types.media_types import MediaType
    from sources.dailywire.api.records import DwMovieExtraRecord
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = Session(engine)
    try:
        movie = Movie(
            source_key="dailywire",
            uuid="movie-url-preservation",
            type=MediaType.MOVIE.value,
            slug="movie-url-preservation",
            title="Movie URL Preservation",
            description=None,
            duration=100,
        )
        session.add(movie)
        session.flush()

        thumbnail_url = (
            "https://daily-wire-production.imgix.net/clips/example/"
            "John%20Matthews%20Thumbnail.png?auto=compress&cs=origin"
        )
        extra = DwMovieExtraRecord(
            slug="extra-url-preservation",
            title="Extra URL Preservation",
            thumbnail_landscape_path=thumbnail_url,
        )

        sync_movie_extras(
            session,
            movie=movie,
            extras=[extra],
            official_trailer=None,
        )
        session.commit()

        source = session.query(MovieExtraSource).one()
        assert source.thumbnail_landscape_path == thumbnail_url
    finally:
        session.close()
        engine.dispose()


def _serving(monkeypatch, body: bytes, content_length: int | None):
    import io

    import downloader.http as http_module

    class FakeResponse:
        status = 200
        headers = {} if content_length is None else {"Content-Length": str(content_length)}

        def __init__(self) -> None:
            self._body = io.BytesIO(body)

        def read(self, amount: int = -1) -> bytes:
            return self._body.read(amount)

        def close(self) -> None:
            pass

    monkeypatch.setattr(http_module, "urlopen", lambda request, timeout: FakeResponse())
    return http_module


def test_a_body_cut_short_is_not_taken_for_a_whole_one(monkeypatch) -> None:
    import pytest

    from downloader.errors import DownloadError

    http_module = _serving(monkeypatch, b"half", content_length=8)

    with http_module.http_get("https://cdn.example/segment.ts", retries=0) as response:
        with pytest.raises(DownloadError, match="4 of 8 bytes"):
            list(response.iter_chunks(2))


def test_a_whole_body_or_one_without_a_length_streams_through(monkeypatch) -> None:
    for content_length in (4, None):
        http_module = _serving(monkeypatch, b"full", content_length=content_length)
        with http_module.http_get("https://cdn.example/segment.ts", retries=0) as response:
            assert b"".join(response.iter_chunks(3)) == b"full"
