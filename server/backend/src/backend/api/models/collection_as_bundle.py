from __future__ import annotations
from typing import Literal, Union, Optional
from pydantic import Field, model_validator

from backend.api.models.base import RequestBase
from backend.api.models.download_profile import DownloadProfileAPICreateBundle
from backend.api.models.collection_local_media_profile import CollectionLocalMediaProfileAPICreate
from backend.api.models.rss_stream_profile import RssStreamProfileAPICreate
from backend.api.models.existing_files import ExistingFilesSetup
from backend.api.models.season import SeasonAPIRequestDetached
from backend.api.models.collection import CollectionAPICreate
from backend.types.stream_profile_types import StreamProfileScope


class CollectionLocalMediaProfileCreateNew(CollectionLocalMediaProfileAPICreate):
    op: Literal["create_new"] = "create_new"


class CollectionLocalMediaProfileUseExisting(RequestBase):
    """Use an existing profile as it is: the wizard never changes a profile other collections share."""
    op: Literal["use_existing"] = "use_existing"
    slug: str


CollectionLocalMediaProfileAPIChoice = Union[
    CollectionLocalMediaProfileCreateNew,
    CollectionLocalMediaProfileUseExisting,
]


class RssStreamProfileCreateInBundle(RssStreamProfileAPICreate):
    """A feed of the collection being added, which has no id yet."""

    scope: Literal[StreamProfileScope.COLLECTION] = StreamProfileScope.COLLECTION

    @model_validator(mode="after")
    def _scope_needs_its_collections(self):
        return self


class CollectionBundleCreator(RequestBase):
    """The creator the new collection joins: one in the Library by ``creator_slug``, or without it the creator behind
    the collection's link, whom VODLoft finds and adds in the background."""
    creator_slug: Optional[str] = Field(default=None, max_length=255)


class CollectionAPICreateBundle(RequestBase):
    collection: CollectionAPICreate
    seasons: list[SeasonAPIRequestDetached]
    local_media_profile: Optional[CollectionLocalMediaProfileAPIChoice] = Field(default=None, discriminator="op")
    download_profile: Optional[DownloadProfileAPICreateBundle] = None
    stream_profile: Optional[RssStreamProfileCreateInBundle] = None
    existing_files: Optional[ExistingFilesSetup] = None
    """Match the files in this folder once the episodes are indexed; the Download Profile waits for it."""
    creator: Optional[CollectionBundleCreator] = None
    """Group the collection under a creator; adding it never waits for the creator behind its link to be found."""
