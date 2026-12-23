"""VODLoft's demo mode: a public VODLoft that downloads nothing and starts over every hour.

Only the environment turns it on (``VL_DEMO_MODE=true``), never a setting, so nobody can turn it off from the
demo's own pages.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from functools import cache

DEMO_MODE_VARIABLE = "VL_DEMO_MODE"

RESET_INTERVAL = timedelta(hours=1)
"""How often the demo starts over, on the hour."""

FETCH_LIMIT_BYTES = 50 * 1000 ** 3
"""How much the demo may fetch and write between two resets: pictures, test files and whatever else it keeps, so
nobody can fill its disk or keep its connection busy on purpose."""

FETCH_LIMIT_MESSAGE = (
    "The VODLoft demo has fetched as much as it may this hour (50 GB). It starts over on the hour, and then this "
    "works again."
)


@cache
def demo_mode() -> bool:
    """Whether this VODLoft is the public demo. It is read once: the environment does not change while it runs."""
    return os.environ.get(DEMO_MODE_VARIABLE, "").strip().lower() in ("1", "true", "yes", "on")


def next_reset(now: datetime | None = None) -> datetime:
    """When the demo starts over next: the next whole hour, in UTC."""
    now = now or datetime.now(timezone.utc)
    hour = now.replace(minute=0, second=0, microsecond=0)
    return hour + RESET_INTERVAL
