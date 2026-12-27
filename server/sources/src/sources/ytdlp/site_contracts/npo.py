from __future__ import annotations

from ...contract import (
    MAIN_TAG, Access, DownloadOptions, EpisodeTag, Names, ProfileSeasons, SiteSetting, SiteSettings, UpgradeChecks,
    UpgradeImprovement,
)
from .other_sites import OtherSites

NPO_PLUS = Access("npo_plus", "NPO Plus", "Only NPO Plus subscribers can watch this.")


class NpoStart(OtherSites):
    key = "npo"
    name = "NPO Start"
    # A custom icon in VODLoft's Font Awesome Kit: NPO's diamond logo.
    icon = "fak:npo-start"
    initials = "NP"
    domains = ("npo.nl",)
    pitch = "Programmes from the Dutch public broadcasters"
    accesses = (NPO_PLUS,)
    # npo.nl's own API finds its series and programmes by name.
    searchable = True
    # A collection is a series, with the seasons NPO Start gives it; a new Download Profile picks the newest.
    channel_collection_names = Names("series", "series")
    list_collection_names = Names("series", "series")
    profile_seasons = ProfileSeasons.NEWEST
    # Its programme pages only tell the length, which is all the upgrade check can compare.
    upgrade_checks = UpgradeChecks((UpgradeImprovement.LENGTH,))
    # Its streams download with yt-dlp, which chooses among their versions. They have no subtitles or chapters.
    downloads = DownloadOptions(quality_choices=True, info_file=True)
    settings = SiteSettings(hides=frozenset({SiteSetting.AUTO_SUBTITLES}))
    # Its programmes are broadcast episodes.
    episode_tags = (EpisodeTag(MAIN_TAG, "Episode", "An episode of the collection", Names("episode", "episodes"), main=True),)
    cookies_help = (
        "Sign in with your NPO account to download programmes that need NPO Plus. Sign in on npo.nl in a "
        "private browser window, export a cookies.txt file for npo.nl, choose it here, and then close that "
        "window without signing out. VODLoft keeps the sign-in fresh by itself and never sees your password. "
        "Programmes protected by DRM still can't be downloaded."
    )
