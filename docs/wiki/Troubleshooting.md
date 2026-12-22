# Troubleshooting

Start with the symptom you can see in the VODLoft interface. The **Home** page lists under **Needs attention** everything that is broken or waits for you, such as a download that keeps failing, a sign-in that stopped working or a disk that is almost full, while individual downloads have their own logs. See [[What-VODLoft-Tells-You]].

For exact setting names and defaults, see [[Settings]].

## The VODLoft page does not open

With the supplied Docker Compose file, VODLoft listens on port `5274`: open `http://<your-server>:5274`. If another
program already uses that port, change the first number of `5274:80` in the compose file. `docker compose logs vodloft`
shows why VODLoft stopped, for example when it cannot write to `/config`.

## Permission denied, or downloaded files belong to root

VODLoft runs as the user `PUID` and `PGID` name, or as user 1000 without them. Set them to the user that owns your
media folders, and make sure that user may write to `/config` and `/downloads`. Before 1.0, VODLoft ran as root
without them, so older files may belong to root; VODLoft gives the ones it downloaded to its new user on its first
start. See [[Installation#run-as-your-own-user]], also for downloads on a network share.

When VODLoft has no permission to delete, move or update a file, the download stays in VODLoft and Home shows it. For
a file VODLoft downloaded that is a problem to fix. For a file it adopted, through an import or by matching existing
files, it is a tip you can dismiss, since you may keep such files read-only on purpose. Both have a list of steps,
**How do I give VODLoft access?**, with commands for exactly those files to copy and paste into a terminal. So does
the error when you move or update such a file yourself. When you try to delete one, the steps delete it for you
instead: run the command, then delete the download in VODLoft again. VODLoft notices within 15 minutes that it has
access again.

## Locked out of VODLoft

If nobody can sign in any more, see [[User-Accounts#locked-out]].

## A new episode is not visible yet

1. Open the collection and check its recent sync history.
2. Use **Sync now** if you do not want to wait for the next automatic check.
3. If a sync completed but found nothing, the site may not show the episode to everyone yet, or only to members: see [Members-only media is not found or fails](#members-only-media-is-not-found-or-fails).
4. If the episode is already listed but is upcoming, live or still processing, VODLoft will continue following it automatically.

YouTube and most other sites get a quick check for new videos about every 10 minutes, and other collections are checked every **30 minutes** by default. See [[Automation-and-Background-Tasks]].

## An episode has an old title, image, or number

Sites such as YouTube can change an item's information after publication. VODLoft looks recent episodes and videos up again for a while, on the schedule of their Site under **Settings → Automation**. See [[Automation-and-Background-Tasks]].

Use **Sync now** when you want to check the collection immediately. If the problem persists much longer, check the item on the site itself to confirm whether its information has actually changed. **Refresh info from** the site in the collection's **Actions** menu looks up every episode again and, with **Write new metadata into files** on, writes what it finds into the downloaded files.

## A live episode has no download yet

Seeing an episode in the Library does not necessarily mean it can be downloaded yet. VODLoft never records a stream while it is live: an upcoming or live episode downloads once its site publishes the recording.

On The Daily Wire, also check the Download Profile's:

- **Download with countdown** — whether VODLoft may download the early countdown version;
- **Download again as the final version** (in the Upgrade check card) — whether an early copy should later be replaced;
- whether the profile's episode types include this item.

If countdown downloading is disabled, waiting for the final version is expected behavior.

## VODLoft stopped discovering episodes automatically

Check:

- **Settings → Automation → Enable background scheduler** is enabled;
- the **Find new episodes** schedule is valid;
- `TZ` is correct;
- Home/download logs for recent errors;
- the site's sign-in, when the collection needs one.

Try **Sync now** on one collection. If manual sync works, the problem is more likely related to scheduling than to the site.

## Downloads stay queued

VODLoft allows **5 simultaneous downloads** by default. When all slots are occupied, additional items wait as Queued.

You can use **Prioritize** on a queued item when you want it selected before ordinary queued work as soon as a slot becomes available.

A queued download can also wait on purpose, and then says why:

- **Waiting for disk space**: the download disk is almost full. Downloads start again by themselves once there is room. See [[Downloads-and-File-Integrity#when-the-disk-is-almost-full]].
- **Paused**: **Pause downloads at night** is on. See [[Settings#speed]].
- The site reached its **Automatic downloads per day**. See [[Download-Profiles#global-download-controls]].
- The episode download delay after publication has not passed yet.

If nothing is actually downloading, check Home and the Downloads page for failed or stalled work.

## Downloads are slow

Check:

- **Concurrent downloads**;
- internet bandwidth;
- disk or NAS performance;
- whether several downloads are also being processed by FFmpeg;
- the site itself, which may limit how fast it serves downloads.

Increasing concurrency can make performance worse when the real bottleneck is storage, CPU, or bandwidth.

## A download failed

Open its **Download log** first. Common causes include:

- a temporary internet problem;
- the media not being available on the site yet;
- expired or unavailable upstream media;
- authentication/membership problems;
- storage permission or capacity problems;
- FFmpeg errors during local processing.

Use **Retry** once the underlying problem is resolved.

## A YouTube or other site's download or lookup stopped working

Sites change often, and an outdated yt-dlp is the most common cause. Open **Settings → Sites** and use **Update now** on the yt-dlp card, then retry. The card also shows when yt-dlp was last updated and whether the last update failed.

If the video needs a signed-in viewer, such as an age-restricted or members-only video, give its site a cookies file under **Settings → Sites → Authentication**. The same helps when YouTube answers "Sign in to confirm you're not a bot".

When YouTube holds a video's better resolutions back, VODLoft does not keep the low-resolution file: its downloads
wait a while and are tried again by themselves, and the download says so. For a site yt-dlp has no dedicated support for, labelled "Other sites · best effort", VODLoft may not find a video on the page at all.

## An item shows a DRM badge

The site reported the media as protected by DRM, or a download failed because of it. VODLoft cannot download such media and will not retry it. On some sites, such as NPO Start, this often applies to whole seasons. See [[Sites#media-protected-by-drm]].

## Video was not produced as MP4

Check **Settings → Downloads**:

- **Remux downloaded video to MP4** is enabled;
- **FFmpeg executable** points to a working FFmpeg installation.

The normal Docker image already includes FFmpeg.

Remuxing changes the container format without re-encoding the video.

## Temporary download mode is not writing to the final library yet

That is expected while the download or local processing is incomplete.

With **Save to temporary folder first**, VODLoft keeps incomplete work in the configured temporary folder and only publishes the completed media into its final destination afterwards.

Check the Download page for the current progress/status before looking for the final file.

## A downloaded file is marked Missing

VODLoft could no longer find the completed file at the path it recorded.

Check:

- whether the file was manually moved or renamed;
- whether the download/root mount changed;
- whether a NAS or network share is currently mounted and reachable;
- permissions on the media directory.

VODLoft can recover some same-folder renames, but it is not a general filesystem index and may not follow a file moved into another directory.

## A file is marked Corrupted

With **Verify file size** enabled, VODLoft considers a completed file corrupted when it is empty or smaller than the size recorded when the download completed.

Check the actual file and storage health. If the storage is healthy and you want a fresh copy, use **Retry**.

## Output paths contain unexpected characters

Check the profile's **Filename restrictions**, or **Settings → Downloads → Default filename restrictions** when the profile uses System:

- **Minimal restrictions** preserves most punctuation and Unicode;
- **Windows-compatible filenames** turns characters Windows cannot use into look-alikes, such as `：` for `:`, as yt-dlp does;
- **Restricted filenames** creates conservative ASCII-style names.

See [[Local-Media-Profiles#filename-restrictions]].

## A Local Media Profile template will not save

Check that:

- the rendered path begins with `/downloads/`;
- the template ends with `.ext`;
- variables are available for that profile type;
- the Jinja syntax is valid;
- a Video profile includes an item-specific value such as `{{ title }}` or `{{ media_type }}` so movies and extras cannot use the same path.

Jinja setup statements may appear before `/downloads/` as long as they do not output text.

Use the template editor's preview and variable picker to locate the problem. See [[Local-Media-Profiles]].

## A setting ignores the value saved in the UI

An environment variable may be overriding it.

The Settings page identifies fields controlled by environment variables. Change the deployment value instead of repeatedly changing the UI field.

For normal use, precedence is:

```text
environment > config.yml > defaults
```

The timezone uses `TZ`.

## The Settings UI did not write every default to `config.yml`

That is normal. VODLoft stores only values you changed. Missing keys continue to use their current defaults.

## RSS feed returns 404 or is unavailable

Check:

- the Stream Profile is enabled;
- the URL uses the current token;
- the token was not regenerated while the podcast app still has the old URL;
- your reverse proxy forwards `/feeds/` to VODLoft, without a login in front of it.

## RSS feed is empty or some episodes are missing

Check:

- at least one of **Use Downloads** or the site's stream, such as **Use YouTube stream**, is enabled;
- selected episode types;
- preferred format;
- **Prefer exact match**;
- **Maximum episodes in RSS feed**.

A downloads-only feed cannot expose media for an episode when no acceptable completed local download exists.

## RSS works in a browser but not in the podcast app

The browser and podcast app may not be using the same network path.

Check:

- whether the hostname is LAN-only;
- DNS from the client;
- HTTPS certificate validity;
- firewall/VPN access;
- reverse-proxy forwarding for `/feeds/` media as well as the XML feed;
- whether the podcast provider fetches feeds from cloud servers instead of directly from your device.

The Stream Profile URL can be edited to use the correct reachable hostname while retaining its token/path.

## RSS video plays as audio

When using **HLS video stream with audio fallback**, the podcast app may not support HLS video correctly and may choose the audio fallback.

Try **HLS video stream with mp4 fallback**, or **Serve as mp4 with audio fallback** for broader video compatibility.

## RSS MP4 takes a long time to start

If the episode is not already downloaded or cached, VODLoft must prepare the complete MP4 before conventional playback can begin.

For faster access to recent episodes, keep a small recent video window downloaded locally and enable **Use Downloads** on the RSS profile.

## Members-only media is not found or fails

Members-only, subscriber-only and age-restricted media needs a sign-in on its site. Open **Settings → Sites → Authentication** and check the site's row: it should say **Signed in**, or have a cookies file, and not **Sign-in not working**. Also confirm that the same account can watch the video on the site itself. A cookies file stops working when you sign out in the browser it came from; export a new one.

A download the site refuses for this reason shows as **Locked**, not as an error. See [[Collections-and-Library#locked-media-members-and-subscribers-only]]. For The Daily Wire, see [[The-Daily-Wire#when-members-only-content-stops-working]].

## An episode disappeared or shows Removed

When a site no longer has an episode, or has nothing usable for it, VODLoft removes it if it has no downloaded files, and keeps it with a **Removed** tag if it does. An episode that just went live gets 4 hours to be published first. See [[Automation-and-Background-Tasks#episodes-their-site-no-longer-has]].

## Database errors or `database disk image is malformed`

Stop VODLoft before doing anything else and make a copy of the complete `/config` directory.

Do not run multiple VODLoft backends against the same SQLite database. A common development mistake is running a local backend and a Docker instance that both use the same `vodloft.db` at the same time.

If the database reports structural corruption, restore a known-good `/config` backup when available. Avoid repeatedly restarting or running migration commands against a database that is already reporting corruption.

See [[Backups-and-Upgrades]].

## Problems after restoring a backup

Make sure you restored the **entire `/config` directory**, not only `vodloft.db`. The application key, site sign-ins and cookies files live alongside the database/configuration.

If the hostname changed, update RSS Stream Profile URLs as well.