from __future__ import annotations

from typing import Literal, Optional

from pydantic import Field

from backend.api.models.stream_profile_fields import StreamProfileFieldsIn, StreamProfileFieldsOut
from backend.api.models.stream_profile_site import RssStreamSiteSettingsIn
from backend.types.stream_profile_types import StreamProfileType


# ---------- Strict input (create/update) ----------
class _RssStreamProfileAPIBaseIn(StreamProfileFieldsIn):
    sites: list[RssStreamSiteSettingsIn]


class RssStreamProfileAPICreate(_RssStreamProfileAPIBaseIn):
    """Request body for creating an RSS stream profile.

    ``feed_url`` is optional: leave it unset (or blank) to have VODLoft
    generate one automatically from the request host and the profile's
    secret token. It can always be edited afterwards.
    """

    collection_id: int
    feed_url: Optional[str] = None


class RssStreamProfileAPIUpdate(_RssStreamProfileAPIBaseIn):
    """Request body for updating an RSS stream profile."""

    feed_url: str = Field(min_length=1)


# ---------- Lenient output (read) ----------
class RssStreamProfileAPIRead(StreamProfileFieldsOut):
    """Response body for an RSS stream profile."""

    type: Literal["rss"] = StreamProfileType.RSS.value
    feed_url: str
