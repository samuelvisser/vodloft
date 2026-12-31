from dataclasses import replace

from ...contract import UpgradeChecks, UpgradeImprovement
from .other_sites import OtherSites


class Instagram(OtherSites):
    key = "instagram"
    name = "Instagram"
    initials = "IG"
    domains = ("instagram.com",)
    pitch = "Posts and reels"
    icon = "fab:instagram"
    # yt-dlp titles a post "Video by <account>"; what it is about is in its caption.
    titles_from_description = True
    # yt-dlp downloads single posts and reels; it can't list an account's posts, so Instagram has no creators.
    # Instagram has no subtitles, and keeps its videos at 1080p at most.
    # Instagram's pictures only show on Instagram itself, and their links expire.
    copy_pictures = True
    downloads = replace(OtherSites.downloads, video_heights=(360, 480, 720, 1080), subtitles=False)
    upgrade_checks = UpgradeChecks((UpgradeImprovement.RESOLUTION, UpgradeImprovement.CODEC, UpgradeImprovement.LENGTH))
    links_note = "VODLoft can add single Instagram posts and reels, but not Instagram accounts."
    cookies_help = (
        "Instagram soon stops answering a server that is not signed in, and only shows some posts to signed-in "
        "viewers. Export a cookies.txt file from a browser where you are signed in on instagram.com, preferably "
        "with an account you don't mind losing, and choose it here."
    )
