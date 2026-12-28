"""Sites whose own contract only names them the way most people know them."""
from .other_sites import OtherSites


class BBC(OtherSites):
    key, name = "bbc", "BBC"
    initials = "BB"
    domains = ("bbc.co.uk", "bbc.com")
    pitch = "Programmes and clips from BBC iPlayer"


class Bilibili(OtherSites):
    key, name = "bilibili", "Bilibili"
    initials = "BL"
    domains = ("bilibili.com", "b23.tv")
    pitch = "Channels, collections and videos"
    icon = "fab:bilibili"


class BitChute(OtherSites):
    key, name = "bitchute", "BitChute"
    initials = "BT"
    domains = ("bitchute.com",)
    pitch = "Channels and videos"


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


class Reddit(OtherSites):
    key, name = "reddit", "Reddit"
    initials = "RD"
    domains = ("reddit.com", "redd.it")
    pitch = "Videos from posts"
    icon = "fab:reddit"


class Vimeo(OtherSites):
    key, name = "vimeo", "Vimeo"
    initials = "VM"
    domains = ("vimeo.com",)
    icon = "fab:vimeo-v"
    pitch = "Channels, showcases and videos"


NAMED = (BBC, Bilibili, BitChute, Facebook, Reddit, Vimeo)
