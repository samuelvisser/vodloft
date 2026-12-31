"""Why the public demo keeps something as it is: one sentence for each part of VODLoft a visitor can't change there.

The API refuses with these words, and the UI shows the same words on each control it locks, so a visitor reads why
before trying."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DemoLocks:
    settings: str = "Settings can't be changed in the VODLoft demo."
    accounts: str = "Accounts and passwords can't be changed in the VODLoft demo."
    sign_ins: str = "The VODLoft demo keeps no sign-ins, cookies or API keys: it downloads nothing from a Site."
    notifications: str = "The VODLoft demo sends no notifications."
    ytdlp: str = "The VODLoft demo keeps the yt-dlp it came with, and its own options for it."
    start_over: str = "The VODLoft demo starts over by itself every hour."
    uploads: str = "Nothing can be uploaded to the VODLoft demo, so importing from another program is off."
    logs: str = "The VODLoft demo's log is kept for its server."
    schedules: str = "When VODLoft checks and runs its tasks can't be changed in the VODLoft demo."
    output_paths: str = (
        "Where files end up can't be changed in the VODLoft demo, so its Local Media Profiles keep their output paths "
        "and no new ones can be added."
    )


DEMO_LOCKS = DemoLocks()
