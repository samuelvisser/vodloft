from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.db.models import Collection, LocalMediaProfileBase
from backend.services.local_media_profile_chosen import profile_chosen_for_collection
from backend.services.local_media_profile_sites import profile_offered_for_site
from backend.types.local_media_profile_types import LocalMediaProfileType


def require_local_media_profile_type(
    session: Session,
    profile_id: int,
    expected_type: LocalMediaProfileType,
    site_key: str | None = None,
    collection: Collection | None = None,
) -> LocalMediaProfileBase:
    profile = session.get(LocalMediaProfileBase, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Local media profile not found")
    if LocalMediaProfileType(profile.type).for_collections != expected_type.for_collections:
        label = expected_type.label
        raise HTTPException(
            status_code=422,
            detail=f"This operation requires a {label} Local Media Profile",
        )
    if site_key is not None and not profile_offered_for_site(session, profile, site_key):
        raise HTTPException(status_code=422, detail=f"Local Media Profile '{profile.name}' is not available for this Site")
    if collection is not None and not profile_chosen_for_collection(profile, collection):
        raise HTTPException(status_code=422, detail=f"Local Media Profile '{profile.name}' is not available for {collection.title}")
    return profile
