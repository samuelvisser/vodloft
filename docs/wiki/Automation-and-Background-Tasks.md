# Automation and Background Tasks

VODLoft performs routine work automatically so you do not have to keep refreshing collections or manually checking every download.

For most installations, the defaults are a good balance between keeping content current and avoiding unnecessary requests to the sites you use.

## Default automation

| What VODLoft checks | Default |
| --- | --- |
| New videos on YouTube and most other sites (quick check) | About every 10 minutes |
| A full re-scan of those collections | Once a day, at 04:00 |
| New episodes on other collections, such as The Daily Wire's shows | Every 30 minutes |
| Upcoming streams and premieres | Every hour, every 2 minutes around their start, every 5 minutes while live |
| Recent episode metadata | 1h, 6h, 24h and 3d after publication; YouTube 30m, 2h, 6h, 24h, 3d, 7d and 14d |
| Collection health check | Once a night, at 04:00 |
| Download verification | Every 2 hours |
| Tracked files on disk | Every 10 minutes |
| Stalled task timeout | 20 minutes without anything new; three times that for finding new episodes |
| yt-dlp update | Once a week, checked daily and at startup |

The yt-dlp update runs on its own schedule. You can also start it from the Sites tab with **Update now**. Everything else can be adjusted from **Settings**, but there is usually no need to make them more aggressive.

## Finding new episodes

For YouTube and most other sites, a **quick check** looks only at a collection's newest videos and adds what is new, about every 10 minutes. With a YouTube Data API key, VODLoft checks each YouTube collection as often as the key's daily quota allows. A full re-scan once a day catches anything a quick check missed, and refreshes the titles, descriptions and thumbnails of videos VODLoft already has. Collections on sites without quick checks, such as The Daily Wire, are checked every 30 minutes. See [[Settings#episode-discovery-and-monitoring]].

This is the normal automatic discovery process. It does not mean every episode is downloaded; Download Profiles decide what happens after an episode has been found.

### Sync now

Use a collection's **Sync now** action when you know something new has appeared on its site and you do not want to wait for the next scheduled check.

The collection keeps recent synchronization results so you can see whether VODLoft checked successfully and whether anything new was found.

## Following live and newly published episodes

An episode can become visible before it can be downloaded, such as an announced livestream or premiere. VODLoft therefore keeps looking up episodes that are still upcoming, live or being processed by their site: every hour while upcoming, every 2 minutes from 15 minutes before the start until an hour after, and every 5 minutes while live. Once the episode is published, the frequent lookups stop and your Download Profiles take over. See [[Collections-and-Library#upcoming-streams-and-premieres]].

On The Daily Wire, live episodes first appear with a countdown at the start of their recording; Download Profiles can wait for the final version or download the countdown version. See [[Download-Profiles#countdown-and-final-versions]].

## Recent metadata updates

Creators often change a title, description or thumbnail shortly after publishing, and some sites correct episode numbers.

VODLoft therefore looks each new episode and video up again at several gradually increasing intervals after it is published. Once the last one has passed, its information is considered final. Each **Site**, the website an item comes from such as YouTube, has its own setting under **Settings → Automation**:

- **System schedule**: the default for every Site, `1h,6h,24h,3d` unless you change it.
- **Own schedule**: YouTube starts with `30m,2h,6h,24h,3d,7d,14d`, because YouTube creators keep testing titles and thumbnails for up to two weeks, and The Daily Wire with `15m,30m,1h,3h,6h,24h,3d`.
- **Off**: the Site's new uploads are not looked up again.

With a YouTube API key, VODLoft refreshes up to 50 YouTube videos for a single unit of quota. A video YouTube no longer has is marked as removed.

What a refresh finds changed, such as a new title, description, thumbnail or chapters, also goes into the files you already downloaded: their tags, NFO, artwork and chapters, as their Local Media Profile keeps them. The files are not downloaded again, and they keep their names.

## Episodes their site no longer has

When a site takes an episode down, or has nothing usable for it, such as a deleted video or a stream that was cancelled, VODLoft treats it the same way on every site:

- **Without downloaded files**, the episode is removed from VODLoft.
- **With downloaded files**, it stays and gets a **Removed** tag. The Home page asks whether to keep its files, and they are kept until you answer. If the site lists the episode again, the tag goes away.

An episode that just went live gets a little longer. Right after a stream, a site may not show the recording for a while, so an episode that was live and is not published yet stays for **4 hours** before VODLoft removes it. If the recording shows up in that time, VODLoft downloads it as usual.

## Download queue

Download Profiles and manual actions add work to the central download queue. By default, VODLoft allows up to **5 downloads at once**.

If all download slots are busy, additional downloads remain queued. You can use **Prioritize** on a queued item to make it one of the next downloads selected when a slot opens. Download actions started manually are automatically prioritized.

See [[Downloads-and-File-Integrity]].

## Retries and stalled work

Background work can fail temporarily because of network problems, upstream errors, storage issues, or other transient conditions. VODLoft automatically retries eligible tasks according to the configured retry settings.

The default background-task retry count is **3**, with increasing pauses between attempts.

VODLoft also watches work that is supposed to be making progress. If its progress does not change for **20 minutes** by default, the work is treated as stalled and canceled rather than being allowed to sit indefinitely.

## Download verification and file watching

Two background checks help keep the download list aligned with your actual files:

- **Download verification** runs every two hours by default.
- The **file watcher** checks tracked files every ten minutes by default.

These checks can detect missing files and, when enabled, obviously truncated files. VODLoft can also recover some same-folder renames.

See [[Downloads-and-File-Integrity]] for more details.

## Scheduler settings

Automatic background scheduling is enabled by default. Disabling it stops normal automatic indexing, monitoring, verification, and scheduled download behavior after restart. It does not disable VODLoft's task execution system: manual operations, restart recovery, and required maintenance such as background migrations can still run.

VODLoft temporarily pauses normal scheduled work while startup filesystem recovery or a required background migration is active.

The default **Maximum workers** value is **15**. This controls how much general background work can run in parallel; download concurrency is controlled separately by **Concurrent downloads**.

Unless you are diagnosing a specific performance problem, leave the scheduler settings at their defaults.

## Cron schedules

Settings that use cron follow the UNIX five-field format:

```text
minute hour day-of-month month day-of-week
```

Examples:

```text
*/15 * * * *    # every 15 minutes
0 */6 * * *     # every 6 hours
0 3 * * *       # every day at 03:00
0 8 * * 1,3     # Monday and Wednesday at 08:00
```

Schedules use VODLoft's configured timezone (`TZ`). Each cron editor has a compact **Enabled** switch; the enable flag and cron expression are stored as separate settings.

A scheduled task can run at most every 2 minutes, so a schedule that is more frequent is refused.

## Tuning advice

More frequent checks are rarely necessary. If you occasionally need a collection updated immediately, use **Sync now** instead of making every collection refresh much more often.

If you do tune automation:

- keep general episode discovery moderate;
- leave frequent monitoring to episodes that are actually still publishing;
- keep the gradual metadata-refresh sequence for recently published episodes;
- avoid increasing both scheduler concurrency and download concurrency without considering CPU, storage, and network capacity.

See [[Settings#automation]] for the exact configurable values.