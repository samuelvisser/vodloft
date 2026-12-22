# Messages and actions

VODLoft can tell you when something happens, and do something about it: push a message to your phone, send it to
Discord, Telegram, email or any of the 100+ services Apprise supports, refresh your Jellyfin, Emby or Plex library,
call a webhook, or run your own script.

Administrators set this up in **Settings › Messages and actions**. Everyone can choose their own push messages in
**Account › Notifications**.

## Out of the box

A new VODLoft only tells administrators about what needs them, as a push message to the devices where they turned
push on:

- **when any problem happens**, such as a download that failed after its retries, a sign-in that expired, the disk
  almost full, or a task or media server that keeps failing;
- **when VODLoft needs a choice**, such as a new playlist a channel collection is set to ask about, or downloads that
  wait to be moved to another season;
- **when a VODLoft update is out** (once per version).

A daily summary at 08:00 is already there but switched off, so it is one switch away. New downloads are not a shared
default, because they are the noisy ones: each person chooses them on their own page.

Downloads that fail for the same reason in one Collection are sent together, and again only after a day.

What counts as a problem, a choice, a tip or news, and where each shows, is explained in [[What-VODLoft-Tells-You]].

## Destinations and services

The first list holds everywhere VODLoft can send a message or that it can call:

- **Push to the installed app** is built in. Each person turns it on per device (see below).
- **Send a message** goes through [Apprise](https://appriseit.com/services/). Pick a service and fill in its fields,
  or paste an Apprise URL. The test button sends a test message.
- **Jellyfin, Emby and Plex** get a library refresh. Enter the address and the API key (for Plex, the Plex token).
  By default only the changed folder is refreshed, and refreshes are collected for about a minute, so 40 downloads in a
  row are one refresh. If the media server sees your files under another path, fill in the path mapping: see
  [Connecting a media server](#connecting-a-media-server) below.
- **Webhook** sends the details as JSON to an address. The form shows exactly what it sends. A failed call is tried
  again three times over a few minutes.
- **Script** runs an executable from the `scripts` folder next to your `config.yml` (`/config/scripts` in Docker).
  VODLoft never stores the script itself, stops it after its time limit, and writes its output to the log. The script
  receives `VODLOFT_EVENT`, `VODLOFT_TITLE`, `VODLOFT_MESSAGE`, `VODLOFT_COLLECTION`, `VODLOFT_EPISODE`,
  `VODLOFT_FILE_PATH` and `VODLOFT_FOLDER` as environment variables. Its test runs it on the newest download.

Passwords, API keys and tokens are stored encrypted and never shown again; the list shows a safe version. Adding a
destination does not change any rule: you add it to the rules you want.

When a destination fails, its row says so with the error. A media server, webhook or script that keeps failing
is a problem: Home shows it under Needs attention, and the default "any problem" rule tells administrators.

## Connecting a media server

VODLoft can tell Jellyfin, Emby or Plex to look at a folder as soon as something in it changes, so new episodes show
up within a minute instead of at the next scheduled library scan.

1. In **Settings › Messages and actions**, choose **Add destination or service**, then Jellyfin, Emby or Plex.
2. Fill in the **Address** VODLoft can reach the server on, such as `http://192.168.1.10:32400` for Plex or
   `http://jellyfin:8096` for Jellyfin in the same Docker network.
3. Fill in the **API key** (Jellyfin and Emby: Dashboard › API Keys) or the **Plex token** (the form links to Plex's
   guide on finding it).
4. Fill in the **path mapping** if the server sees your downloads under another path (see below).
5. Choose **Test the connection**, then **Add**, and add the new destination to a rule, such as the one for new
   downloads.

### The path mapping

VODLoft tells the media server *which folder* changed. That only works when both use the same name for that folder.
Often they don't: VODLoft runs in Docker and sees your downloads as `/downloads`, while the media server sees the same
files somewhere else. The path mapping translates one into the other.

- **Path in VODLoft** is your download folder as VODLoft sees it. With the standard Docker setup this is `/downloads`:
  the part after the colon in the `volumes` line of VODLoft's `docker-compose.yml` (`./downloads:/downloads`).
- **Path in Jellyfin, Emby or Plex** is the same folder as the media server sees it. Look at the folders of your
  libraries: in Plex under **Settings › Manage › Libraries**, **Edit** a library, then **Add folders**; in Jellyfin
  and Emby under **Dashboard › Libraries**.

Find the folder in your media server's library that holds your VODLoft downloads, and fill in the same folder on both
sides. Some examples:

| Your setup | Path in VODLoft | Path in the media server |
|---|---|---|
| Both in Docker, the media server mounts the downloads as `/media` | `/downloads` | `/media` |
| Plex on Windows, which sees the downloads folder as drive `D:` | `/downloads` | `D:\` |
| Plex on Windows through a network share | `/downloads` | `\\nas\downloads` |
| The media server sees the same path as VODLoft | leave both empty | |

When both fields are filled in, the form shows one of your folders as VODLoft sees it and as the media server will
be told it, such as `/downloads/Video/Show` as `D:\Video\Show`. Check that the second one is a folder you can find
in your media server. For Plex, **Test the connection** also checks that one of your Plex libraries holds your newest
download's folder, and tells you when the mapping is off.

Library folders only count when they hold the downloads. If Plex's library folder is `D:\Video` and VODLoft saves to
`/downloads/Video/...`, map `/downloads` to `D:\`, not to `D:\Video`.

If you can't get it to match, choose **The whole library** under **What to refresh**. VODLoft then refreshes every
library instead of only the changed folder, which needs no path mapping but makes the server scan more.

## Rules

Each rule is a sentence: *When an episode is downloaded in any Collection, refresh Jellyfin and send it to Discord.*

- **When**: a whole level, such as *any problem happens*, *VODLoft needs a choice* or *VODLoft has a tip*, or one
  kind of thing under it: an episode is downloaded, replaced by a better version, or deleted; a download fails; new
  episodes are found but not downloaded (for Collections that download nothing by themselves); a sign-in expires; a
  task or destination keeps failing; work that holds up all other work stops making progress; the disk is almost full; a download disk is read-only; VODLoft has no permission to change some of its downloads; an update is out; a channel collection finds a new
  playlist; or, for a daily summary, anything happens.
- **In**: any Collection, or only the ones you choose.
- **Then**: push it to administrators, and/or send it to destinations. Media servers, webhooks and scripts only run for
  downloads, replacements and deletions.
- **Send it**: right away, grouped per Collection once an hour, or in a daily summary at a time you choose.
- **Again every day while it stays open**: for problems, choices and tips, which stay on Home until they are dealt
  with, the rule can send them again once a day for as long as they do.

New downloads of one Collection that arrive close together always go out as one message, so a backlog of 40 episodes
is one message, not 40.

Switch a rule off to keep it without using it. **Restore default rules** brings back any default rule you deleted,
without touching your own rules.

The **History** section shows what was sent lately, and why something failed.

## Your own notifications

**Account › Notifications** is each person's own page:

- **This device**: turn push on for the browser or phone you are using. Push needs VODLoft over HTTPS. On an iPhone or
  iPad, first add VODLoft to the home screen from the share menu, then turn it on from the installed app.
- **What to push me about**: your own rules. A new account starts with "my Quick download finishes" on and "an episode
  is downloaded in Collections I added" off. You can choose anything you are allowed to see, such as any problem, or
  the choices VODLoft waits for in Collections you added. You only ever hear about Collections you can see, and how an
  action ended only ever reaches whoever started it.
- **Sent to you in the last 30 days**.

## Installing VODLoft as an app

VODLoft can be installed like an app from your browser (for example **Add to Home Screen** on a phone, or the install
button in the address bar on a computer). The installed app opens without the browser around it, shows an offline page
when your server cannot be reached, and can receive push messages.
