# Collections and Library

VODLoft separates discovering media, managing it, and downloading it. Adding a collection or movie to your Library does not automatically download anything.

## Home

The Home page is the quickest way to see the state of VODLoft. It summarizes active and queued downloads, failed or problematic downloads, recent completions, Library size, and items that need attention.

Use Home when you want to know whether VODLoft is operating normally or something needs your attention.

## Add media

**Add media** in the Library takes a link to a collection, an episode, a movie or a single video. VODLoft finds the site the link comes from, and shows a preview of what is behind it. Continuing opens the normal Add Collection wizard, or the movie page, already filled in. A single video is added straight away and opens its video page. A link to an episode opens the collection it belongs to. If VODLoft can't find anything at the link, it says so instead of guessing. See [[Sites#adding-media-by-link]].

The Add Collection wizard suggests a collection type and episode identification, which you can change. It suggests **Music** for an album on YouTube Music, for a playlist or channel of a YouTube channel with releases on YouTube Music, as a music artist's has, and for anything on a music site such as Bandcamp or SoundCloud, and says why. Music is always identified by season, with each album as one. Whether its items are tracks or music videos follows from the site: sound only on Bandcamp and SoundCloud, video on YouTube.

**Add custom collection**, under **Or create a custom collection**, starts a collection of your own, without a link: give it a name, choose Podcast, Series or Music, and the Seasons window opens so you can add playlists and links from any site. See [Collections of only playlists](#collections-of-only-playlists).

## Searching a site

Under **Or browse**, the Add media page has a **Search** button for every site you added that VODLoft can search, such as **Search YouTube**, **Search Twitch** or **Search SoundCloud**. [[Sites#what-each-site-can-do]] lists them all. Picking a channel, playlist or album continues to the Add Collection wizard, or opens the collection when it is already in your Library; picking a video or track adds it under **Videos**, as if you had pasted its link.

Most sites search as you type. Some can't find everything, such as Twitch's and Kick's searches, which only find channels, and the search page then says what to paste instead. PeerTube is searched through SepiaSearch, which knows many PeerTube servers but not all of them. Twitch's search needs a free Twitch application, set up on Twitch's row under **Settings → Sites → Authentication**.

On a site with a catalogue, such as The Daily Wire, **Browse** shows it instead, with collections and movies apart.

### Search YouTube

**Search YouTube** finds channels, playlists and videos by name. Type a search and choose **Search** or press Enter; each search costs YouTube API quota, so VODLoft does not search while you type.

With a YouTube Data API key, a search goes through the API and shows subscriber and video counts, durations and upload dates. It costs about 102 units from the search share, and the line above the results says how many API searches are left today. Without a key, when the search share is used up or set to 0, or when the API fails, VODLoft searches with yt-dlp instead. That takes a few seconds longer and shows fewer details, and the line above the results says why yt-dlp answered. The same search within an hour is answered again without asking YouTube.

### Search SoundCloud

**Search SoundCloud** finds SoundCloud accounts, albums, playlists and tracks by name, the way SoundCloud's own search does, with follower and track counts. Type a search and choose **Search** or press Enter. No key or account is needed: VODLoft searches the way yt-dlp reaches SoundCloud. If SoundCloud's search ever stops answering, VODLoft searches only its tracks instead, lists the accounts that made them first, and says so above the results.

A link you share from the SoundCloud app, such as `on.soundcloud.com/…`, works like the full link: VODLoft follows it to the page it stands for, so an artist's share link can be added as a collection.

## Library

Library contains the collections, creators, movies and videos you have chosen to manage. When your Library holds items from more than one site, you can filter it by site.

It has separate Collections, Movies and Videos views; a view appears once the Library holds that kind of media. Collection filters are remembered in that browser, so returning to the Library restores the last show-type selection you used.

Collections are listed **Recently used** first: the collection whose page you opened last comes first, and collections you never opened come last. The sort menu beside the search also lists them by **Often used** (the ones you open most first), **Name**, **Release date** (when the oldest episode came out) or **Added at** (when the collection was added to VODLoft), and the button next to it turns the order around. VODLoft remembers the order you pick for your user account; without user accounts, the browser remembers it. While you search, the best matches come first, whatever order you picked.

A collection imported from Pinchflat counts as added on the day it was added to Pinchflat.

### Shows

A collection page brings together its seasons and episodes, current publication state, local downloads, Download Profiles, RSS Stream Profiles, manual synchronization, and recent sync history.

A collection can stay in the Library without any download or RSS profiles. This is useful when you only want VODLoft to index it for now.

### Automatic download rules

Which automatic download options a collection offers follows its episode identification, whether the collection is a Podcast, a Series or Music.

- Download Profiles can use a rolling date window, a number of recent episodes, or no limit.
- For a collection identified by season, Download Profiles also choose seasons and can automatically include future seasons.

See [[Download-Profiles]].

### Checking and cookies per Collection

A Collection's edit page has two choices that are normally best left alone.

**Look for new episodes** decides how often VODLoft checks the Collection:

- **Like other Collections** follows the schedules in Settings.
- **Less often** checks at most every six hours. It suits a Collection that posts once a week or less, and saves
  YouTube API quota for the rest.
- **On its own schedule** checks only on the schedule you set there; the regular checks leave it alone.

After about three weeks VODLoft knows how often a Collection posts, and the edit page suggests a choice when another
one would suit it better.

**Use the cookies file** appears for Collections from YouTube and the other sites VODLoft downloads with yt-dlp. It uses the cookies file of the Collection's
site, added under Settings › Sites › Authentication. Signing in for every download can get an account flagged, so by default (**Only when needed**) a
Collection downloads without the cookies file. When a download fails because the site wants you signed in, such as a
bot check or a members-only video, the Collection uses the cookies file for a week, starting with the retry. The edit
page shows when that is the case. **Always** and **Never** do what they say.

### Podcast, Series and Music

Every collection is a **Podcast**, a **Series** or **Music**. You choose when adding it, and can change it later on its Edit page.

- A **Podcast** downloads its newest episodes, by date or by number.
- A **Series** downloads by season.
- **Music** is an artist's music: each season is an album, and each episode a track. It downloads by season, like a Series, and takes Collection profiles available for Music, which keep tracks or music videos (see [[Local-Media-Profiles#music-tracks-and-music-videos]]). VODLoft uses those words everywhere for it: its pages, menus and windows say album instead of season, and track instead of episode. On a site with videos, such as YouTube, what the collection lists are called music videos.

A collection can only change to a type its Download Profiles suit. To make a Series into Music, remove its Download Profiles first, and add new ones with a profile for Music.

### Changing how episodes are numbered

A collection's **Episode identification** decides how its episodes are numbered: by date (such as 2025-01-31), by number (such as 2460), or by season and episode (such as S03E12). You can change it later on the collection's Edit page.

Before anything changes, VODLoft shows what the change would do:

- a few episodes with their old and new numbers, and how many episodes get a new one;
- episodes that have no number of their own on their site, which become auxiliary episodes;
- how many downloaded files are renamed, because their file names use the episode number;
- Download Profiles whose filters would now leave some episodes out, and how many of their downloads would be deleted.

Once you confirm, the collection's page opens and shows the change's progress. VODLoft numbers the episodes again, moves the downloaded files to their new names, and rewrites the metadata in and next to them, without downloading anything again. While the change runs, the Episode identification can't be changed again.

Numbering by season needs every season to have a number. If a season has none, the Seasons window numbers it when you put the seasons in order (see [Renaming, ordering and deleting seasons](#renaming-ordering-and-deleting-seasons)).

## Seasons and episodes

Series can contain multiple seasons. A collection's page shows every episode together, unless **Show seasons** (**Show albums** for music) on its **Edit** page is on: then the page opens on **All episodes**, and a picker switches to one season at a time. A video in several seasons, such as one in two playlists, has an episode in each, with downloads of its own. **All episodes** shows it once, named after each of its seasons and with the downloads of all of them, and its page lists the downloads per season. Show seasons is always on when episodes are identified by season and episode, and when the collection's playlists bring in videos its own link does not have; hover over the switch to see why.

### Renaming, ordering and deleting seasons

**Seasons** on a collection's **Edit** page opens the Seasons window. Give a season another name, or drag the seasons, or use the arrows, to put them in another order. The seasons are numbered again in their new order. **Automatic order** puts them back in VODLoft's own order. Turning a playlist or album off deletes its season when you save, unless another playlist or album that is still on shares it (see below).

The bin next to a season deletes it when you save. Its videos then go where the collection's settings put them, so a season the settings fill, such as a season per year, comes back with the videos that belong in it; the window warns you when that happens and offers to put those videos in one season instead. Seasons the site itself has, such as the shows of The Daily Wire, can't be deleted.

The list of seasons shows what saving will do as soon as you change something in the window: seasons that go move to **Deleted when you save** under the list, where you can keep a season you deleted, new ones are marked **New when you save**, and a season that will hold a different number of videos says so.

Saving takes two steps. **Review what changes** first lists everything saving does: new seasons, videos that move to another season and the files that get a new path, videos that get downloaded or leave the collection, and downloaded files that will be deleted. **Number the episodes again** there chooses whether the seasons that change are numbered again or keep their numbers. Nothing changes until you agree, and **Back** returns to the seasons.

### Specials

A season can be **Specials**: season 0, where media servers such as Jellyfin and Plex list a show's specials. Open a season in the Seasons window and switch **Specials (season 0)** on or off. Its episodes are then numbered among the collection's other specials, such as YouTube Shorts and trailers, so no two share a number, and saving renames their downloaded files and rewrites their metadata. In VODLoft's own order, specials come last.

A new season named exactly **Extra**, **Extras**, **Special** or **Specials** starts as Specials on every site, and some sites add names of their own: on The Daily Wire, every season with *Extras* in its name. You can switch any of them back. Music collections have no specials.

Renaming a season or giving it another number doesn't rename files you already downloaded. To give them their new names, use **Rename all episode files** in the collection's **Actions** menu. Turn on **Rename season folders too** there to move files into the folder of the season they are in now, with its new number. In a collection with playlist seasons, downloaded videos then also move to the playlist season they belong in now.

### Playlists and albums as seasons

The top of the Seasons window, **What's in the collection**, lists everything that brings videos to a collection, each with one choice: **A season of its own**, **Part of the collection**, or **Off**. A playlist or album that is a season of its own gets a season named after it. One that is part of the collection adds its videos to the collection without a season of its own: they go where the channel's own videos go, such as one season or a season per year. One that is off leaves its videos out.

A collection of a whole YouTube channel, or of an artist on Bandcamp or SoundCloud, has two boxes there:

- **From the channel** (**From the artist**): the parts of the channel page, such as Videos, Shorts and Livestreams on YouTube. See [Feeds and the channel's own season](#feeds-and-the-channels-own-season).
- **Playlists and links** (in the site's own words, such as **Albums, playlists and links**): the creator's playlists, grouped by kind where the site knows more than one, such as albums and playlists on SoundCloud, and **Your links**, links you add yourself from any site VODLoft can read. **Look for new playlists** asks the site for the list again. The switch in its header turns the whole box off when you don't want playlists at all: the collection then holds only what is on the channel page.

A header with more than one item has an **All** choice that sets every item under it at once. The arrow beside a box folds it shut to one line that counts its choices; the playlists box starts folded while it is switched off. A new channel collection starts with every playlist a season of its own, each one whole (a video in several playlists is in each), and with the videos of other channels in them included.

Under **For these lists**:

- **When the channel adds a playlist**: make it a season of its own right away (the default), make it part of the collection, ask you, or always skip it. A site that knows more than one kind of list has a setting for each: on SoundCloud, one for new albums and one for new playlists. A Music collection on such a site starts with only the albums, and skips new playlists until you choose otherwise.
- **Videos of other channels in these playlists and links**: **Include them**, in the season their playlist goes to (the default for a channel), or **Leave them out**, so a playlist only brings the videos the channel has itself.

Each playlist season is named after its playlist, and its videos keep the order of the playlist, as do their episode numbers. An album's tracks keep the album's track order. Playlist seasons go in the order of their first video, so with a season per year a 2025 playlist comes after the 2025 season. An artist's albums come after Singles, in the order the artist lists them; you can still reorder them, and **Automatic order** brings back the artist's order. A video that is in more than one playlist goes to the season that comes first, unless the collection is set to put it in each (see [A video in several seasons](#a-video-in-several-seasons)). Files you already downloaded keep their numbers.

To have every video in the season of the year it came out, while the playlists still decide which videos are in, make the playlists **Part of the collection** and choose **A season per year** under **What is part of the collection goes in**. Output templates still get the playlist a video came from as `section_title`, so files can be named by playlist inside a year folder.

#### A video in several seasons

In the Seasons window, **When an episode belongs in several seasons** (in a Music collection, **When a track belongs on several albums**) decides what happens with a video that more than one of the collection's playlist seasons have, such as a track that is on an album and on a "Best of". It is only shown while some playlists are seasons of their own, since otherwise every video has one season:

- **Only in the first season** (**Only on the first album**): it is one episode, in the season that comes first in the order shown in the window. This is where a Podcast or Series starts.
- **In each season** (**On each album**): it is an episode in each of those seasons, with its own number and its own files, so every season is whole. Each one downloads on its own, so a track on two albums is two files, each tagged with its own album and track number. This is where a Music collection starts.

Two playlists that share one season still give a video one episode there. When a playlist no longer has a video, only its episode in that season leaves. Switching back to **Only in the first season** removes the extra episodes: ones without downloads go at once, and downloaded ones stay, marked **Removed**, until you answer on Home whether to keep them.

Several playlists can share one season, such as a "Part 1" and a "Part 2" of the same series, and a part of the channel that is a season of its own, such as Shorts, can share one with a playlist too. In the list of seasons, pick **Together with** another season on a season's menu. The season keeps its name and holds the videos of its first playlist first, then those of the next, numbered in that order. **A season of its own again** gives a playlist or part of the channel a season of its own again. Either way, downloaded videos move with their files.

When a playlist season is turned off, its downloaded videos move to the season a new video would go to, and their files are renamed and moved with them. A video that was only in the collection because that playlist had it leaves the collection, and **its downloaded files are deleted**. The same happens when you switch back to leaving out other channels' videos. The Seasons window tells you before you save how many videos leave and how many of them have files.

When the channel takes such a video out of the playlist, VODLoft never deletes its files on its own. A video without files leaves the collection. A downloaded one stays, marked **Removed**, and the Home page asks whether to keep it, as for a video its site no longer has. **Keep** keeps it in the collection; **Don't keep** removes it, files and all. If the playlist lists it again, it is back as usual.

When you save the **Seasons** window and downloaded videos belong in another season now, the review lists them and saving moves them, files and all. Otherwise a downloaded video stays where it is when it belongs in another season now, for example because it was added to a playlist after it was downloaded, since moving it renames its files. The collection marks it **Moved**, and its page explains where it belongs now. **Move it there** on its page, or **Move to its new season** in its **Actions** menu, moves it and renames its files to match. To move every such video of the collection at once, use **Move episodes** in the collection's **Actions** menu. Both first show what the move does. The **Home** page lists collections with such videos under **Needs attention**, and the Library marks them with a badge. A nightly health check makes sure that list is right (see [[Settings#collection-health]]).

Episodes also have a type, which comes from their site, such as Video, Short and Livestream on YouTube. Profiles can choose which types they apply to.

An episode can appear in VODLoft before it can be downloaded, such as an announced livestream or premiere. You may therefore see an episode that is upcoming, live, still processing, or final. VODLoft keeps following such episodes automatically (see [Upcoming streams and premieres](#upcoming-streams-and-premieres)).

### Collections of only playlists

A collection with every part of the channel switched **Off** holds nothing but what its playlists and links have. Videos of the channel that are in none of them are left out. Switching the last part off removes the videos no playlist has; the Seasons window tells you how many, and how many of them have files, before you save. A playlist or link that is part of the collection, rather than a season of its own, puts its videos in one season of the rest, or a season per year.

A collection of only playlists doesn't need a link of its own. You can add links in the Seasons window of any collection with playlists: a playlist, a channel or a single video, from any site yt-dlp supports, so one collection can hold playlists from YouTube and Vimeo side by side. Each link becomes a season of its own, or part of the collection, as you choose. **Remove** takes a link you added out again, together with the videos only it had. When the collection does have a channel link, set or change it on its **Edit** page, its playlists are offered as before, and VODLoft keeps looking for new ones.

## Sync now and sync history

VODLoft checks managed collections automatically, but a collection's **Sync now** action checks that collection immediately.

Use it when you know something new is out and you do not want to wait for the next scheduled check.

The collection also keeps recent synchronization results. This helps distinguish between VODLoft not having checked yet and a successful check that found nothing new.

## Local copies of episodes

An episode can have more than one local copy when different Local Media Profiles are used, for example an audio version and a 1080p video version.

The episode page shows its downloads, formats, file sizes, and download history. Queue-wide activity is available from the main **Downloads** page. See [[Downloads-and-File-Integrity]].

### Bulk download and bulk delete

**Bulk download** on a collection's page downloads many episodes at once with one Local Media Profile. Choose the episode types and, for a series or music, the seasons. For a podcast you can limit it to the latest episodes, the last so many days, or episodes from a start date. Episodes that already have a file for that profile, that are still running, or that VODLoft cannot download (DRM, removed from the site, or a membership VODLoft is not signed in with) are skipped. Missing files are downloaded again.

**Bulk delete downloads** can delete everything, or only episodes older than a number of days, or everything except the latest downloads in the chosen profiles. Episodes without a download do not count toward that number. Switch on **Re-download the deleted episodes** to have VODLoft download each deleted episode again right away. Without that switch, deleting everything turns off the Download Profiles for the chosen profiles first, so they do not download it all again. Deleting only some episodes leaves the Download Profiles on, so episodes they cover can be downloaded again.

### Refreshing info and writing it into files

**Refresh info** in the **Actions** menu of a collection, or of one episode, looks the episodes up at their site again, so a changed title, description, thumbnail or chapters reach VODLoft. Its **Write new metadata into files** switch, on by default, then also brings the downloaded files up to date, for one Local Media Profile or all of them: their tags, NFO files, artwork and chapters get what VODLoft knows now, as the profile keeps them, and what the profile no longer asks for is removed (for example the NFO files, after you turned them off). Use it after changing a collection's genre or content rating, or a profile's metadata settings or its title and description templates. Turn the switch off to only update VODLoft itself.

The files are not downloaded again: a file that changes is copied once with its new details, so this needs free space for the largest file. On a site whose episodes VODLoft keeps up to date with its daily check instead, such as NPO Start, the action is called **Write new metadata into files** and only does that second part.

You rarely need it for new videos: while VODLoft still looks a new video up again in its first days, and in the daily check of a channel, it writes what changed into the files it already downloaded by itself.

### Chapters

An episode's page lists its chapters under **Chapters**, as its site gives them. **Edit chapters** opens the chapter editor, where you can rename, move, add and remove chapters: type where each starts, such as `1:05` or `1:02:30`, and its title; each chapter runs until the next one starts. The second step shows what changes before anything is saved. A video that is in several seasons gets the same chapters in each.

Your chapters replace the site's, also when the site changes its own later. A button in the editor, such as **Use YouTube's chapters**, brings back the site's, and from then on the episode follows the site again. When you save, the downloaded files get the new chapters right away, without downloading them again, as their Local Media Profile keeps chapters. Files whose profile keeps no chapters, or whose format can't hold them (such as FLAC), keep theirs, and so do all files when **Downloaded files** in Settings is set so VODLoft doesn't change them.

## Movies and extras

Some sites, such as The Daily Wire, have movies. The Library's **Movies** view only appears once a site with movies is added. Movies are managed separately from collections and are downloaded manually rather than through collection Download Profiles.

A movie page can include the main movie, descriptive and release metadata, available download formats, extras such as trailers and featurettes when the site has them, and download progress/history.

Upcoming movies can be added to the Library before they are out. VODLoft keeps the movie in your Library and refreshes its information as the release approaches.

Movie output templates should distinguish the main movie from extras so different items cannot use the same filename. See [[Local-Media-Profiles#movies-and-extras]].

## Single videos

A single video is one video added on its own, outside any collection. It appears under **Videos** in the Library. Its page shows the uploader, upload date and description, and one download row for each Video Local Media Profile. Single videos are downloaded manually. **Refresh details** asks the site for the current title, description and thumbnail.

Single videos can come from YouTube and well over a thousand other sites. A link to a page of a site VODLoft knows no site for is shown as "Other sites · best effort": VODLoft tries to find a video on the page, which often works for plain video pages but not always (see [[Sites#adding-media-by-link]]).

## YouTube channels and playlists

A YouTube channel or playlist, or a channel or playlist on most other sites, such as Twitch, Vimeo or Dailymotion, can be added as a collection: paste its link in **Add media** or in the Add Collection wizard and pick Podcast or Series, or find it with **Search YouTube** (see [Searching a site](#searching-a-site)). A channel link adds all of the channel's uploads: its videos, Shorts and livestreams, unless you switch a feed off (see [Feeds and the channel's own season](#feeds-and-the-channels-own-season)). A link to the channel's Shorts or Live tab adds only those.

These collections have no seasons of their own, so VODLoft makes one season per upload year. They are added as a Series identified by date by default; pick another episode identification in the Add Collection wizard if you prefer. Seasonal numbers the videos in each year by upload date, such as S2024E01 and S2024E02, and Numbered counts them across the collection. A video found later is numbered after the ones VODLoft already has, so existing file names never change. Download Profiles work as for any other collection.

YouTube videos are tagged **Video**, **Short** or **Livestream**. A livestream keeps its tag after the broadcast ends. Shorts and livestreams are numbered on their own across the collection, such as short.12 and livestream.3, so they never shift the numbers of normal videos, and episode cards show a Short or Livestream badge. Download and RSS profiles choose which tags they want; new YouTube profiles start with Video and Livestream and leave Shorts out. Videos from other sites are all tagged Video.

A quick check looks for new videos every 10 minutes or so, adds only what is new, and hands it to your Download Profiles; a full re-scan once a day catches anything it missed (see [[Settings#episode-discovery-and-monitoring]]). With a YouTube Data API key (see [[Settings#youtube-data-api-key]]), a YouTube channel of a few thousand videos is fully listed in under a minute. Without a key, VODLoft looks up each new video with yt-dlp and pauses between lookups, so the first scan of a large channel takes hours; the result is the same, only slower. Private and deleted videos are skipped.

### Upcoming streams and premieres

An announced livestream or premiere is added as soon as VODLoft finds it, marked **Upcoming** with the time it starts. VODLoft looks it up again every hour, and every couple of minutes from 15 minutes before it starts. While it is on, it shows as **Live**, and VODLoft checks it every few minutes. Once the video is published, your Download Profiles download it like any other video. VODLoft never records a stream while it is live.

A stream that starts late shows as **Delayed**. In a collection named by date, the episode takes the date it was actually published. A stream that is cancelled, or made private before it airs, is removed, like any video its site no longer has. A stream that already went live gets 4 hours to show up as a video before it is removed. See [[Automation-and-Background-Tasks#episodes-their-site-no-longer-has]].

This works for every site that announces streams, not only YouTube. If you would rather only see videos once they are published, turn off **Upcoming and live videos** for the site under **Settings → Automation → Per-Site scheduling**, or for every site at once with the system setting there.

### Renamed and removed videos

The daily re-scan also refreshes the episodes VODLoft already has. A video that was renamed or got a new description or thumbnail shows its new title, description and thumbnail in VODLoft. File names never change, so files you already downloaded keep their names; files downloaded later use the new title. What is inside the files you already downloaded, such as their title tag and artwork, is updated to match, as their Local Media Profile keeps it.

A video that was deleted or made private gets a **Removed** badge. Its downloaded files are kept, and Download Profiles stop trying to download it. If the video comes back, the badge goes away.

With a YouTube Data API key this costs 1 unit per 50 episodes a day. Without a key, or once the quota is used up, titles are refreshed from yt-dlp's listing of the collection instead. yt-dlp cannot tell a removed video from one it did not list, so only the API marks videos as removed.


## Creators

A creator is whoever makes the work you follow: the person or group behind a YouTube channel, a host on The Daily Wire, or an artist on Bandcamp or SoundCloud. In VODLoft a creator only groups collections: it gets a card and a page of its own in your Library, and its collections show on that page instead of next to it in the Library, though a search still finds them. Being part of a creator changes nothing about what a collection holds. Each collection keeps its own link, feeds, playlists, seasons, profiles and files, and decides on its own what it takes in. VODLoft calls a creator what their site calls them, so on The Daily Wire every button and page says host instead, and for music it says artist.

### Channel and list collections

Every collection is one of two kinds, from its link:

- A **channel** collection is made from a creator's own page: a YouTube channel (or only its Shorts or Live tab), an artist on Bandcamp or SoundCloud, or a Twitch channel. It can make the creator's playlists or albums seasons of its own (see [Playlists and albums as seasons](#playlists-and-albums-as-seasons)).
- A **list** collection is made from one playlist or album. It holds what that list holds, in the list's order.

Both kinds can be part of a creator, and so can a collection of only playlists.

On a site where VODLoft knows no creators, such as Vimeo or Dailymotion, every collection is a list collection.

### Feeds and the channel's own season

In the Seasons window of a channel collection (the Albums window for music), **From the channel** lists the parts of the channel the collection takes its videos from, such as Videos, Shorts and Livestreams on YouTube. Each is **Part of the collection**, **A season of its own**, such as a Shorts season, or **Off**, which leaves its videos out. When a part is off, the channel is listed again when you save: its videos that no part or playlist of the collection still has leave the collection, downloaded ones with their files. Saving tells you how many leave first. Switching every part off makes a [collection of only playlists](#collections-of-only-playlists).

A video in a part of the channel that is a season of its own goes to that season. When it is also in a playlist that is a season of its own, the playlist's season wins, unless the collection puts a video in each of its seasons (see [A video in several seasons](#a-video-in-several-seasons)).

**What is part of the collection goes in**, under **Seasons**, chooses where the videos that are part of the collection go:

- **One season**: called **Channel** while no playlist is a season of its own, as it then holds everything from the channel; **Not in playlist** (named after what the site calls its lists) while it holds only what has no season of its own, and **Videos** while a playlist or link that is part of the collection adds its videos to it. On sites with sound only, such as SoundCloud and Bandcamp, it is called **Singles**.
- **A season per year**: every video goes to the season of the year it came out.

A video is only in this season when it is in no season of its own, so it is never in two seasons for that reason. To see every video of the channel together, choose **All episodes** on the collection's page.

### Adding a collection to a creator

In the Add Collection wizard, a channel or playlist link on a site with creators shows **Add to a creator** (**Add to a host**, **Add to an artist**). Leave it on to group the new collection under the creator behind the link, who is added to your Library when they are not there yet, or pick another creator in your Library. On a site where a creator's own page is not a collection, such as a host's page on The Daily Wire, paste the link to one of their shows instead, and once it is in your Library the creator's page offers the rest of their work.

A collection that is already in your Library can join later: choose **Add to creator** in its **Actions** menu. VODLoft finds the creator behind the collection's link, which for a playlist is the channel that made it, or you pick another one in your Library, for example for an artist's music videos on their label's channel. A collection of only playlists has no link of its own, so you always pick its creator in your Library. **Remove from creator** in the same menu makes it a plain collection again. Neither changes anything in the collection: it keeps its episodes, numbers, profiles, files, genre and content rating.

When three or more of your collections are by one creator and in no creator yet, the Home page suggests grouping them, found by the nightly health check (see [[Settings#collection-health]]).

The creator's name becomes the author of their collections, and output templates can use `creator_title`, `creator_handle` and `creator_kind`, and `section_title` and `section_kind` for the playlist or feed an episode came from. See [Local Media Profiles](Local-Media-Profiles#collection-template-variable-reference).

### The creator's page

The creator's page shows their collections in your Library, and their movies. When a creator has more on their site than you have, such as a Daily Wire host's other shows and movies, a folded line at the bottom says so; open it to see them, each with a **+** button. A show not in your Library opens the Add Collection wizard, which adds it to the creator. A movie is added as one of the creator's, without downloading it. Taking a creator out of your Library keeps their collections and movies.

The creator's **Edit** page changes their name, and their **Genre** and **Content rating**. Those are written to the NFO file of each of the creator's collections that has none of its own; changing them here changes the collections that still had the old value.

### A creator on several sites

The same person or group often has a page on more than one site, such as a streamer with a YouTube channel and a Twitch channel. VODLoft keeps them as one creator, with an account for each site.

- **Combine with another creator** in a creator page's **Actions** menu makes two creators one. The other creator's accounts and collections move over, and they leave your Library as a creator of their own. Their collections keep their seasons, episodes, profiles and files.
- **Split off** on one of the accounts in the creator page's **Actions** menu undoes that: the account becomes a creator of its own again, named as its site names them, and takes the collections of that site along.

A creator is called what their site calls them while all their accounts are on one site, such as artist on Bandcamp or host on The Daily Wire, and an artist when they have a Music collection. On several sites, they are a creator.

### Music artists

A musician on **Bandcamp** or **SoundCloud** is added like any channel: paste a link to the artist's page, such as `https://artist.bandcamp.com` or `https://soundcloud.com/artist`, in the Add Collection wizard. VODLoft takes it for Music. Each of the artist's albums becomes an album of its own, with the tracks that are on none of them under **Singles**; on SoundCloud the artist's playlists are left out until you switch them on in its Albums window. On SoundCloud a **Tracks** feed holds everything the artist uploaded, so tracks that are on no album have a place too. To keep one album apart, add the album's own link as a list collection instead. Download them with a profile for Music that downloads audio only (see [[Local-Media-Profiles#music-tracks-and-music-videos]]), which tags every track with its album, artist and track number, such as 3/10.

A creator with a Music collection is called an **artist**, on its page and in the Library.

### Music videos

An artist's music videos are a collection of their own on the artist's page, beside the albums: they go to a Music
Videos library, not a Music library. Make it a Music collection and give it a Collection profile for **Music** that downloads video,
made from the **Music videos** preset (see [[Local-Media-Profiles#media-server-presets]]), which files each video under
the artist's name with a `musicvideo` NFO. A new profile for Music starts with Audio only, so choose a video
download, such as 1080p, and the form moves it to that preset.

Official videos are often on another channel than the albums, such as the artist's label. **Add to creator** can put
that collection under the artist anyway: pick the artist from your Library in its window.

### Full albums: splitting videos by chapter

Some channels upload a whole album as one long video, with a chapter per track. Set **Videos with chapters** to **A part per chapter** on the collection's Edit page, and each new video with chapters becomes a season of its own, named after the video, with an episode per chapter. In a Music collection that makes each video an album and each chapter a track, with its own title, length, track number and file.

Each part downloads only its own stretch of the video, so it works with everything else in VODLoft: Download Profiles, retention, upgrade checks and RSS feeds treat it like any other episode. A feed only offers a part once it is downloaded, because the site itself only has the whole video. A video without chapters stays one episode, and videos already in the collection when you turn this on stay as they are.

## Media protected by DRM

VODLoft cannot download media that is protected by DRM. Such an episode, movie or video shows a DRM badge, and its page says "Protected by DRM, cannot be downloaded" where the download controls would be. VODLoft marks an item this way when its site reports DRM, or when a download fails because of it. Download Profiles skip protected episodes, and a download that fails because of DRM is not retried.

## Locked media: members and subscribers only

Some videos are only for paying viewers: channel members or subscribers on YouTube and other sites, a site's premium subscribers, or a membership level such as The Daily Wire's All Access. When VODLoft knows a video needs such access, it shows a lock badge with what it needs, such as **Members only** or **All Access**. When the site refuses a download for that reason, the download shows as **Locked** on the Downloads page instead of as an error, and VODLoft does not keep retrying it or send a "download failed" notification.

For YouTube, VODLoft spots members-only videos from the badge YouTube shows on the channel page, both when it first finds a video and in its daily check of the channel, with or without a YouTube API key. While VODLoft keeps refreshing a new video's title and thumbnail in its first days, it also asks yt-dlp each time whether the video is for members only, on YouTube and every other site yt-dlp supports. When a site gives no such sign, VODLoft only finds out when a download is refused.

Some channels keep a video for members for a few days and then open it up for everyone. When VODLoft's daily check of a channel, or its refresh of a new video's details, sees that a video is open to everyone now, the lock badge goes away, and a video whose download was refused is downloaded right away. VODLoft also checks refused videos again on its own: a day after they were refused, then after three days and a week, and then weekly for about five weeks. When a video has opened up, its Download Profile downloads it as usual.

If you gained access yourself, for example by joining a channel and adding a new cookies file, or by signing in with an account that has a higher membership, VODLoft checks its locked videos again right away. You can also ask for this yourself: **Check again** in a locked download's log, or **Check locked videos again** in a collection's **Actions** menu, which only appears while the collection has locked videos.

## Profiles and files are separate

A Local Media Profile describes the local file VODLoft should create. A Download Profile describes which collection episodes should be downloaded automatically. An RSS Stream Profile describes a private feed. A download record represents actual file activity.

Changing or deleting a profile is therefore not the same as deleting a downloaded file. Before changing retention or removing profiles, review the affected collection and its existing downloads so the result matches what you intend to keep.