# The Daily Wire

VODLoft has its own built-in support for The Daily Wire, separate from yt-dlp: it talks to The Daily Wire directly. You can sign in with your account, download the members-only episodes your membership covers, follow live episodes, add movies with their extras, browse the catalogue, and make podcast feeds that stream episodes without downloading them.

The Daily Wire's shows are added as collections, and its movies, with their extras such as trailers and featurettes, as movies. Most of it works without an account; you only need to sign in for what your membership includes. Everything on this page shows in VODLoft only while The Daily Wire is one of your sites (see [[Sites#your-sites]]).

## Signing in

Under **Settings → Sites → Authentication**, open The Daily Wire's row and choose **Sign in to The Daily Wire**. VODLoft shows a code: choose **Open the page** and enter the code on The Daily Wire's activation page, the way you would sign in a TV app. Your Daily Wire password is never entered into VODLoft. Once signed in, the row shows your account and its membership level, and **Refresh status** shows what VODLoft knows now. The Daily Wire takes no cookies file.

The sign-in is kept in VODLoft's config folder (`/config` in Docker), so it survives updates and a new container.

VODLoft does not get past The Daily Wire's membership levels:

- Public content can be added and downloaded without signing in.
- Members-only episodes and movies need an account whose membership includes them. VODLoft shows a lock badge with the level needed, such as **All Access**, on what your account can't reach.
- Feeds that stream from The Daily Wire need the same access for the members-only episodes they serve.
- With [[User-Accounts]], the **Members-only media** switch decides who else may use your membership.

## Browse

**Browse The Daily Wire** under **Or browse** on the Add media page shows its catalogue, with shows and movies apart. Adding a show starts the Add Collection wizard; adding a movie puts it in your Library without downloading it. Upcoming movies can be added before they are out.

## New episodes and changing information

VODLoft checks The Daily Wire's shows in your Library for new episodes every 30 minutes by default, and **Sync now** on a collection checks it straight away.

A Daily Wire episode can appear before it is ready: scheduled, live, still processing, or with a countdown at the start of its recording. VODLoft follows such an episode until its final version is out. A Download Profile waits for the final version, unless you turn on **Download with countdown**, and **Download again as the final version** replaces the countdown version once the final one is out. See [[Download-Profiles#countdown-and-final-versions]].

The Daily Wire sometimes changes titles, thumbnails or episode numbers after an episode is out, so VODLoft looks new episodes up again after 15 minutes, 30 minutes, 1 hour, 3 hours, 6 hours, a day and 3 days. You can change that under **Settings → Automation → Per-Site scheduling**.

**Refresh info from The Daily Wire** in a collection's **Actions** menu looks up every episode again. With **Write new metadata into files** on, it also brings the downloaded files up to date afterwards. It sends many requests, so VODLoft paces them to stay within The Daily Wire's limits.

## Downloads and feeds

The Daily Wire has fixed versions of each episode: 480p, 720p and 1080p video, an HLS bundle of all three, and audio. It has subtitles of its own, but no auto-generated ones. The upgrade check looks for a different length after 3 days, because The Daily Wire sometimes cuts a long live episode down afterwards.

Feeds can stream episodes from The Daily Wire without downloading them, including live episodes. A common setup keeps recent episodes downloaded and lets older ones stream. See [[Podcast-RSS-Feeds]].

Its episode types are **Episode**, **Ep. Extra** (extra content for one episode), **Trailer** and **Auxiliary** (extra content for the show). Profiles choose which ones they take.

## Hosts

VODLoft calls The Daily Wire's creators hosts. A host's page in your Library shows their shows and movies, and a folded line lists what else they have on The Daily Wire. A link to a host's page is not a collection: paste the link to one of their shows instead. See [[Collections-and-Library#creators]].

## Moving over from WireLoft

VODLoft can import a WireLoft library. See [[Existing-Files-and-Imports#importing-from-wireloft]].

## Advanced settings

The Daily Wire card under **Settings → Sites** has advanced settings: The Daily Wire's API addresses, its sign-in settings, and how fast VODLoft may send requests. Ordinary installations should leave them at their defaults. If you changed them while troubleshooting, put the defaults back before assuming the account itself is broken. The request pacing only paces requests to The Daily Wire. See [[Settings#the-daily-wire]].

## TMDB is separate

VODLoft can optionally use TMDB for movie metadata such as release dates, used for matching and file naming. TMDB has its own optional token under **Settings → Advanced**.

TMDB support was added when The Daily Wire did not provide reliable movie release dates. It does now, which makes TMDB almost certainly unnecessary. VODLoft still falls back to it if The Daily Wire ever stops publishing release dates, but TMDB support will likely be removed in a later version unless a good new use for it comes up.

## When members-only content stops working

1. Open **Settings → Sites → Authentication** and check whether The Daily Wire's row still says **Signed in**. **Refresh status** checks again.
2. Confirm your membership can watch the same content on The Daily Wire itself.
3. Sign in again if needed.
4. If you changed the advanced settings, put their defaults back.
5. Check the log, or the affected download's log, for the exact error.

VODLoft should deal with sign-in errors by itself. If you run into one, please report it.

For problems with a feed only, also check its Stream Profile and feed URL: signing in to The Daily Wire and access to a VODLoft feed are separate.
