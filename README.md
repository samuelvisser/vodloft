<p align="center">
  <picture>
    <source
      media="(prefers-color-scheme: dark)"
      srcset="docs/logos/logo-wide-vodloft-white.png"
    >
    <source
      media="(prefers-color-scheme: light)"
      srcset="docs/logos/logo-wide-vodloft-black.png"
    >
    <img
      src="docs/logos/logo-wide-vodloft-black.png"
      alt="VODLoft Logo"
      width="450"
    >
  </picture>
</p>

<h2 align="center">Highly polished self-hosted media manager and RSS generator for YouTube and well over a thousand other sites</h2>

<p align="center">
  <a href="https://vodloft.com"><b>vodloft.com</b></a> ·
  <a href="https://github.com/samuelvisser/vodloft/wiki">Documentation</a> ·
  <a href="https://github.com/samuelvisser/vodloft/releases">Releases</a>
</p>


<p align="center">
  <picture>
    <source
      media="(prefers-color-scheme: dark)"
      srcset="docs/assets/screenshots/library-dark.png"
    >
    <source
      media="(prefers-color-scheme: light)"
      srcset="docs/assets/screenshots/library-light.png"
    >
    <img
      src="docs/assets/screenshots/library-light.png"
      alt="The VODLoft Library"
      width="700"
    >
  </picture>
</p>

<p align="center">
  <picture>
    <source
      media="(prefers-color-scheme: dark)"
      srcset="docs/assets/screenshots/collection-episode-dark.png"
    >
    <source
      media="(prefers-color-scheme: light)"
      srcset="docs/assets/screenshots/collection-episode-light.png"
    >
    <img
      src="docs/assets/screenshots/collection-episode-light.png"
      alt="A collection and one of its episodes in VODLoft"
      width="700"
    >
  </picture>
</p>

## What it does

VODLoft is an easy-to-use, highly polished self-hosted app that brings your favorite web content home. Tell it which
YouTube channels, playlists, podcasts or single videos you want, and it keeps them in a tidy library on your own
server: it finds new episodes as they come out, downloads them in the format you choose, names and files them exactly
the way you like, adds metadata and artwork for your media server, and can publish private RSS feeds for your podcast
app.

It is built for self-hosting nerds who want to keep the things they watch and listen to, without being tied to a
website or an app. VODLoft works with YouTube and [well over a thousand other sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)
through [yt-dlp](https://github.com/yt-dlp/yt-dlp), plus a best-effort mode for almost any other page with a video on it.
Adding something is as simple as pasting a link: VODLoft shows you a preview first, and nothing is added until you say so.

VODLoft is highly customizable to fit your exact needs. Keep every episode of a channel as audio while keeping only the
latest five as 1080p video, and listen to both through one feed. Download everything, only the last month, only
certain seasons, or nothing at all and just keep an eye on what comes out. Whatever you want.

Despite everything it offers, VODLoft is designed to stay easy to install and use: launch the Docker container, open
the Web UI, and everything will explain itself. My philosophy with this software is to allow basically any
configuration you can think of, but help you along with advisory messages where your setup could be better, usually
with a button to apply the fix right away. This keeps you in control without leaving you in the dark.

VODLoft does not play media itself; it downloads, organizes and streams it for you. For downloaded files, use a
self-hosted media server such as Plex or Jellyfin for video, or Audiobookshelf for podcasts and audio. For RSS, add the
VODLoft feed to your favorite podcast app.

VODLoft is very much based on [Pinchflat](https://github.com/kieraneglin/pinchflat). It takes Pinchflat's idea further,
to many more sites, and can import an existing Pinchflat installation for you.


## Features

- Fully featured, easy-to-use Web UI for navigation and configuration, on your desktop as well as your phone.
- Add channels, playlists and podcasts as collections, and single videos, from YouTube and well over a thousand other sites.
- Search YouTube right from VODLoft, or paste any link to see a preview before you add it.
- Create multiple media profiles for the same collection — for example, automatically maintain separate video and audio downloads.
- Download in audio, 720p, 1080p or 4K, with subtitles and SponsorBlock where the site offers them.
- Organize your library exactly how you want with configurable naming, directory structures, and powerful Jinja templates.
- Automatically embed metadata and artwork, generate NFO files, and download collection artwork for media servers such as Jellyfin and Plex.
- Create private audio or video RSS feeds for your collections and use them in your favorite podcast app.
- Watch your collections as live TV channels in an IPTV app, or open your downloads as a network drive through WebDAV.
- Get told when something needs you, on Discord, Telegram, email or a webhook, and have Jellyfin, Emby or Plex pick up new downloads right away.
- Automatically discover, download, refresh, and clean up media in the background.
- Configure automatic retention rules to remove older content from your server.
- Adopt files you already have, or import an existing Pinchflat installation, so nothing is downloaded twice.
- Grab a single file from a link with Quick download, without adding anything to your library.
- Share VODLoft with your household through user accounts.
- Keeps yt-dlp up to date on its own, because sites change often.
- Built-in support for The Daily Wire, separate from yt-dlp, and for finding NPO Start's programmes. See [Sites](https://github.com/samuelvisser/vodloft/wiki/Sites) for what
  each site can do.

### Best supported sites

VODLoft is more than a front end for yt-dlp. Many popular sites have their own support in VODLoft, made to fit how
that site works: VODLoft uses the site's own words for its creators, lists and episodes (artists and albums on
SoundCloud, hosts and shows on The Daily Wire), tells its kinds of video apart (Shorts, livestreams, clips), and knows
its sign-in, its members-only levels, its video qualities and its search. Two sites go further still: VODLoft talks to
The Daily Wire directly, separate from yt-dlp, and finds NPO Start's programmes itself before yt-dlp downloads them.

| Site | What VODLoft does for it |
|---|---|
| The Daily Wire | Its own built-in support: sign in with your account, members-only episodes your membership covers, live episodes, movies and their extras, browsing the catalogue, and feeds that stream without downloading |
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

### Good to know

- VODLoft never bypasses DRM. Media protected by DRM is still listed, with a **DRM** badge, so you can see what a
  collection contains, but it is never downloaded.
- RSS feeds can stream episodes from YouTube and The Daily Wire without downloading them first. Feeds for other sites
  serve downloaded files, because their stream links expire after a while.


## Running with Docker

The best way to run VODLoft is using its Docker container. Everything is managed for you automatically within the container.


### Quick start: use the published image

Run the following to get started immediately:

```bash
mkdir vodloft && cd vodloft
curl -O https://raw.githubusercontent.com/samuelvisser/vodloft/main/.docker/docker-compose.yml
echo "PUID=$(id -u)" > .env && echo "PGID=$(id -g)" >> .env
docker compose up -d
```

The third line makes VODLoft run as you, so the files it downloads are yours.

Then open http://localhost:5274.

On Debian or Ubuntu you can also install VODLoft with apt, without Docker: see [Installation](https://github.com/samuelvisser/vodloft/wiki/Installation#install-on-debian-or-ubuntu).

See **Volumes** and **Useful environment variables** below for persistence and configuration options. Edit the Compose file in place if you want to change anything beyond the defaults.


### Or create the Compose file yourself

```yaml
services:
  vodloft:
    image: ghcr.io/samuelvisser/vodloft:latest
    restart: unless-stopped
    ports:
      - "5274:80"
    volumes:
      - ./config:/config
      - ./downloads:/downloads
    environment:
      # Set the timezone to your local timezone
      - TZ=UTC
```


### Setup

#### Volumes

* `/config` -- App configuration (`config.yml`), the SQLite database (unless you use PostgreSQL), session secret key, your Source sign-ins, and yt-dlp's updates and cookies file. Persist this directory so your settings, collections, and sign-ins survive container restarts and upgrades.
* `/downloads` -- Downloaded episodes, videos and movies.

#### Useful environment variables

* `TZ` -- Container timezone. Defaults to `UTC`.
* `VL_ADMIN_AUTH__PASSWORD` -- Set this to require a password to access the Web UI. Leave it unset for open access on your local network. Always set this when exposing VODLoft through a reverse proxy.
* `VL_DATABASE_URL` -- Keep the database in PostgreSQL instead of SQLite, for example `postgresql+psycopg://vodloft:password@postgres/vodloft`. [`.docker/docker-compose.postgresql.yml`](.docker/docker-compose.postgresql.yml) sets this up with a PostgreSQL container. An empty PostgreSQL database is filled from the existing SQLite database on its first start. See [Installation](https://github.com/samuelvisser/vodloft/wiki/Installation#choose-a-database).
* `PUID`, `PGID` -- Run VODLoft as this user and group, so downloads belong to them. The Compose files take them from `.env`, where the steps above put your own; without them it is `1000`.
* `UMASK` -- The permissions of new files and folders. Defaults to `022`; `002` lets the group change them too.
* `API_URL` -- Override the API base URL given to the Web UI. This defaults to the relative `/api`, which works out of the box regardless of which host port you map. The Web UI adds the API version itself (`/api/v1/...`), so leave it out here.

Literally every setting VODLoft provides can be managed by environment variables, too. However, I generally do not advise
using environment variables for anything but the above examples. Any setting configured by environment variable cannot be changed in the VODLoft UI.

See the [Settings documentation](https://github.com/samuelvisser/vodloft/wiki/Settings) for all available settings, including their `config.yml` keys, environment variables, defaults, and explanations.
The [wiki](https://github.com/samuelvisser/vodloft/wiki) covers everything else, from your first run to backups and upgrades.


## Special thanks

VODLoft is very much based on [Pinchflat](https://github.com/kieraneglin/pinchflat), an awesome project that
automatically downloads videos from YouTube channels and playlists. Definitely check it out!

Everything VODLoft downloads from YouTube and most other sites goes through [yt-dlp](https://github.com/yt-dlp/yt-dlp),
which does the hard work of keeping up with all those sites.

VODLoft grew out of [WireLoft](https://github.com/samuelvisser/wireloft), an earlier project of mine, and can import a
WireLoft installation.


## License
Copyright (C) 2026 Samuël Visser

VODLoft is free software: you can redistribute it and/or modify it under the terms of the
[GNU Affero General Public License](LICENSE) as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version. If you run a modified version of VODLoft for others to use over a
network, the AGPL asks you to offer them its source code too.


## Disclaimer
This project is not affiliated with or endorsed by YouTube, Twitch, SoundCloud or any other site it can download from.
Only download media you are allowed to, only connect accounts you are authorized to use, and comply with all
applicable terms and laws.
