from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest


def _episode(*, identifier: str = "numbered", tag: str = "ep", extra_index: int | None = None):
    collection = SimpleNamespace(
        title="The Example Show",
        author_name="Example Host",
        episode_identifier=identifier,
        genre="Documentaries",
        content_rating="TV-PG",
    )
    season = SimpleNamespace(season_number=3, season_type="normal")
    episode = SimpleNamespace(
        source_key="dailywire",
        title="An Episode",
        description="Episode description",
        slug="collection-an-episode",
        source_slug="an-episode",
        uuid="episode-uuid",
        sharing_url="https://example.test/episode",
        published_date=datetime(2026, 9, 28, 12, 0, tzinfo=timezone.utc),
        went_live_date=None,
        scheduled_date=None,
        duration=1800.0,
        season=season,
        episode_number="7",
        episode_identifier=f"{tag}.S03E07",
        episode_type=tag,
        extra_index=extra_index,
        index=7,
    )
    return episode, collection


def test_episode_metadata_keeps_real_season_and_episode_numbers():
    from backend.services.download_metadata import build_episode_metadata

    episode, collection = _episode()
    metadata = build_episode_metadata(episode, collection)

    assert metadata.collection_title == "The Example Show"
    assert metadata.season_number == 3
    assert metadata.episode_number == 7
    assert metadata.aired == date(2026, 9, 28)
    assert metadata.ffmpeg_tags()["episode_sort"] == "7"
    # Media servers match the episode by its id at the Source.
    assert metadata.ffmpeg_tags()["dailywire_id"] == "an-episode"
    # The Collection's genre and rating, as ytdl-sub's TV show presets write them into every episode.
    assert (metadata.genres, metadata.content_rating) == (("Documentaries",), "TV-PG")


def test_a_special_is_season_0_by_its_extra_index_not_a_main_episodes_number():
    from backend.services.download_metadata import build_episode_metadata

    episode, collection = _episode(tag="short", extra_index=4)
    metadata = build_episode_metadata(episode, collection)

    # As the Media Server templates name the file: S00E04, not the S03E07 of the season's main episode 7.
    assert (metadata.season_number, metadata.episode_number) == (0, 4)


def test_date_based_episode_metadata_does_not_invent_numbers():
    from backend.services.download_metadata import build_episode_metadata

    episode, collection = _episode(identifier="date_based")
    metadata = build_episode_metadata(episode, collection)

    assert metadata.season_number is None
    assert metadata.episode_number is None
    assert "season_number" not in metadata.ffmpeg_tags()
    assert "episode_id" not in metadata.ffmpeg_tags()


def test_movie_nfo_contains_media_server_metadata(tmp_path):
    from backend.services.download_metadata import build_movie_metadata
    from downloader.metadata import write_nfo

    movie = SimpleNamespace(
        source_key="dailywire",
        title="Example Movie",
        description="Movie description",
        slug="example-movie",
        uuid="movie-uuid",
        sharing_url="https://example.test/movie",
        release_date=date(2025, 6, 12),
        published_at=None,
        duration=7200.0,
        author_name="Producer",
        genres=[{"name": "Documentary"}, "Drama"],
        directed_by=["Director One"],
        written_by=["Writer One"],
        starring=["Actor One", "Actor Two"],
        cast_and_crew=[],
        production_companies=[{"name": "Example Studio"}],
        language="en",
        origin_country="US",
        mature_rating="PG-13",
    )
    media_path = tmp_path / "Example Movie.mp4"
    media_path.write_bytes(b"media")

    metadata = build_movie_metadata(movie, movie)
    nfo_path = write_nfo(str(media_path), metadata)
    root = ET.parse(nfo_path).getroot()

    assert root.tag == "movie"
    assert root.findtext("title") == "Example Movie"
    assert root.find("uniqueid").attrib == {"type": "dailywire", "default": "true"}
    assert root.findtext("year") == "2025"
    assert root.findtext("mpaa") == "PG-13"
    assert [node.text for node in root.findall("genre")] == ["Documentary", "Drama"]
    assert [node.text for node in root.findall("director")] == ["Director One"]
    assert [node.findtext("name") for node in root.findall("actor")] == [
        "Actor One",
        "Actor Two",
    ]
    assert root.findtext("studio") == "Example Studio"


def test_nfo_writer_refuses_to_overwrite_external_file(tmp_path):
    from downloader.metadata import (
        MediaServerMetadata,
        write_nfo,
    )

    media_path = tmp_path / "episode.mp4"
    media_path.write_bytes(b"media")
    nfo_path = tmp_path / "episode.nfo"
    nfo_path.write_text("external", encoding="utf-8")

    with pytest.raises(FileExistsError):
        write_nfo(
            str(media_path),
            MediaServerMetadata(kind="episode", title="Episode"),
        )

    assert nfo_path.read_text(encoding="utf-8") == "external"


def test_ffmpeg_metadata_embedding_stream_copies_media(tmp_path, monkeypatch):
    from downloader import ffmpeg as ffmpeg_module

    media = tmp_path / "episode.mp4"
    media.write_bytes(b"media")
    commands: list[list[str]] = []

    monkeypatch.setattr(ffmpeg_module.shutil, "which", lambda _: "/usr/bin/ffmpeg")

    class Completed:
        returncode = 0
        stdout = stderr = ""

    def fake_run(command, **_kwargs):
        if "-f" not in command:
            # Probing whether the file has artwork: it has none.
            return Completed()
        commands.append(command)
        with open(command[-1], "wb") as handle:
            handle.write(b"tagged")
        return Completed()

    monkeypatch.setattr(ffmpeg_module.subprocess, "run", fake_run)

    ffmpeg_module.embed_metadata(
        str(media),
        {"title": "Episode title", "show": "Example Show"},
    )

    assert media.read_bytes() == b"tagged"
    command = commands[0]
    assert command[command.index("-c") + 1] == "copy"
    assert "title=Episode title" in command
    assert "show=Example Show" in command
    assert command[command.index("-f") + 1] == "mp4"


@pytest.mark.parametrize("metadata,artwork,code", [
    ((), None, None),
    ((("title", "Example"),), None, "embed_metadata"),
    ((), "artwork", "embed_artwork"),
    ((("title", "Example"),), "artwork", "embed_artwork_metadata"),
])
def test_plan_resolves_exactly_one_optional_embedding_pass(tmp_path, metadata, artwork, code):
    from downloader.plan import ResolvedDownloadSource, SidecarSpec, build_download_plan
    value = build_download_plan(
        source=ResolvedDownloadSource("https://example.test/a.mp4", "1080p", False, False, "mp4", False),
        requested_destination=tmp_path/"a.mp4", temporary_root=tmp_path/"temp", download_mode="direct",
        metadata_tags=metadata, artwork_asset_id=artwork,
        assets=(SidecarSpec("artwork", "thumbnail", content=b"image", extension="jpg", publish=False),) if artwork else (),
    )
    stages = [stage.code for stage in value.stages if stage.id == "embed"]
    assert stages == ([code] if code else [])


def test_remove_download_artifacts_removes_tracked_nfo(tmp_path):
    from downloader.storage.artifacts import remove_download_artifacts

    media = tmp_path / "episode.mp4"
    nfo = tmp_path / "episode.nfo"
    media.write_bytes(b"media")
    nfo.write_text("<episodedetails />", encoding="utf-8")

    remove_download_artifacts(str(media), nfo_path=str(nfo))

    assert not media.exists()
    assert not nfo.exists()


def test_a_profiles_title_and_description_templates_replace_the_sites_text(monkeypatch):
    from backend.services.download_metadata import build_episode_metadata
    from backend.utils import metadata_template

    episode, collection = _episode()
    episode.id = 1
    monkeypatch.setattr(metadata_template, "episode_output_template_values",
                        lambda item: {"title": item.title, "date": "2026-09-28", "collection_title": collection.title})
    profile = SimpleNamespace(
        episode_title_template="{{ date }} - {{ title }}",
        episode_description_template="{{ description }}\n\n{{ collection_title }}",
    )
    metadata = build_episode_metadata(episode, collection, profile)
    assert (metadata.title, metadata.description) == (
        "2026-09-28 - An Episode", "Episode description\n\nThe Example Show",
    )
    # A template that renders nothing, or can't render, keeps the site's text.
    profile = SimpleNamespace(episode_title_template="{% if false %}x{% endif %}", episode_description_template="{{ 1 / 0 }}")
    metadata = build_episode_metadata(episode, collection, profile)
    assert (metadata.title, metadata.description) == ("An Episode", "Episode description")


def test_a_music_video_profile_writes_a_musicvideo_nfo_by_the_creators_artist():
    from backend.services.download_metadata import build_episode_metadata
    from downloader.metadata import render_nfo

    episode, collection = _episode()
    collection.creator = SimpleNamespace(title="The Artist")
    profile = SimpleNamespace(episode_nfo="music_video", episode_title_template=None, episode_description_template=None)
    metadata = build_episode_metadata(episode, collection, profile)
    root = ET.fromstring(render_nfo(metadata))
    assert root.tag == "musicvideo"
    assert root.findtext("title") == "An Episode"
    assert [element.text for element in root.findall("artist")] == ["The Artist"]
    assert root.findtext("year") == "2026"
    # A music video is no episode of a show.
    assert root.find("showtitle") is None and root.find("season") is None and root.find("episode") is None
    assert metadata.ffmpeg_tags()["artist"] == "The Artist" and "show" not in metadata.ffmpeg_tags()
