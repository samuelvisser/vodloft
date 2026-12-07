"""A Collection Local Media Profile limited to its chosen creators and collections."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

TEMPLATE = "/downloads/shows/{{ collection }}/{{ episode_title }}.ext"


@pytest.fixture
def session():
    import backend.db.models  # noqa: F401
    from backend.db import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _collection(session: Session, slug: str, creator=None):
    from backend.db.models import Collection
    from backend.types.collection_types import CollectionType, EpisodeIdentifier

    collection = Collection(
        source_key="ytdlp", uuid=slug, slug=slug, title=slug.title(), description="",
        sharing_url=f"https://www.youtube.com/@{slug}", membership_level="FREE", type=CollectionType.SERIES.value,
        episode_identifier=EpisodeIdentifier.NUMBERED.value, author_name=slug, author_slug=slug, creator=creator,
    )
    session.add(collection)
    session.flush()
    return collection


def _create(**values):
    from backend.api.models.collection_local_media_profile import CollectionLocalMediaProfileAPICreate

    return CollectionLocalMediaProfileAPICreate(**{
        "name": "Chosen", "output_template": TEMPLATE, "preferred_format": "format_1080p", **values,
    })


def _update(**values):
    from backend.api.models.collection_local_media_profile import CollectionLocalMediaProfileAPIUpdate

    return CollectionLocalMediaProfileAPIUpdate(**{
        "name": "Chosen", "output_template": TEMPLATE, "preferred_format": "format_1080p", **values,
    })


def test_a_profile_is_offered_everywhere_until_it_is_limited(session) -> None:
    from backend.api.endpoints.collection_local_media_profiles.service import create_collection_local_media_profile
    from backend.db.models import CollectionLocalMediaProfile
    from backend.services.local_media_profile_chosen import profile_chosen_for_collection

    created = create_collection_local_media_profile(session, _create())
    assert created.limited_to_chosen is False
    assert created.creator_ids == [] and created.collection_ids == []
    profile = session.get(CollectionLocalMediaProfile, created.id)
    assert profile_chosen_for_collection(profile, _collection(session, "anything"))


def test_a_limited_profile_needs_something_chosen() -> None:
    with pytest.raises(ValidationError, match="at least one creator or collection"):
        _create(limited_to_chosen=True)
    assert _create(limited_to_chosen=True, collection_ids=[3, 3, 1]).collection_ids == [3, 1]


def test_a_limited_profile_is_offered_for_its_collections_and_its_creators_collections(session) -> None:
    from backend.api.endpoints.collection_local_media_profiles.service import create_collection_local_media_profile
    from backend.db.models import CollectionLocalMediaProfile, Creator
    from backend.services.local_media_profile_chosen import profile_chosen_for_collection

    host = Creator(uuid="h", slug="host", title="Host")
    session.add(host)
    chosen = _collection(session, "chosen")
    hosted = _collection(session, "hosted", creator=host)
    other = _collection(session, "other")

    created = create_collection_local_media_profile(session, _create(
        limited_to_chosen=True, creator_ids=[host.id], collection_ids=[chosen.id],
    ))
    assert created.creator_ids == [host.id] and created.collection_ids == [chosen.id]
    profile = session.get(CollectionLocalMediaProfile, created.id)
    assert profile_chosen_for_collection(profile, chosen)
    assert profile_chosen_for_collection(profile, hosted)
    assert not profile_chosen_for_collection(profile, other)


def test_an_update_changes_what_is_chosen_and_keeps_it_when_not_sent(session) -> None:
    from backend.api.endpoints.collection_local_media_profiles.service import (
        create_collection_local_media_profile, update_collection_local_media_profile,
    )

    first, second = _collection(session, "first"), _collection(session, "second")
    created = create_collection_local_media_profile(session, _create(limited_to_chosen=True, collection_ids=[first.id]))

    updated = update_collection_local_media_profile(session, created.slug, _update(
        limited_to_chosen=True, collection_ids=[second.id, first.id],
    ))
    assert updated.collection_ids == [first.id, second.id]

    # An update that doesn't send them, such as one from an importer, keeps them.
    kept = update_collection_local_media_profile(session, created.slug, _update())
    assert kept.limited_to_chosen is True
    assert kept.collection_ids == [first.id, second.id]


def test_a_chosen_collection_that_is_gone_is_refused(session) -> None:
    from backend.api.endpoints.collection_local_media_profiles.service import create_collection_local_media_profile
    from backend.services.errors import ServiceError

    with pytest.raises(ServiceError) as refused:
        create_collection_local_media_profile(session, _create(limited_to_chosen=True, collection_ids=[999]))
    assert refused.value.field == "collectionIds"


def test_a_download_profile_only_takes_a_limited_profile_for_a_chosen_collection(session) -> None:
    from backend.api.endpoints.collection_local_media_profiles.service import create_collection_local_media_profile
    from backend.db.models import CollectionLocalMediaProfile
    from backend.db.models.download_profile import DownloadProfile
    from backend.services.local_media_profile_chosen import profile_chosen_for_collection
    from backend.types.local_media_profile_types import LocalMediaProfileType
    from backend.utils.local_media_profiles import require_local_media_profile_type

    chosen, other = _collection(session, "chosen"), _collection(session, "other")
    created = create_collection_local_media_profile(session, _create(limited_to_chosen=True, collection_ids=[chosen.id]))

    require_local_media_profile_type(session, created.id, LocalMediaProfileType.COLLECTION, None, chosen)
    with pytest.raises(HTTPException, match="not available for Other"):
        require_local_media_profile_type(session, created.id, LocalMediaProfileType.COLLECTION, None, other)

    # A collection that already uses the profile keeps it.
    session.add(DownloadProfile(collection=other, local_media_profile_id=created.id))
    session.flush()
    session.refresh(other)
    assert profile_chosen_for_collection(session.get(CollectionLocalMediaProfile, created.id), other)


def test_a_deleted_collection_leaves_the_profile(session) -> None:
    from backend.api.endpoints.collection_local_media_profiles.service import create_collection_local_media_profile
    from backend.db.models import CollectionLocalMediaProfile

    first, second = _collection(session, "first"), _collection(session, "second")
    created = create_collection_local_media_profile(session, _create(
        limited_to_chosen=True, collection_ids=[first.id, second.id],
    ))
    session.delete(first)
    session.flush()
    session.expire_all()
    assert session.get(CollectionLocalMediaProfile, created.id).collection_ids == [second.id]
