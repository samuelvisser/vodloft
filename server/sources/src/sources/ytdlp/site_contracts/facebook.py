import re

from .other_sites import OtherSites


class Facebook(OtherSites):
    key, name = "facebook", "Facebook"
    initials = "FB"
    domains = ("facebook.com", "fb.watch")
    pitch = "Pages and their videos"
    icon = "fab:facebook"
    # Facebook's pictures only show on Facebook itself, and their links expire.
    copy_pictures = True
    # A video without a title of its own, such as a reel or a past live video, gets a stand-in from yt-dlp: the
    # page's title ("Facebook", "Facebook Live", "Facebook Watch", "<account> on Reels" after its reactions and
    # shares), "video by <account>" or "Facebook video #<id>". What it is about is in its caption. Videos with a
    # real title keep it.
    stand_in_titles = re.compile(
        r"(?:.* \| )?(?:Facebook(?: Live| Watch| Reels| video #\d+)?|video by .+|.+ on Reels)", re.IGNORECASE,
    )
