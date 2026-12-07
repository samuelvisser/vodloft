"""Which creators and collections a Local Media Profile is offered for.

A Collection Local Media Profile is offered for every collection its type and Sites fit, unless it is limited to its
chosen creators and collections: then it is only offered for those collections, and for every collection of those
creators. Like the Sites it is offered for, this only decides where it is offered: a collection that already uses
the profile keeps it, and media already downloaded with it stays where it is.
"""
from __future__ import annotations

from backend.db.models import Collection, LocalMediaProfileBase


def profile_chosen_for_collection(profile: LocalMediaProfileBase, collection: Collection) -> bool:
    """Whether the profile's chosen creators and collections let it be offered for the collection. A collection with a
    Download Profile that uses it keeps it."""
    if not getattr(profile, "limited_to_chosen", False):
        return True
    return (
        collection.id in profile.collection_ids
        or collection.creator_id is not None and collection.creator_id in profile.creator_ids
        or any(dp.local_media_profile_id == profile.id for dp in collection.download_profiles)
    )
