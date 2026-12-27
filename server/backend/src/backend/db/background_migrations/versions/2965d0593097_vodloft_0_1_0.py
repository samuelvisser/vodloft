"""VODLoft 0.1.0's background migrations, folded into one.

VODLoft 0.1.0 shipped four background migrations: WireLoft's three (new episode numbers for older Daily Wire
episodes, square show pictures and the renamed episode download delay setting) and one that renamed WireLoft's files,
keyring entries and secret key file to VODLoft's names. They only ever changed a WireLoft installation that VODLoft
took over in place, which VODLoft no longer does: the WireLoft importer reads a WireLoft database instead, after
WireLoft has finished its own background updates. A database VODLoft created is past all four, so there is nothing
left for them to do.

It keeps the revision of the last of the four, so every database that reached it is already up to date.
"""

from __future__ import annotations

revision = "2965d0593097"
down_revision = None
title = "VODLoft 0.1.0"


async def migrate(context) -> None:
    pass
