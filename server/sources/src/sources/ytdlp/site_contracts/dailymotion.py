from ...contract import ListOrder
from .other_sites import OtherSites


class Dailymotion(OtherSites):
    key, name = "dailymotion", "Dailymotion"
    initials = "DM"
    domains = ("dailymotion.com", "dai.ly")
    pitch = "Channels, playlists and videos"
    icon = "fab:dailymotion"
    # Its playlists keep an order of their own, the first first. A channel's page is a channel's, not a list.
    list_order = ListOrder.OLDEST_FIRST
    # Dailymotion's public API finds channels and videos by name, for free and without a key. VODLoft doesn't search
    # playlists: the API only searches them for a signed-in user.
    searchable = True
    search_note = "Dailymotion's search finds channels and videos, not playlists. To add a playlist, paste its link on Add media."
