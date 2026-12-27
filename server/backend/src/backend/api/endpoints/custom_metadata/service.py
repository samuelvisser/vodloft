from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from fastapi import HTTPException

from backend.api.models.custom_metadata import CustomMetadataAPIUpdate
from backend.db.models import Collection
from backend.services.change_preview import ChangePreview, Effects
from backend.services.collection_file_moves import preview_settings_change
from backend.services.movie_file_moves import preview_movie_change
from backend.db.models.Metadata import Metadata
from backend.db.models.media_item import Movie
from backend.utils.custom_metadata import (
    CUSTOM_METADATA_DB_PREFIX,
    CUSTOM_METADATA_KEY_MAX_LENGTH,
    CUSTOM_METADATA_KEY_PATTERN,
    CustomMetadataScope,
    custom_metadata_storage_key,
    get_custom_metadata,
    replace_custom_metadata,
)


_PARENT_TABLE_BY_SCOPE: dict[CustomMetadataScope, str] = {
    "collection": Collection.__tablename__,
    "movie": Movie.__tablename__,
}


def get_custom_metadata_fields(
    session: Session,
    scope: CustomMetadataScope,
) -> list[str]:
    """Return every valid shared custom metadata field for one media scope."""
    parent_table = _PARENT_TABLE_BY_SCOPE[scope]
    custom_key = func.substr(
        Metadata.key,
        len(CUSTOM_METADATA_DB_PREFIX) + 1,
    )
    return [
        str(key)
        for key in session.scalars(
            select(custom_key)
            .where(
                Metadata.parent_table == parent_table,
                Metadata.key.like(f"{CUSTOM_METADATA_DB_PREFIX}%"),
                func.length(custom_key).between(
                    1,
                    CUSTOM_METADATA_KEY_MAX_LENGTH,
                ),
                custom_key.regexp_match(CUSTOM_METADATA_KEY_PATTERN.pattern),
            )
            .distinct()
            .order_by(custom_key)
        )
    ]


def remove_shared_custom_metadata_fields(
    session: Session,
    resource: Collection | Movie,
    *,
    parent_table: str,
    fields: list[str],
) -> None:
    """Delete fields and all of their values for one metadata owner type."""
    if not fields:
        return

    storage_keys = [custom_metadata_storage_key(key) for key in fields]
    session.execute(
        delete(Metadata).where(
            Metadata.parent_table == parent_table,
            Metadata.key.in_(storage_keys),
        )
    )
    session.flush()
    # HasMetadataMixin uses a selectin-loaded collection. Reload the current
    # resource before replacing its remaining values so globally deleted rows
    # cannot be reintroduced from a stale relationship collection.
    session.expire(resource, ["meta_items"])
    if parent_table == Collection.__tablename__:
        # Removing a shared field can change every collection's output directory.
        from backend.services.collection_assets import request_collection_asset_reconciliation
        request_collection_asset_reconciliation(session)


def collection_of(session: Session, collection_slug: str) -> Collection:
    collection = session.query(Collection).filter_by(slug=collection_slug).one_or_none()
    if collection is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    return collection


def preview_collection_metadata(session: Session, collection_slug: str, body: CustomMetadataAPIUpdate) -> ChangePreview:
    """What saving ``body`` moves. Changes the collections in ``session`` to work it out: the caller rolls it back."""
    collection = collection_of(session, collection_slug)
    others = collections_with_fields(session, body.removed_fields, besides=collection)
    removed = set(body.removed_fields)

    def change() -> None:
        for other in others:
            replace_custom_metadata(other, {
                key: value for key, value in get_custom_metadata(other).items() if key not in removed
            })
        replace_custom_metadata(collection, body.custom_metadata)

    return preview_settings_change(session, [collection, *others], change)


def collections_with_fields(session: Session, fields: list[str], *, besides: Collection) -> list[Collection]:
    """The collections other than ``besides`` that have a value for any of the custom metadata ``fields``."""
    if not fields:
        return []
    keys = [custom_metadata_storage_key(key) for key in fields]
    return list(session.scalars(
        select(Collection).where(
            Collection.id != besides.id,
            Collection.id.in_(select(Metadata.parent_id).where(
                Metadata.parent_table == Collection.__tablename__, Metadata.key.in_(keys),
            )),
        ).order_by(Collection.id)
    ))


def movie_of(session: Session, movie_slug: str) -> Movie:
    movie = session.query(Movie).filter_by(slug=movie_slug).one_or_none()
    if movie is None:
        raise HTTPException(status_code=404, detail="Movie not found")
    return movie


def preview_movie_metadata(session: Session, movie_slug: str, body: CustomMetadataAPIUpdate) -> ChangePreview:
    """What saving ``body`` moves. Changes the movies in ``session`` to work it out: the caller rolls it back."""
    movie = movie_of(session, movie_slug)
    others = movies_with_fields(session, body.removed_fields, besides=movie)
    removed = set(body.removed_fields)
    previews = [
        preview_movie_change(session, other, lambda other=other: replace_custom_metadata(other, {
            key: value for key, value in get_custom_metadata(other).items() if key not in removed
        }))
        for other in others
    ]
    previews.insert(0, preview_movie_change(session, movie, lambda: replace_custom_metadata(movie, body.custom_metadata)))
    causes = {cause.key: cause for preview in previews for cause in preview.causes}
    return ChangePreview(
        effects=Effects(renamed=[files for preview in previews for files in preview.effects.renamed]),
        causes=list(causes.values()),
    )


def movies_with_fields(session: Session, fields: list[str], *, besides: Movie) -> list[Movie]:
    """The movies other than ``besides`` that have a value for any of the custom metadata ``fields``."""
    if not fields:
        return []
    keys = [custom_metadata_storage_key(key) for key in fields]
    return list(session.scalars(
        select(Movie).where(
            Movie.id != besides.id,
            Movie.id.in_(select(Metadata.parent_id).where(
                Metadata.parent_table == Movie.__tablename__, Metadata.key.in_(keys),
            )),
        ).order_by(Movie.id)
    ))
