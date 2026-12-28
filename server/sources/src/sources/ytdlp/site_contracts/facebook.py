import re

from .other_sites import OtherSites


class Facebook(OtherSites):
    key, name = "facebook", "Facebook"
    initials = "FB"
    domains = ("facebook.com", "fb.watch")
    pitch = "Pages and their videos"
    icon = "fab:facebook"
    # A video without a title of its own, such as a reel, gets the page's title from yt-dlp: "Facebook",
    # "<account> on Reels" (after its reactions and shares) or "Facebook video #<id>". What it is about is in its
    # caption. Videos with a real title keep it.
    stand_in_titles = re.compile(r"Facebook|Facebook video #\d+|(?:.* \| )?.+ on Reels")
