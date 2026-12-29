"""Collections with a link of their own that have no picture get the one their Site shows now."""
from __future__ import annotations

import asyncio
import importlib
from types import SimpleNamespace

import pytest
from conftest import use_database
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

MIGRATION = "backend.db.background_migrations.versions.2405475c0a81_pictures_for_collections_without"


class _Context:
    def update_progress(self, *args) -> None:
        pass

    def raise_if_canceled(self) -> None:
        pass


@pytest.fixture
def migration(monkeypatch):
    import backend.db.models  # noqa: F401
    from backend.db import Base

    engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    use_database(engine)
    factory = sessionmaker(engine)
    module = importlib.import_module(MIGRATION)
    monkeypatch.setattr(module, "get_session", factory)
    yield module, factory
    engine.dispose()


def test_collections_without_a_picture_get_the_one_their_site_shows_and_keep_their_name(migration, monkeypatch):
    from backend.db.models import Collection
    from backend.types.collection_types import CollectionType, EpisodeIdentifier

    module, factory = migration
    with factory() as session:
        for slug, url, picture in (
            ("tycho", "https://tycho.bandcamp.com/", None),
            ("gone", "https://gone.bandcamp.com/", None),
            ("pictured", "https://www.youtube.com/@pictured", "https://pics/pictured.jpg"),
            ("custom", None, None),
        ):
            session.add(Collection(
                source_key="ytdlp", uuid=f"{slug}-uuid", slug=slug, title=f"Discography of {slug}", sharing_url=url,
                membership_level="FREE", type=CollectionType.MUSIC.value, episode_identifier=EpisodeIdentifier.SEASONAL.value,
                author_name="", author_slug="", thumbnail_landscape_path=picture,
            ))
        session.commit()
    looked_up = []

    def collection_details(url):
        looked_up.append(url)
        if "gone" in url:
            raise RuntimeError("The artist left Bandcamp")
        return SimpleNamespace(title="Tycho", image_url="https://f4.bcbits.com/img/0017155066_10.jpg")

    monkeypatch.setattr(module, "get_source", lambda key: SimpleNamespace(collection_details=collection_details))
    asyncio.run(module.migrate(_Context()))

    with factory() as session:
        found = {c.slug: (c.title, c.thumbnail_landscape_path) for c in session.scalars(select(Collection))}
    assert found == {
        "tycho": ("Discography of tycho", "https://f4.bcbits.com/img/0017155066_10.jpg"),
        "gone": ("Discography of gone", None),
        "pictured": ("Discography of pictured", "https://pics/pictured.jpg"),
        "custom": ("Discography of custom", None),
    }
    assert looked_up == ["https://tycho.bandcamp.com/", "https://gone.bandcamp.com/"]
