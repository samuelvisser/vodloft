"""Group a collection that was just added under the creator behind its link, as Add to creator does, once the Site
has said who that is. The collection is in the Library and indexing all along; the creator only groups it."""
from __future__ import annotations

from backend.db.core import get_session, run_write_transaction
from backend.db.models import Collection
from backend.services import creators
from backend.services.creator_lookup import CollectionLink, LookupPlan, look_up_collection_creator
from backend.utils.helpers import name_in_text
from task_manager.events.transactional import queue_event
from task_manager.scheduler.registry import task
from task_manager.scheduler.results import TaskResult
from task_manager.tasks.helpers.progress import report_plan


def _link(collection_id: int) -> CollectionLink | None:
    """What looking the creator up needs, or None when the collection is gone or has a creator already."""
    s = get_session()
    try:
        collection = s.get(Collection, collection_id)
        if collection is None or collection.creator_id is not None:
            return None
        creators.check_has_link(collection)
        creators.check_joins(collection)
        return CollectionLink(collection.source_key, collection.title, collection.sharing_url)
    finally:
        s.rollback()
        s.close()


@task(
    key="join_collection_creator",
    title="Add a collection to its creator",
    description="Finds the creator behind a new collection's link, adds them to the library when they are not in it "
                "yet, and groups the collection under them.",
    allowed_resource_types=("collection",),
    default_max_retries=1,
    tracks_progress=True,
)
async def join_collection_creator(
    *, resource_id: int | None = None, progress=None, added_by_id: int | None = None,
) -> TaskResult:
    if resource_id is None:
        raise ValueError("Adding a collection to its creator requires a collection resource")
    link = _link(resource_id)
    if link is None:
        return TaskResult(summary="It is in a creator already, or gone")
    details = look_up_collection_creator(link, LookupPlan(report_plan(progress)))

    def join(w) -> tuple[str, bool] | None:
        collection = w.get(Collection, resource_id)
        # The user may have put it in a creator meanwhile, or deleted it.
        if collection is None or collection.creator_id is not None:
            return None
        known = creators.account_of(w, link.source_key, details) is not None
        creator = creators.join_creator_of(w, collection, link.source_key, details, added_by_id=added_by_id)
        queue_event(w, "collection.updated", {"resource_id": resource_id, "id": resource_id})
        return creator.title, not known

    joined = run_write_transaction(join)
    if joined is None:
        return TaskResult(summary="It is in a creator already, or gone")
    title, added = joined
    return TaskResult(summary=f"added to {name_in_text(title)}" + (", new in your library" if added else ""))
