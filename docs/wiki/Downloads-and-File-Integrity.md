# Downloads and File Integrity

The **Downloads** page is the central place to see actual media-file activity in VODLoft. Profiles describe what VODLoft should do; this page shows what has actually been queued, downloaded, processed, or failed.

Each row represents one media item and Local Media Profile combination, so the same episode can appear more than once when you keep multiple formats.

Files from **Quick download** are not in this list, because they never go into the library. While one is still being made, a **Quick downloads in progress** box at the top of the page shows how far along it is; cancel it or fetch the file on the **Quick download** page. See [[Quick-Download]].

## Download statuses

VODLoft can collection downloads as:

- **Queued** — waiting for a download slot;
- **Downloading** — media is currently being transferred;
- **Processing** — the primary media transfer finished, but artwork, metadata, or final publication is still being completed;
- **Downloaded** — the local file completed successfully;
- **Canceled** — the download was stopped;
- **Error** — the attempt failed;
- **Missing** — VODLoft expected a completed file but cannot find it;
- **Corrupted** — the file exists but failed VODLoft's integrity checks.

Completed downloads are hidden by the default Downloads-page filter so active/problems are easier to see. Enable the **Downloaded** filter when you want full history.

## Download actions

Available actions depend on the current state.

### Prioritize a queued download

A queued item can be **Prioritized**. Prioritized items are chosen before ordinary queued work when the next download slot becomes available. If several queued items are prioritized, the order in which they were prioritized is respected.

### Cancel

Active or queued work can be canceled. Cancellation stops the VODLoft download operation; it does not delete a previously completed media file.

### Retry

Failed, canceled, missing, or corrupted downloads can be retried where appropriate. Queued items do not show Retry because they have not failed—they can be prioritized instead.

When you **re-download an existing file**, VODLoft keeps the previous version available while it transfers the replacement, completes processing, and publishes the new file. It switches to the finished replacement only after successful publication. A failed or canceled replacement leaves the previous completed download intact.

For ordinary files with an unchanged destination, the completed replacement is staged beside the original file and then atomically renamed over it. The recorded file path never changes. If VODLoft crashes during publication, the existing startup filesystem recovery verifies file identities and finishes any interrupted replacement without downloading everything again.

When the output destination changes or a local HLS bundle cannot be replaced as one file, VODLoft publishes the new version separately before retiring the old one. Files modified outside VODLoft are never deliberately overwritten. Re-downloads can temporarily require enough disk space for both versions.

### Download log

Open the download log when you need to understand why a particular item failed or was retried. This is usually more useful than starting with the complete application log because it focuses on that media item.

### Delete a download

Open a download's log and press **Delete** to remove that one download: its record, its history, and the files VODLoft wrote for it (the media, artwork, NFO, subtitles and any unfinished parts). VODLoft asks you to confirm first and stops the download if it is still running. When a file cannot be removed, the record is kept and VODLoft says why, so nothing is left behind on disk without a record. A Download Profile that still covers the episode may download it again. This is separate from the **Delete** buttons on the Downloads page, which only remove records whose file is Absent or Missing and never touch files on disk.

## Download limits and retries

The system-wide defaults are:

| Setting | Default |
| --- | ---: |
| Concurrent downloads | 5 |
| Maximum attempts | 3 |
| Timeout per attempt | 600 seconds |

These are configured under **Settings → Downloads**.

A download that keeps failing, such as a video blocked in your country, waits longer before a Download Profile tries it again by itself: an hour after 3 failed attempts, six hours after 6, and a day after 9 or more. After a week of failing every time, it is no longer tried by itself, and its log says **Automatic retries stopped**. **Retry** on the download tries it right away and starts the count again.

The concurrency limit applies to primary-media transfers. A completed transfer releases its slot while local processing continues; auxiliary downloads and expensive local work have separate bounded capacity.

Higher concurrency is not always faster. Your internet connection, the site, CPU, FFmpeg work, and storage can all become bottlenecks.

### When YouTube only offers 360p

Sometimes YouTube *throttles* a downloader: it then serves only 360p and holds back the better versions a video has.
VODLoft notices this and does not keep the 360p file. Instead, the download waits an hour and tries again, and the
download queue says so: **Waiting until 15:40…**. The other automatic downloads from that Site wait too, because
they would get the same 360p. A download you start yourself from the Download button goes right away.

After three tries VODLoft keeps the best file it got. When the upgrade check is on for the Download Profile, it
downloads the better version later (see [[Download-Profiles#upgrade-check]]). A video that really only exists in
360p is downloaded at once: VODLoft only waits when YouTube says it held better versions back.

### When the disk is almost full

VODLoft keeps some space free on the disk it downloads to: 1 GB unless `minFreeDiskMb` under `health` in `config.yml` says
otherwise. When the disk has less free than that, downloads do not start, because a download that runs out of room
fails halfway. They stay in the download queue as **Disk full…**, and the Home page says how much is free and that the
disk is almost full. Once there is room again, VODLoft starts them by itself within a minute.

A download also waits before it starts when its file would not fit, or when another disk it writes to (such as the
temporary folder, or a disk mounted inside the download folder) is the one that is full.

You don't have to tell VODLoft when you made room: it looks again every minute. **Retry** on a waiting download makes it
look right away.

While the disk is almost full, the Stream Video Cache prepares no new videos either; apps can still play what it
already has. Moving downloads to another disk, from the Move dialog, the Seasons dialog or a Local Media Profile, is
refused when the files and the space VODLoft keeps free would not fit there. A move on the same disk only renames the
files, so it needs no room.

## Direct and temporary download modes

VODLoft supports two ways of handling incomplete downloads.

### Save directly to downloads

Download work happens in the destination area. This avoids a final publication copy. Remuxing and metadata embedding also happen on the destination filesystem.

### Save to temporary folder first

Incomplete download and processing work stays in the configured temporary folder. The completed media is placed in its final library location only when it is ready. In Docker, the default temporary folder is container-local so network-backed media libraries are only written during final publication.

This is useful when a media server watches your final library and should never see partial files.

The system default is configured in **Settings → Downloads**, and individual Local Media Profiles can inherit or override it. See [[Local-Media-Profiles#download-behavior]].

## Video MP4 output

By default, VODLoft remuxes downloaded HLS video into MP4.

This changes the container format without re-encoding the video, so it is much faster than converting the video itself and does not intentionally reduce quality.

FFmpeg must be available at the configured path. The Docker image already includes it.

## Where files are stored

A Local Media Profile produces a path beginning with `/downloads/`. VODLoft resolves that against the configured **Download root**.

The supplied Docker setup mounts the host's `./downloads` directory at `/downloads` inside the container.

See [[Local-Media-Profiles]] for output templates and filename rules.

## Automatic file checks

VODLoft periodically checks recorded downloads so problems caused by external file changes do not remain invisible.

By default:

- download verification runs every **2 hours**;
- the file watcher checks tracked files every **10 minutes**.

These schedules can be changed in **Settings → Downloads**.

### Missing files and renames

When a completed file is no longer at its recorded path, VODLoft can recognize some same-folder renames and update the stored path automatically.

It does not treat your entire media library as a general filesystem index. If you manually move a file to another directory, VODLoft may mark the original download as missing.

A Download Profile downloads a missing file again when the folder it was in is still there, such as after you deleted the file. When the folder is gone too, as when the disk with your downloads is not mounted, VODLoft leaves it missing instead of downloading everything again onto another disk. It finds the files once the disk is back. To download such a file again on purpose, use **Retry** on the download.

For reorganizing VODLoft-managed media, change the Local Media Profile output template and use VODLoft's own workflow rather than moving files around externally whenever possible.

### File-size verification

With **Verify file size** enabled, VODLoft marks a completed file as corrupted if it is empty or smaller than the size recorded when the download completed.

This is a lightweight integrity safeguard. VODLoft does not continuously calculate a full checksum of every healthy media file.

If a file is marked corrupted, check the actual storage first if you suspect a disk, NAS, or filesystem problem, then use Retry when you want VODLoft to download it again.

## Retention and automatic deletion

Automatic retention for collection episodes comes from Podcast Download Profiles.

A rolling date or episode-count limit can optionally delete downloads that fall outside the active window. If the **And delete them …** switch is off, the limit affects new download selection but leaves older files already on disk alone.

See [[Download-Profiles]].

## RSS feeds and local files

An RSS Stream Profile with **Use Downloads** can serve suitable completed files from the download library.

If no acceptable local file is available:

- a feed for a site that can stream, such as YouTube, streams the episode from the site when its stream, such as **Use YouTube stream**, is also enabled;
- a downloads-only feed cannot serve that episode until a suitable local file exists.

See [[Podcast-RSS-Feeds]].