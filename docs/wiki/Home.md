# VODLoft Wiki

VODLoft is a self-hosted media manager for channels, playlists, podcasts and videos from YouTube and well over a thousand other sites, such as Twitch, SoundCloud, Vimeo and Nebula. It keeps a local library of the media you choose, downloads it to your own storage, and shares your collections with your other apps as private podcast feeds, TV channels or folders.

See [[Sites]] for the sites VODLoft works with and what each one can do.

## What you can do with VODLoft

- Add media by pasting a link, or search sites such as YouTube, Twitch and SoundCloud by name.
- Add YouTube channels and playlists, and those of many other sites, as collections, and single videos from any of them.
- Keep collection seasons and episodes synchronized automatically.
- Download episodes as audio, or as video up to 8K where the site has it.
- Group collections under their creator, and keep an artist's albums as Music.
- Keep only the latest episodes, a date window, selected seasons, or everything.
- Organize files with customizable Local Media Profiles and Jinja output templates.
- Subscribe to private RSS feeds that use downloaded files, or stream straight from YouTube.
- Quick download a single file from a link, without adding it to your library.
- Track active, queued, failed, missing, and corrupted downloads from one place, and get a message when something needs you.

VODLoft never downloads media protected by DRM. It lists such media with a DRM badge instead. See [[Sites#media-protected-by-drm]].

## Main areas of the interface

### Home

The Home page is VODLoft's status dashboard. It shows active and queued downloads, recent activity, and under **Needs attention** everything that waits for you, such as a download that keeps failing, a disk that is almost full or a new playlist to choose. See [[What-VODLoft-Tells-You]].

### Add media

**Add media** takes a link to a collection, episode or video from any site, and shows a preview before anything is added. It can also search the sites you added that have a search, such as YouTube, Twitch and SoundCloud, and make a custom collection of your own from playlists on any site.

### Library

The Library contains the collections, movies and videos VODLoft manages for you. Adding something to the Library does **not** automatically mean it must be downloaded.

For collections, VODLoft can manage seasons, episodes, automatic downloads, and feeds. Single videos, and movies on sites that have them, are downloaded manually. Collections can be grouped under their creator.

### Downloads

The Downloads page is the central history and queue for actual media files. It shows progress, format, size, status, and available actions such as cancel, retry, prioritize, and viewing the download log.

### Profiles

VODLoft separates three decisions so they can be changed independently:

1. A **Local Media Profile** defines the format, download behavior, and output path for a local file.
2. A **Download Profile** decides which collection episodes should be downloaded automatically with a Local Media Profile.
3. A **Stream Profile** shares a collection with other apps: as a private podcast feed (RSS), a TV channel with a guide (IPTV), or a folder a media player opens (WebDAV). It decides which episodes appear and whether media comes from local downloads, the site's own streams, or both.

This makes it possible, for example, to keep every episode as audio, retain only the latest five episodes as 1080p video, and expose both through one RSS feed.

### Settings

The Settings page covers normal application, download, automation, sites, users and advanced settings. Most users can configure VODLoft entirely from this page; environment variables are mainly useful when a deployment needs to enforce a value.

## Start here

- [[Installation]] — install VODLoft with Docker and persist the correct directories.
- [[First-Run-Setup]] — pick your sites, secure VODLoft, and add your first media.
- [[Sites]] — which sites VODLoft supports, what each one can do, signing in, and what DRM means for downloads.
- [[Collections-and-Library]] — understand Home, Add media, Library, collections, creators, videos, seasons, and episodes.
- [[Local-Media-Profiles]] — choose formats, download behavior, and output paths.
- [[Download-Profiles]] — configure automatic collection downloads and retention.
- [[Downloads-and-File-Integrity]] — use the download queue and understand missing/corrupted file handling.
- [[Existing-Files-and-Imports]] — adopt files you already have, so VODLoft does not download them again.
- [[Quick-Download]] — download one file from a link, without adding it to your library.
- [[Podcast-RSS-Feeds]] — create private podcast/video feeds.
- [[IPTV-Channels]] — watch your collections as TV channels with a guide.
- [[WebDAV-Shares]] — open your collections as a TV show folder in Infuse, Kodi or VLC.
- [[Coming-from-ytdl-sub-or-Pinchflat]] — what changes when you move over, and how the import works.
- [[Automation-and-Background-Tasks]] — understand what VODLoft keeps updated automatically.
- [[What-VODLoft-Tells-You]] and [[Messages-and-Actions]] — what needs your attention, and getting messages about it.
- [[Settings]] — complete user-facing settings reference.
- [[Security-and-Remote-Access]] — protect the UI and private feeds.
- [[Backups-and-Upgrades]] — back up and update your installation safely.
- [[Troubleshooting]] — symptom-based help for common problems.

## Accounts and access

VODLoft does not bypass any site's access checks, memberships or DRM. Public videos need no account. For members-only or age-restricted videos, you can sign VODLoft in on that site with a cookies file from your browser, and on some sites, such as Twitch and Nebula, with your account. See [[Sites#signing-in]].

## Keep RSS URLs private

A VODLoft RSS feed URL contains a secret token. Treat the complete URL like a password or API key. Anyone who has it can use that feed without signing in to the VODLoft web interface.

If a feed URL is exposed, regenerate it from the Stream Profile. See [[Podcast-RSS-Feeds]] and [[Security-and-Remote-Access]].