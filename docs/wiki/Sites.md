# Sites

A **site** is a website you add media from, such as YouTube, Twitch, SoundCloud or Vimeo. VODLoft works with YouTube and [well over a thousand other sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md), and often with a plain page that has one video on it too. Whatever the site, everything after adding works the same: profiles, file naming, metadata, artwork, NFO files and feeds.

## Best supported sites

VODLoft is more than a front end for yt-dlp. Many popular sites have their own support in VODLoft, made to fit how
that site works: VODLoft uses the site's own words for its creators, lists and episodes (artists and albums on
SoundCloud, hosts and shows on The Daily Wire), tells its kinds of video apart (Shorts, livestreams, clips), and knows
its sign-in, its members-only levels, its video qualities and its search. Two sites go further still: VODLoft talks to
The Daily Wire directly, separate from yt-dlp, and finds NPO Start's programmes itself before yt-dlp downloads them.

| Site | What VODLoft does for it |
|---|---|
| The Daily Wire | Its own built-in support (see [[The-Daily-Wire]]): sign in with your account, members-only episodes your membership covers, live episodes, movies and their extras, browsing the catalogue, and feeds that stream without downloading |
| NPO Start | Its own built-in support for finding programmes, which yt-dlp then downloads: programmes from the Dutch public broadcasters, search, and NPO Plus programmes with your sign-in |
| YouTube | Shorts and livestreams told apart, members-only and Premium videos recognised, search, SponsorBlock, feeds that stream without downloading, and much faster checks with a YouTube Data API key |
| Twitch | Past broadcasts, clips and playlists, sign-in like Twitch's TV app for subscriber-only videos, channel search, and it knows Twitch deletes past broadcasts after 7 to 60 days |
| SoundCloud and Bandcamp | Music collections of artists, albums, playlists and singles, in sound only. SoundCloud adds search and sign-in |
| Patreon | Creators' posts and playlists, with each creator's patron tiers |
| Nebula, CuriosityStream and Dropout | Sign in with your subscription. Nebula adds search |
| Niconico | Search, members-only and Premium videos, and sign-in |
| TikTok, Instagram and X | Episodes named after their caption instead of "Video by…", and TikTok accounts as creators |
| Dailymotion, Kick, Odysee and PeerTube | Search on **Add media** |
| Floatplane and Rumble | Creators' channels, with Floatplane's subscriber-only videos marked as such |

Every other site yt-dlp supports, well over a thousand, works too, and so does a plain page with one video on it more
often than not.

## Your sites

VODLoft keeps a list of the sites you use. You pick them in the [[First-Run-Setup]], and a site is added by itself when you add something from it. **Settings → Sites** lists them under **Authentication**, where you can also add one ahead of time: paste a link to a channel or video on that site and choose **Add site**. A link to a site's home page is often not enough for VODLoft to tell which site it is.

Settings and features that are only about one site only show while that site is in your list. With only YouTube, for example, you never see Twitch's settings, and the YouTube API quota settings only show while YouTube is there. Most people only use YouTube, and VODLoft works just as well with a single site.

A site that has nothing in your Library can be removed with the trash button on its row. VODLoft always keeps at least one site.

## What each site can do

Every site can add single videos, and most can add channels and playlists as collections. Some sites can do more:

| What | Sites |
|---|---|
| Search by name on **Add media** | YouTube, Twitch, SoundCloud, Dailymotion, Kick, Nebula, Odysee, PeerTube, Niconico, NPO Start |
| Browse a catalogue | The Daily Wire |
| Sign in with your account | The Daily Wire, Twitch, Nebula, CuriosityStream, Dropout, Niconico, SoundCloud |
| Sign in with a cookies file | Every site |
| Stream in feeds without downloading | YouTube and The Daily Wire. Feeds of other sites serve downloaded files. |
| Upcoming streams and premieres | YouTube and every other site that announces them, plus The Daily Wire's live episodes |
| Movies and movie extras | The Daily Wire |
| An API key that makes the site faster | YouTube (see [[Settings#youtube-data-api-key]]) |
| SponsorBlock | YouTube |

**Settings → Sites** shows a badge per site with whether it is signed in. What a site calls things follows the site: channels on YouTube, artists and albums on SoundCloud, hosts and shows on The Daily Wire.

### YouTube and most other sites

YouTube and most other sites are fetched with [yt-dlp](https://github.com/yt-dlp/yt-dlp), a well-known open-source downloader. A channel or playlist becomes a collection, and a link to one video becomes a single video under **Videos** in the Library. See [[Collections-and-Library#youtube-channels-and-playlists]].

Sites change often, and yt-dlp has to keep up. VODLoft updates yt-dlp once a week, and **Update now** on the yt-dlp card under **Settings → Sites** does it straight away. That is the first thing to try when a site stops working. See [[Settings#yt-dlp]].

Some sites give their videos no real title. Instagram calls every post "Video by" its account, and TikTok and X use the start of the caption, hashtags and all. VODLoft names each of their videos, in a collection or added on its own, after the first line of its description instead. The name stops before the first hashtag, mention or link, and runs from 10 to 60 characters, ending on a whole word. When the description has too little for that, the video keeps the site's own title. Facebook gives most of its videos real titles, so only a video it has no title for, such as a reel or a past live video it just calls "Facebook" or "Facebook Live", is named after its description. A Quick Download keeps the site's title.

## Adding media by link

Paste a link on the **Add media** page. VODLoft finds the site it comes from and shows a preview. Nothing is added until you continue.

- A link to a page yt-dlp knows no site for is labelled **Other sites · best effort**. VODLoft looks for a video on the page, which often works for a plain page with one video, but not always.
- A page that plays one video from another site, such as a film's website with a Vimeo player that opens when you click, is recognised by that video, even when the player only appears on a click.
- A share link, such as `on.soundcloud.com/…` or `youtu.be/…`, works like the full link it stands for.

yt-dlp may sometimes have broken, incomplete or no support for sites. VODLoft therefore has its own built-in support for some sites. Today that is
The Daily Wire (dailywire.com), which VODLoft fetches and downloads without yt-dlp, and NPO Start (npo.nl), whose programmes VODLoft finds itself and
then downloads with yt-dlp. If such a site is also supported by yt-dlp, **Look up with** appears and allows you to choose what
service to use to fetch from this site. **Which Source to ask first** under **Settings → Sites** changes the default for that site. A collection keeps fetching the way it was added.

## Searching

Under **Or browse** on the Add media page, every site you added that can search has a **Search** button, such as **Search YouTube**. Results are channels, playlists or albums and videos, as the site has them. Picking a channel or playlist continues to the Add Collection wizard, or opens the collection when it is already in your Library; picking a video adds it under **Videos**.

Most searches go as you type. YouTube and SoundCloud search when you press **Search** or Enter, because each YouTube search costs YouTube API quota. Twitch's search needs a free Twitch application, set up on Twitch's row under **Settings → Sites → Authentication**. Some sites' searches can't find everything, such as Kick's, which only finds channels: the search page says so above the results. See [[Collections-and-Library#searching-a-site]].

## Signing in

Signing in is optional. It is only needed for content that needs an account, such as members-only or age-restricted videos, and on YouTube an API key makes VODLoft much faster. Everything is set up per site, under **Settings → Sites → Authentication**. See [[Settings#authentication]].

VODLoft never gets past a site's access checks, memberships or DRM. It only reaches what your own account can watch.

## Media protected by DRM

VODLoft never downloads media protected by DRM, on any site, and does not try to get around it.

Protected media is still listed, so you can see everything a collection contains. It carries a **DRM** badge, and its page says "Protected by DRM, cannot be downloaded" where the download controls would be. Download Profiles skip it, and a download that fails because of DRM is marked the same way and not retried.

## Not in this version

- Streaming in feeds without downloading, for sites other than YouTube and The Daily Wire. Their stream links expire, so their feeds serve downloaded files only.
- Moving a collection to another way of fetching its site.
