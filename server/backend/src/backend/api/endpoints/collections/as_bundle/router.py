from fastapi import APIRouter, HTTPException, Request, status

from .service import *
from ....models.collection import CollectionAPIRead
from ....models.collection_as_bundle import CollectionAPICreateBundle
from backend.security.access import Access, Area, Level
from backend.security.deps import requires, signed_in
from backend.db.core import run_write_transaction

router = APIRouter(prefix = "/as-bundle")


@router.post("", dependencies=[requires(Area.ADD_MEDIA, Level.VIEW)], response_model=CollectionAPIRead, status_code=status.HTTP_201_CREATED)
def collection_create_as_bundle(body: CollectionAPICreateBundle, request: Request, access: Access = signed_in()):
    """
    Create a new collection, optionally with media, download, and stream profiles in a single operation.
    """
    access.check_link_at(body.collection.source_key, body.collection.sharing_url)
    if body.stream_profile is not None and not access.allows(Area.STREAM_PROFILES):
        raise HTTPException(status_code=403, detail="You may not create Stream Profiles.")
    if body.creator is not None and not access.allows(Area.LIBRARY, Level.MANAGE):
        raise HTTPException(status_code=403, detail="You may not add collections to creators.")
    def work(s):
        return create_collection_bundle(s, request, body, added_by_id=access.user_id)

    return run_write_transaction(work)
