# Quick download

**Quick download** gets you one file from a link, without adding anything to your library. Paste a link, pick what you want, and your browser downloads the file. VODLoft deletes its own copy shortly after.

Use it for a single video you want to keep on a laptop or phone, or for the audio of a talk. A channel or playlist link gets you its videos in one ZIP file (see [Whole channels and playlists](#whole-channels-and-playlists)). For a collection you want to follow, add it on **Add media** instead (see [[Collections-and-Library]]).

## Downloading a file

1. Open **Quick download** in the sidebar, or press **Quick download** on **Add media** after looking up a link.
2. Paste the link and press **Look up**. For a site VODLoft can fetch in more than one way, such as dailywire.com, you can choose which one to use.
3. Pick a row: **Best**, a quality such as **1080p**, or **Audio**. The recommended row follows your defaults. The bars show how big each file is, when the site reports sizes.
4. Press **Download**. The file is prepared in the background and shows up under **Ready to download**, with a notice that links to it. The notice follows your account: if you closed the tab, it shows the next time you open VODLoft, on any device (see [[What-VODLoft-Tells-You]]).
5. Press **Download file**. Your browser saves it.

A link that is protected by DRM, or that needs a membership VODLoft is not signed in with, is not downloaded. The page says why.

**From the page you are on**: [[VODLoft's browser extension|Browser-Extension]] offers the same choices in your
browser's toolbar, and saves the file into your browser's downloads when it is ready. It even keeps a download while
VODLoft is down, and sends it once VODLoft is back.

## Whole channels and playlists

Paste the link of a channel, a playlist or an album, and Quick download gets its videos for you in one ZIP file.

1. After **Look up**, choose how many under **Download**: all of them, or the newest 5, 10, 25, 50 or 100 of a channel. For a playlist or an album it is the first ones in its order, and it starts on all of them. The page shows a few of its videos, so you can check it is the right one.
2. Pick a quality and format as for one video. Each video is downloaded in it; a video without that quality gets the closest lower one. Sizes are not known yet, because the videos are only looked up once the download starts.
3. Press **Download**. Under **In progress** you see which video it is on, such as "3 of 10 videos".

In the ZIP, each file is named after its video. Files from a playlist or an album start with their place in it, such as `03 - Title.mp4`, so they sort in its order. A video that can't be downloaded, such as one that is not out yet, is live right now, is protected by DRM, or fails, is left out, and the others still come. The **History** says which ones were left out and why.

Listing a big channel can take a while before the first video starts.

## Formats and codecs

The chips on each row choose the format: **MP4** or **MKV** for video, **M4A** or **MP3** for audio. **Format and codec** opens the full set of choices:

- **Video codec**: Auto leaves it to the site. H.264 plays everywhere; H.265, VP9 and AV1 are smaller but need newer devices. Codecs a video does not offer are greyed out.
- **MP3 quality**: 320, 192 or 128 kbps. M4A keeps the original audio; MP3 converts it, for older players and car stereos.
- **Inside the file**: the title, description, author (the channel or uploader) and date, and the cover art.

Format and codec choices are offered for links that list their formats, such as YouTube links and those of most other sites. A few sites, such as The Daily Wire, offer each quality their stream has instead, with a size measured from a few segments, as MP4 video, or M4A audio. A link whose stream has one quality downloads as Best MP4 video or M4A audio.

## Titles

The file is named after the video's title. Some sites give their videos no title of their own: Instagram calls every post "Video by" its account, and Facebook calls a reel just "Facebook". A Quick Download keeps the site's title by default. Turn on **Settings › Quick download › Name them from their description** to give such a video the title VODLoft gives it in your library instead, made from its description as [[Sites]] explains. This section only shows once you added such a site.

Tick **Use these as my defaults next time** to keep your choices for the next link. The defaults are also under **Settings › Quick download**.

## Where the file waits

Each file is prepared in its own folder inside the quick download folder (`downloadSettings.quickDownloadRoot`, by default `.vodloft-quick-downloads` in the download root), never in your library. Because that folder is on the download volume, ready files survive a container update. VODLoft deletes it:

- a few minutes after your browser has received every byte (10 minutes by default, so a failed save can be retried);
- when nobody downloads it in time (24 hours by default);
- when you press **Discard**.

A quick download does not start when it would leave less free space in the temporary folder than you set under **Settings › Quick download**.

## History

The **History** list shows finished quick downloads: what was downloaded, from where, as what and how it ended: downloaded, deleted before anyone downloaded it, discarded, canceled, failed, or not downloaded because of DRM or a rule. No files or paths are kept. Downloads still in progress or ready to download show only in their own lists above it.

**Download again** looks the link up once more with the same choices. **Clear history** forgets every finished entry. Entries are forgotten on their own after 90 days. Turn the history off with **Keep a history** in Settings.

## Rules

**Settings › Quick download › Rules** limits what anyone can choose on the page. All rules are off by default.

| Rule | What it does |
| --- | --- |
| Highest quality | Higher rows are greyed out with the reason, and Best is held to this height. |
| Codec | Only video in this codec, for links that list their codecs. A video without it does not start. |
| Largest file | Checked before starting when the site reports a size, and again while the file downloads. |
| Longest video | Checked when the site reports how long a video is. |
| Allow whole collections | Whether a channel or playlist link may be downloaded as one ZIP file. Each video follows the other rules, and the ZIP as a whole is held to the largest file. |
| Most videos from one collection | The most videos a ZIP may hold. The page then offers no more than that. |
| Allow MP4, MKV, M4A, MP3 | A format that is not allowed shows a lock. |
| Allow YouTube, Allow The Daily Wire, … | One switch per site you added to VODLoft. Quick download from a site that is turned off does not start. |
| Allow other sites | Links to sites that have no switch of their own above, including sites you add later until you set their own switch. |
| Lock choices to the defaults | The page shows only the link box and the defaults. |

VODLoft checks the rules itself when a quick download starts, so a choice the rules do not allow never starts, even when someone sends the request without the page.

## Settings

| Setting | Environment variable | Default | What it does |
| --- | --- | --- | --- |
| `quickDownload.defaultKind` | `VL_QUICK_DOWNLOAD__DEFAULT_KIND` | `video` | Video or audio, as the page first suggests. |
| `quickDownload.defaultQuality` | `VL_QUICK_DOWNLOAD__DEFAULT_QUALITY` | `1080p` | The recommended row. A video without this quality recommends the next one down. |
| `quickDownload.defaultContainer` | `VL_QUICK_DOWNLOAD__DEFAULT_CONTAINER` | `mp4` | MP4 or MKV for video. |
| `quickDownload.defaultCodec` | `VL_QUICK_DOWNLOAD__DEFAULT_CODEC` | `auto` | The codec quick downloads prefer. |
| `quickDownload.defaultAudioFormat` | `VL_QUICK_DOWNLOAD__DEFAULT_AUDIO_FORMAT` | `m4a` | M4A or MP3 for audio. |
| `quickDownload.defaultMp3Bitrate` | `VL_QUICK_DOWNLOAD__DEFAULT_MP3_BITRATE` | `192` | 320, 192 or 128 kbps. |
| `quickDownload.embedMetadata` | `VL_QUICK_DOWNLOAD__EMBED_METADATA` | `true` | Embed title, description, author and date. |
| `quickDownload.embedArtwork` | `VL_QUICK_DOWNLOAD__EMBED_ARTWORK` | `true` | Embed cover art. |
| `quickDownload.titlesFromDescription` | `VL_QUICK_DOWNLOAD__TITLES_FROM_DESCRIPTION` | `false` | Name a video without a title of its own, such as an Instagram reel, from its description. |
| `quickDownload.keepDownloadedMinutes` | `VL_QUICK_DOWNLOAD__KEEP_DOWNLOADED_MINUTES` | `10` | Minutes a file stays after it was downloaded. 0 deletes it at the last byte. |
| `quickDownload.keepUnclaimedHours` | `VL_QUICK_DOWNLOAD__KEEP_UNCLAIMED_HOURS` | `24` | Hours a ready file waits for someone to download it. |
| `quickDownload.keepFreeGigabytes` | `VL_QUICK_DOWNLOAD__KEEP_FREE_GIGABYTES` | `5` | Space to keep free in the temporary folder. |
| `quickDownload.keepHistory` | `VL_QUICK_DOWNLOAD__KEEP_HISTORY` | `true` | Keep the History list. |
| `quickDownload.historyRetentionDays` | `VL_QUICK_DOWNLOAD__HISTORY_RETENTION_DAYS` | `90` | Days an entry stays in the history. |
| `quickDownload.maxQuality` | `VL_QUICK_DOWNLOAD__MAX_QUALITY` | `best` | Rule: the highest quality; `best` is no limit. |
| `quickDownload.allowMp4`, `allowMkv`, `allowM4a`, `allowMp3` | `VL_QUICK_DOWNLOAD__ALLOW_MP4` and so on | `true` | Rule: whether each format may be chosen. |
| `quickDownload.fixedCodec` | `VL_QUICK_DOWNLOAD__FIXED_CODEC` | `auto` | Rule: only video in this codec; `auto` is no rule. |
| `quickDownload.maxFileGigabytes` | `VL_QUICK_DOWNLOAD__MAX_FILE_GIGABYTES` | `0` | Rule: the largest file; 0 is no limit. |
| `quickDownload.maxDurationMinutes` | `VL_QUICK_DOWNLOAD__MAX_DURATION_MINUTES` | `0` | Rule: the longest video; 0 is no limit. |
| `quickDownload.allowedSites` | `VL_QUICK_DOWNLOAD__ALLOWED_SITES` | empty | Rule: comma-separated keys of the sites that are switched on, such as `youtube,dailywire`. |
| `quickDownload.blockedSites` | `VL_QUICK_DOWNLOAD__BLOCKED_SITES` | empty | Rule: comma-separated keys of the sites that are switched off. |
| `quickDownload.otherSites` | `VL_QUICK_DOWNLOAD__OTHER_SITES` | `true` | Rule: whether sites in neither list may be used. |
| `quickDownload.lockToDefaults` | `VL_QUICK_DOWNLOAD__LOCK_TO_DEFAULTS` | `false` | Rule: only the defaults can be downloaded. |
| `quickDownload.allowCollections` | `VL_QUICK_DOWNLOAD__ALLOW_COLLECTIONS` | `true` | Rule: whether a whole channel or playlist may be downloaded as one ZIP file. |
| `quickDownload.maxCollectionVideos` | `VL_QUICK_DOWNLOAD__MAX_COLLECTION_VIDEOS` | `0` | Rule: the most videos of one collection; 0 is no limit. |
