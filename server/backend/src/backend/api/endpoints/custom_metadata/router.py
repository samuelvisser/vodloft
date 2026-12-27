from __future__ import annotations

from contextlib import ExitStack

from fastapi import APIRouter, HTTPException, Query
from backend.api.models.custom_metadata import CustomMetadataAPIUpdate
from backend.api.models.movie import MovieAPIRead
from backend.api.models.collection import CollectionAPIRead
from backend.app import db_session
from backend.db.models import Collection
from backend.db.models.media_item import Movie
from backend.services.custom_indexes import request_collection_custom_index_reconciliation
from backend.utils.custom_metadata import (
    CustomMetadataScope,
    replace_custom_metadata,
)


from backend.db.core import run_write_transaction
from .service import (
    collection_of,
    collections_with_fields,
    movie_of,
    movies_with_fields,
    preview_movie_metadata,
    get_custom_metadata_fields,
    preview_collection_metadata,
    remove_shared_custom_metadata_fields,
)
from backend.api.models.change_preview import ChangePreviewAPIRead
from backend.services.change_preview import check_unchanged
from backend.services.collection_file_moves import moving_named_files
from backend.services.movie_file_moves import moving_movie_files
from backend.security.access import Area, Level
from backend.security.deps import requires


router = APIRouter(tags=["Custom Metadata"])



@router.get("/custom-metadata/fields", dependencies=[requires(Area.LIBRARY, Level.VIEW)], response_model=list[str])
def custom_metadata_fields(
    scope: CustomMetadataScope = Query(...),
) -> list[str]:
    """List shared custom metadata field names for one media scope."""
    with db_session() as session:
        return get_custom_metadata_fields(session, scope)


@router.put("/collections/{collection_slug}/metadata", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=CollectionAPIRead)
def collection_custom_metadata_update(collection_slug: str, body: CustomMetadataAPIUpdate) -> CollectionAPIRead:
    if body.fingerprint is not None:
        with db_session() as session:
            try:
                check_unchanged(body.fingerprint, preview_collection_metadata(session, collection_slug, body))
            finally:
                session.rollback()

    def work(session):
        collection = collection_of(session, collection_slug)
        # The files an output template names by the metadata move, of every collection a removed field leaves.
        touched = [collection, *collections_with_fields(session, body.removed_fields, besides=collection)]
        with moving_named_files(touched):
            remove_shared_custom_metadata_fields(
                session,
                collection,
                parent_table=Collection.__tablename__,
                fields=body.removed_fields,
            )
            for other in touched:
                session.expire(other, ["meta_items"])
            replace_custom_metadata(collection, body.custom_metadata)
            request_collection_custom_index_reconciliation(session, collection.id)
            session.flush()
        return CollectionAPIRead.model_validate(collection)

    return run_write_transaction(work)


@router.post(
    "/collections/{collection_slug}/metadata/preview", dependencies=[requires(Area.LIBRARY, Level.MANAGE)],
    response_model=ChangePreviewAPIRead,
)
def collection_custom_metadata_preview(collection_slug: str, body: CustomMetadataAPIUpdate):
    """What saving the collection's custom metadata does to downloaded files, such as moving those an output template
    names by a changed value, also of the other collections a removed field leaves. Changes nothing."""
    with db_session() as session:
        try:
            return ChangePreviewAPIRead.model_validate(preview_collection_metadata(session, collection_slug, body))
        finally:
            session.rollback()


@router.post(
    "/movies/{movie_slug}/metadata/preview", dependencies=[requires(Area.LIBRARY, Level.MANAGE)],
    response_model=ChangePreviewAPIRead,
)
def movie_custom_metadata_preview(movie_slug: str, body: CustomMetadataAPIUpdate):
    """What saving the movie's custom metadata does to downloaded files, such as moving those an output template names
    by a changed value, also of the other movies a removed field leaves. Changes nothing."""
    with db_session() as session:
        try:
            return ChangePreviewAPIRead.model_validate(preview_movie_metadata(session, movie_slug, body))
        finally:
            session.rollback()


@router.put("/movies/{movie_slug}/metadata", dependencies=[requires(Area.LIBRARY, Level.MANAGE)], response_model=MovieAPIRead)
def movie_custom_metadata_update(movie_slug: str, body: CustomMetadataAPIUpdate) -> MovieAPIRead:
    if body.fingerprint is not None:
        with db_session() as session:
            try:
                check_unchanged(body.fingerprint, preview_movie_metadata(session, movie_slug, body))
            finally:
                session.rollback()

    def work(session):
        movie = movie_of(session, movie_slug)
        # The files a Video profile names by the metadata move, of every movie a removed field leaves.
        touched = [movie, *movies_with_fields(session, body.removed_fields, besides=movie)]
        with ExitStack() as moves:
            for each in touched:
                moves.enter_context(moving_movie_files(each))
            remove_shared_custom_metadata_fields(
                session,
                movie,
                parent_table=Movie.__tablename__,
                fields=body.removed_fields,
            )
            for each in touched:
                session.expire(each, ["meta_items"])
            replace_custom_metadata(movie, body.custom_metadata)
            session.flush()
        return MovieAPIRead.model_validate(movie)

    return run_write_transaction(work)
