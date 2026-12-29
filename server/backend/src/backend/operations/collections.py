from __future__ import annotations

from collections.abc import Sequence

from backend.db.models import Episode, Collection
from backend.services.metadata_refresh import metadata_refresh_kwargs
from sources import Feature, get_source
from task_manager.scheduler.operation_factory import OperationDefinition
from task_manager.scheduler.operations import OperationTargetSpec
from task_manager.scheduler.types import OperationSource


_FETCH_EPISODES_TASK_KEY = "fetch_new_episodes"
_RESCAN_QUICK_CHECKED_TASK_KEY = "rescan_quick_checked_collections"
_REFRESH_METADATA_TASK_KEY = "refresh_episode_metadata"
_RENAME_FILE_TASK_KEY = "rename_collection_profile_files"
_DELETE_DOWNLOADS_TASK_KEY = "delete_collection_downloads_worker"
_SCAN_EXISTING_FILES_TASK_KEY = "scan_existing_files"
_CHANGE_IDENTIFICATION_TASK_KEY = "change_collection_identification"
_REMOVE_LEFT_EPISODES_TASK_KEY = "remove_left_episodes"
_JOIN_CREATOR_TASK_KEY = "join_collection_creator"


class _CollectionOperation(OperationDefinition[Collection]):
    resource_type = "collection"

    def context(self) -> dict[str, object]:
        return {
            "collection_slug": self.resource.slug,
            "collection_title": self.resource.title,
            # Names what the operation counts in the collection's words, such as tracks.
            "collection_type": self.resource.type,
        }


class CollectionIndexOperation(_CollectionOperation):
    kind = "collection.index"
    task = _FETCH_EPISODES_TASK_KEY

    def task_kwargs(self) -> dict[str, object]:
        return {"initial_index": True}


class CollectionSyncOperation(_CollectionOperation):
    """Sync now: the scan the regular checks give this collection, run for it alone."""

    kind = "collection.sync"

    def __init__(self, collection: Collection, *, by_user: bool = False, **kwargs) -> None:
        super().__init__(collection, **kwargs)
        self.by_user = by_user
        """The user's own change to the collection asked for it, such as saving its Seasons dialog."""

    def task_kwargs(self) -> dict[str, object]:
        return {"by_user": True} if self.by_user else {}

    @property
    def task(self) -> str:  # type: ignore[override]
        # Collections with quick checks are only listed in full by their daily re-scan, which also refreshes their
        # episodes' titles and thumbnails; the others by the regular search for new episodes.
        if get_source(self.resource.source_key).has(Feature.QUICK_CHECK):
            return _RESCAN_QUICK_CHECKED_TASK_KEY
        return _FETCH_EPISODES_TASK_KEY


class CollectionDownloadAllOperation(_CollectionOperation):
    kind = "collection.download_all"

    def __init__(self, collection: Collection, *, local_media_profile_id: int, download_count: int) -> None:
        super().__init__(collection)
        self.local_media_profile_id = local_media_profile_id
        self.download_count = download_count

    def context(self) -> dict[str, object]:
        return {
            **super().context(),
            "local_media_profile_id": self.local_media_profile_id,
            "downloads_requested": self.download_count,
        }


class CollectionMetadataRefreshOperation(_CollectionOperation):
    """Refresh info of every episode, which writes what VODLoft knows then into the episodes' downloaded files of
    every Local Media Profile, or of one, when ``write_files``."""

    kind = "collection.refresh_metadata"

    def __init__(
            self, collection: Collection, episodes: Sequence[Episode], *, write_files: bool = False,
            local_media_profile_id: int | None = None,
    ) -> None:
        super().__init__(collection)
        self.episodes = tuple(episodes)
        self.write_files = write_files
        self.local_media_profile_id = local_media_profile_id

    def targets(self) -> tuple[OperationTargetSpec, ...]:
        return tuple(
            OperationTargetSpec(
                task_key=_REFRESH_METADATA_TASK_KEY,
                resource_type="episode",
                resource_id=episode.id,
                task_kwargs=metadata_refresh_kwargs(self.write_files, self.local_media_profile_id),
                slot_key=f"episode:{episode.id}",
            )
            for episode in self.episodes
        )

    def context(self) -> dict[str, object]:
        return {
            **super().context(),
            "episodes_requested": len(self.episodes),
        }


class CollectionFileRenameOperation(_CollectionOperation):
    kind = "collection.rename_files"

    def __init__(
        self,
        collection: Collection,
        *,
        local_media_profile_ids: Sequence[int],
        season_folders: bool = True,
        episode_ids: Sequence[int] | None = None,
        rewrite_metadata: bool = False,
        source: str = OperationSource.UI.value,
    ) -> None:
        super().__init__(collection, source=source)
        self.local_media_profile_ids = tuple(
            dict.fromkeys(int(profile_id) for profile_id in local_media_profile_ids)
        )
        self.season_folders = season_folders
        self.episode_ids = list(episode_ids) if episode_ids is not None else None
        self.rewrite_metadata = rewrite_metadata

    def targets(self) -> tuple[OperationTargetSpec, ...]:
        return tuple(
            OperationTargetSpec(
                task_key=_RENAME_FILE_TASK_KEY,
                resource_type="collection",
                resource_id=self.resource.id,
                task_kwargs={
                    "local_media_profile_id": profile_id, "season_folders": self.season_folders,
                    **({"episode_ids": self.episode_ids} if self.episode_ids is not None else {}),
                    **({"rewrite_metadata": True} if self.rewrite_metadata else {}),
                },
                slot_key=f"profile:{profile_id}",
            )
            for profile_id in self.local_media_profile_ids
        )

    def context(self) -> dict[str, object]:
        return {
            **super().context(),
            "local_media_profiles_requested": len(self.local_media_profile_ids),
        }



class CollectionIdentificationChangeOperation(_CollectionOperation):
    """Change episode identification: the collection's episodes take their new numbers, then each Local Media
    Profile's files move to their new names and get their new metadata, all in one task so its progress shows."""

    kind = "collection.change_identification"
    # The episodes have their new numbers before the files move, so stopping halfway leaves them out of step.
    cancelable = False
    task = _CHANGE_IDENTIFICATION_TASK_KEY

    def __init__(self, collection: Collection, *, episode_identifier: str, episode_order: str | None) -> None:
        super().__init__(collection)
        self.episode_identifier = episode_identifier
        self.episode_order = episode_order

    def task_kwargs(self) -> dict[str, object]:
        return {"episode_identifier": self.episode_identifier, "episode_order": self.episode_order}

    def context(self) -> dict[str, object]:
        return {
            **super().context(),
            "episode_identifier": self.episode_identifier,
            "previous_episode_identifier": self.resource.episode_identifier,
        }


class CollectionRenumberOperation(_CollectionOperation):
    """Number again: after episodes moved within the collection, such as to the season of a list, its episodes take
    their numbers again the way it numbers them, unless the user said not to, then each Local Media
    Profile's files move to their new names and get their new metadata. The same task as changing the identification."""

    kind = "collection.renumber"
    # The episodes have their new numbers before the files move, so stopping halfway leaves them out of step.
    cancelable = False
    task = _CHANGE_IDENTIFICATION_TASK_KEY

    def __init__(
            self, collection: Collection, *, renumber: bool, work_weight: float | None = None,
    ) -> None:
        super().__init__(collection, work_weight=work_weight)
        self.renumber = renumber

    def task_kwargs(self) -> dict[str, object]:
        return {"episode_identifier": self.resource.episode_identifier, "episode_order": None, "renumber": self.renumber}

    def context(self) -> dict[str, object]:
        return {**super().context(), "renumber": self.renumber}


class CollectionRemoveLeftEpisodesOperation(_CollectionOperation):
    """Let the episodes go that left the collection with their downloaded files: the files first, then the episodes,
    as after the user chose to let them go in the Seasons dialog or on Home."""

    kind = "collection.remove_left_episodes"
    task = _REMOVE_LEFT_EPISODES_TASK_KEY


class CollectionJoinCreatorOperation(_CollectionOperation):
    """Group a collection that was just added under the creator behind its link, adding the creator when they are not
    in the Library. Asking the Site who that is takes a while, so adding the collection never waits for it."""

    kind = "collection.join_creator"
    task = _JOIN_CREATOR_TASK_KEY

    def __init__(self, collection: Collection, *, added_by_id: int | None = None, **kwargs) -> None:
        super().__init__(collection, **kwargs)
        self.added_by_id = added_by_id

    def task_kwargs(self) -> dict[str, object]:
        return {"added_by_id": self.added_by_id}


class _CollectionDownloadMaintenanceOperation(_CollectionOperation):
    def __init__(
        self,
        collection: Collection,
        *,
        local_media_profile_id: int | None,
        selected_profile_count: int,
    ) -> None:
        super().__init__(collection)
        self.local_media_profile_id = local_media_profile_id
        self.selected_profile_count = selected_profile_count

    def task_kwargs(self) -> dict[str, object]:
        return {"local_media_profile_id": self.local_media_profile_id}

    def context(self) -> dict[str, object]:
        return {
            **super().context(),
            "local_media_profiles_requested": self.selected_profile_count,
        }


class CollectionDeleteDownloadsOperation(_CollectionDownloadMaintenanceOperation):
    kind = "collection.delete_downloads"
    task = _DELETE_DOWNLOADS_TASK_KEY

    def __init__(
        self,
        collection: Collection,
        *,
        local_media_profile_id: int | None,
        selected_profile_count: int,
        disabled_profile_count: int,
        selected_media_download_ids: Sequence[int] | None = None,
    ) -> None:
        super().__init__(
            collection,
            local_media_profile_id=local_media_profile_id,
            selected_profile_count=selected_profile_count,
        )
        self.disabled_profile_count = disabled_profile_count
        # None preserves the existing unfiltered collection-wide behavior. An empty
        # tuple is a valid filtered request with no matching downloads.
        self.selected_media_download_ids = (
            tuple(selected_media_download_ids)
            if selected_media_download_ids is not None else None
        )

    def task_kwargs(self) -> dict[str, object]:
        return {
            **super().task_kwargs(),
            "download_profiles_disabled": self.disabled_profile_count,
            **(
                {"selected_media_download_ids": list(self.selected_media_download_ids)}
                if self.selected_media_download_ids is not None else {}
            ),
        }


class CollectionRedownloadOperation(_CollectionDownloadMaintenanceOperation):
    kind = "collection.redownload_episodes"
    request_priority = "bulk"

    def __init__(
        self,
        collection: Collection,
        *,
        local_media_profile_id: int | None,
        selected_profile_count: int,
        download_count: int,
    ) -> None:
        super().__init__(
            collection,
            local_media_profile_id=local_media_profile_id,
            selected_profile_count=selected_profile_count,
        )
        self.download_count = int(download_count)

    def context(self) -> dict[str, object]:
        return {
            **super().context(),
            "downloads_requested": self.download_count,
        }


class CollectionExistingFilesScanOperation(_CollectionOperation):
    kind = "collection.scan_existing_files"
    task = _SCAN_EXISTING_FILES_TASK_KEY

    def __init__(self, collection: Collection, *, local_media_profile_id: int) -> None:
        super().__init__(collection)
        self.local_media_profile_id = int(local_media_profile_id)

    def task_kwargs(self) -> dict[str, object]:
        return {"local_media_profile_id": self.local_media_profile_id}

    def context(self) -> dict[str, object]:
        return {**super().context(), "local_media_profile_id": self.local_media_profile_id}
