# Podcast RSS Feeds

VODLoft can expose a managed collection as a private podcast or video RSS feed. The feed can use downloaded files, stream episodes straight from the collection's site, or combine both approaches. YouTube and The Daily Wire can stream; feeds for other sites use downloaded files only.

> [!CAUTION]
> **Treat the complete RSS feed URL like a password or API key.** It contains a secret token that gives access to the feed without requiring the VODLoft administrator login. Anyone who obtains the URL can use the feed access you configured.

If a URL leaks, regenerate it from the Stream Profile. The old token stops working immediately for new requests.

## Before creating a feed

You need:

1. the collection in your VODLoft Library;
2. a sign-in on the collection's site if the feed streams members-only media from it;
3. suitable local downloads if you want the feed to use downloaded files;
4. a VODLoft hostname that the podcast client can reach.

A LAN-only feed can use a local hostname or IP. For a phone away from home, use your own HTTPS reverse proxy, VPN, or another secure route back to VODLoft.

## Choose where media comes from

An RSS Stream Profile has two independent media sources.

### Use Downloads

VODLoft serves suitable completed files already stored in your local download library.

This is the best option when you want predictable local playback and do not want the podcast client to fetch that episode from its site again.

### Use the site's stream

The switch is named after the collection's site, such as **Use YouTube stream**. VODLoft obtains the episode media from the site when the podcast client requests it.

This makes it possible to expose episodes you have not kept locally, including a much larger back catalog. The option is only offered for collections on a site that can stream: YouTube and The Daily Wire.

A custom collection can hold links from several sites, and each site offers its own choices: YouTube streams and has HLS video, Vimeo only has downloads. A stream profile keeps its settings per site. A setting every site offers the same choices for shows once, near the top of the form. Where the sites differ, it shows in a folding section per site, and a setting a site has only one choice for isn't shown for it. Episodes from a site that can't stream only appear in the feed once they are downloaded.

When you add a link from another site later, its section is marked **New Site** the next time you open the profile. Its episodes use the settings shown there until you save the profile.

### Use both

When both options are enabled, VODLoft prefers a suitable local download and streams from the site when no acceptable local file exists.

This is a useful default for many users: keep recent episodes downloaded for fast access while still allowing older episodes to remain available through the feed.

## Enable or disable a feed

**Enable streaming** controls whether the Stream Profile is active. Disabling it keeps the profile settings but makes that feed unavailable until you enable it again.

## Preferred format

Choose the audio or video format you want the feed to prefer.

When **Use Downloads** is enabled, VODLoft looks for completed local files that match the requested media type.

### Prefer exact match

- Enabled: VODLoft prefers an exact downloaded video format. If only a different local video resolution exists, VODLoft streams from the site instead.
- Disabled: VODLoft can use another suitable downloaded video resolution before streaming from the site.

VODLoft never treats audio as a substitute for a local video file or vice versa.

If no acceptable local file exists and the site's stream is enabled, the feed streams the episode from the site.

## Episode types

Choose which episode types should appear in the feed. Each site has its own: YouTube has **Video**, **Short** and **Livestream**, and most other sites only **Video**. The Daily Wire has **Episode**, **Ep. Extra**, **Trailer** and **Auxiliary**.

Items outside the selected types are left out of the feed.

## Limit the feed size

**Maximum episodes in RSS feed** controls how many of the newest eligible episodes are listed.

- `0` — expose the complete eligible history.
- Any positive value — expose only that many newest eligible episodes.

This only limits the RSS listing. It does not delete episodes or downloaded files from VODLoft.

A smaller value can help podcast apps that struggle with very large feeds.

## Video podcast output

A video feed chooses how its video reaches your podcast app. Podcast apps differ a lot in what they can play, so most outputs come with a fallback.

- **HLS video stream with audio fallback** (recommended): streams the video in several qualities, so the app can pick one that suits its connection. An app that cannot play HLS video gets the audio instead.
- **Serve as mp4 with audio fallback**: a normal MP4 file, which almost every video podcast app plays, with audio for apps that can't. When the episode is streamed from its site, VODLoft may first have to prepare the MP4, so the first play can take a while.
- **Serve mp4 video only**: a normal MP4 file without an audio fallback. Not recommended while the site's stream is used.
- **HLS video stream with mp4 fallback**: HLS for apps that can play it, and an MP4 for the rest, so an app that plays video at all always gets video.

The HLS outputs are offered when the episodes have HLS video: streamed from YouTube or The Daily Wire, or downloaded with a profile that keeps an **HLS bundle**.

A suitable downloaded file always comes first: these choices only change what happens when VODLoft streams the episode from its site. A useful setup is to keep a small number of recent episodes downloaded while older episodes stream.

## Streaming from YouTube

VODLoft looks every episode up on YouTube when your podcast app first plays it, which takes a few seconds. Audio always goes through VODLoft, about 60 MB per hour. When YouTube offers no M4A audio for a video, VODLoft converts it to AAC while it plays, and seeking is then slightly less precise. Because of this, your podcast app must be able to reach VODLoft, also away from home (see [[Security-and-Remote-Access]]).

YouTube streams video at 360p, 720p or 1080p. Higher resolutions only exist as video formats many podcast apps cannot play, so download the episodes if you want those. How the video reaches your app depends on the video podcast output:

- **HLS** plays straight away at up to the feed's resolution, and lets the app pick a lower one on a slow connection.
- **MP4** at 360p plays straight away too: it is YouTube's only video that comes with sound in one file. At 720p and 1080p, VODLoft first joins YouTube's separate video and audio into one file. Until that file is ready, the episode plays at 360p. VODLoft starts on the newest episodes of the feed as soon as your podcast app fetches it, so those are usually ready before you play them. The files are kept in the Stream Video Cache.

With YouTube streaming disabled, a feed serves only downloaded episodes. For an HLS output, those need a Download Profile with **HLS bundle**, which keeps YouTube's 360p, 720p and 1080p together just like the stream. Other sites downloaded with yt-dlp have no HLS video, so their feeds offer MP4 outputs only.

### Proxy video through VODLoft

With **Proxy video through VODLoft**, VODLoft fetches YouTube video and passes it on to your podcast app. This is on by default, because it plays most reliably: when YouTube refuses a link, VODLoft looks the video up again before your app notices. The cost is bandwidth: every video you watch goes through your VODLoft server's internet connection twice, once down from YouTube and once up to your app.

With it off, your podcast app fetches the video straight from YouTube. It still asks VODLoft for each part, and VODLoft sends it on to YouTube with a link that has not expired yet, so long videos and videos you come back to later keep playing.

A YouTube feed with an HLS output can also list videos while they are live (see below). Your podcast app plays the live video straight from YouTube, or through VODLoft with **Proxy video through VODLoft**. Audio-only playback of a live video comes as one endless stream without seeking, and many podcast apps play the video instead.

## Live episodes

A video feed that uses HLS can also list episodes while they are still live, so you can listen or watch along.

Live episodes are available for YouTube channels and playlists and for The Daily Wire's shows.

- With the site's stream enabled, live episodes always appear.
- Without it, the feed only shows what your downloads can provide. A live episode is then listed only when your Download Profiles will download all of its media once it is published, for example both the audio and the HLS video for **HLS video stream with audio fallback**. If only part of the media is set to download, live episodes do not appear, and the Stream Profile shows a warning.

## Copy and edit the feed URL

After a Stream Profile is created, VODLoft shows its private RSS URL with **Copy** and **Regenerate** actions.

The URL looks similar to:

```text
https://vodloft.example.com/feeds/rss/<secret-token>/<collection-slug>.xml
```

The hostname is editable. This is useful when VODLoft sees an internal hostname but your podcast app needs a different LAN or public hostname.

Keep the token and feed path intact unless you deliberately regenerate the token.

## Add the feed to a podcast app

Most podcast apps have an option such as **Add by URL**, **Private feed**, or **Subscribe by RSS URL**.

1. Copy the complete VODLoft RSS URL.
2. Paste it into the podcast app.
3. Save or follow the feed.
4. Refresh the app if it does not fetch immediately.
5. Test an episode and confirm the expected audio/video behavior.

The podcast app does not need the VODLoft administrator password. The secret URL is the feed credential.

## Reverse proxies and remote access

A remote podcast client must be able to reach both the feed and the media URLs it contains.

When using a reverse proxy:

- forward the entire `/feeds/` path tree, not only the `.xml` feed: the media are under it too;
- use HTTPS whenever the feed travels over an untrusted network;
- do not require the normal VODLoft web-login flow for RSS paths unless your podcast client explicitly supports the extra authentication method.

See [[Security-and-Remote-Access]].

## Members-only content

VODLoft streams members-only media with the sign-in of your VODLoft instance on that site. That account must already have access to it.

The RSS token does not give anyone a membership of the site. It delegates access to the feed capability your VODLoft instance already has, which is why the URL must be kept private.

## Regenerate a leaked URL

If a feed URL is exposed:

1. Open the Stream Profile.
2. Click **Regenerate** beside the feed URL.
3. Replace the old URL in your podcast clients.
4. Remove the old URL from anywhere it was shared or stored publicly.

Previously downloaded media on another device cannot be recalled, but new requests using the old token are rejected.

## Troubleshooting

### The podcast app cannot add the feed

Try opening the same RSS URL from a device using the same network path. If it cannot reach VODLoft, check the hostname, DNS, firewall, VPN, reverse proxy, and HTTPS certificate.

### It works at home but not away from home

The feed probably uses a LAN-only hostname or your remote-access path is not forwarding `/feeds/`. Edit the Stream Profile URL to use the reachable hostname.

### Video plays as audio

If you selected **HLS video stream with audio fallback**, the app may not support HLS video properly. Try **HLS video stream with mp4 fallback**, or **Serve as mp4 with audio fallback** for broader compatibility.

### MP4 video takes a long time to begin

That is expected the first time VODLoft must prepare an MP4. Keep recent video episodes downloaded locally if you want immediate playback for new episodes.

### Some episodes are missing

Check:

- selected episode types;
- preferred format;
- **Prefer exact match**;
- **Use Downloads** / the site's stream;
- **Maximum episodes in RSS feed**.

A downloads-only feed cannot serve an episode without a suitable completed local file.

### An old URL still appears to work after regeneration

The podcast client may be showing cached feed data or media it previously downloaded. New requests to VODLoft using the old token are invalid.