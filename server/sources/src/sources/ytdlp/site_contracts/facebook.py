import re

from .other_sites import OtherSites


class Facebook(OtherSites):
    key, name = "facebook", "Facebook"
    initials = "FB"
    domains = ("facebook.com", "fb.watch")
    pitch = "Videos and reels"
    # yt-dlp reads single videos and reels; it has no reader of a page's videos.
    links_note = "VODLoft can add single Facebook videos and reels, but not Facebook pages."
    icon = "fab:facebook"
    # Facebook's pictures only show on Facebook itself, and their links expire.
    copy_pictures = True
    # Its Share button gives links such as facebook.com/share/v/<code>/ (a video), /share/r/ (a reel) and /share/p/
    # (a post), and older shares fb.watch/<code>; each redirects to the page it stands for.
    share_paths = ("/share/",)
    share_hosts = ("fb.watch",)
    # A video without a title of its own, such as a reel, gets the page's title from yt-dlp: "Facebook",
    # "<account> on Reels" (after its reactions and shares) or "Facebook video #<id>". What it is about is in its
    # caption. Videos with a real title keep it.
    stand_in_titles = re.compile(r"Facebook|Facebook video #\d+|(?:.* \| )?.+ on Reels")
