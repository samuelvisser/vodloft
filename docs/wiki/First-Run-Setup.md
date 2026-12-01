# First-Run Setup

On first launch, VODLoft asks which sites you use, helps you review security, and either imports your library from Pinchflat or ytdl-sub or adds your first media. You can skip optional steps and finish them later from the normal interface.

## 1. Sites

VODLoft downloads from YouTube and over a thousand other sites. The first-run setup shows the popular ones, such as YouTube, Twitch, The Daily Wire and SoundCloud: pick the ones you use. YouTube starts picked. For any other site, type its address, such as `nebula.tv`, or paste a link to a page on it. You need at least one site to continue. If you only use YouTube, pick only YouTube: VODLoft then leaves out everything that is only about other sites. You can add more sites at any time under **Settings → Sites**, and a site is also added when you add something from it.

Next, **Set up your sites** offers signing in per site, as an optional step: The Daily Wire, Twitch and some other sites let you sign in with your account, and every site that takes one, such as YouTube or NPO Start, can sign in with a cookies file. See [[Sources]] and [[Settings#authentication]].

YouTube's row also takes an optional, free YouTube Data API key. yt-dlp downloads every video with or without one, but with a key the daily re-scan notices removed and private videos and keeps descriptions and thumbnails current, and adding channels, checking for new videos and searching YouTube get much quicker. See [[Settings#youtube-data-api-key]].

For The Daily Wire, VODLoft uses The Daily Wire's device authorization flow. Follow the instructions shown by VODLoft and authorize the connection on The Daily Wire's own site.

VODLoft does **not** ask for your The Daily Wire password.

Signing in is only needed for member-exclusive content. You can continue without signing in and use what The Daily Wire makes publicly available.

You can sign in, reconnect or change the session later from **Settings → Sites → Authentication**.

## 2. Decide how VODLoft should be protected

VODLoft's administrator login is separate from your The Daily Wire account.

If your installation is only reachable on a trusted private network, the administrator login is optional. If VODLoft is reachable through a reverse proxy or from an untrusted network, configure a long unique password with:

```yaml
environment:
  - VL_ADMIN_AUTH__PASSWORD=choose-a-long-unique-password
```

Restart the container after changing it.

To share VODLoft with other people, each with their own username and password and only the parts they need, turn on user accounts later in **Settings › Users**. See [[User-Accounts]].

Private RSS feeds do not use this administrator login. Each feed has its own secret URL. See [[Security-and-Remote-Access]].

## 3. Your media: start fresh or bring your library

Choose **Start fresh** to build a new library, or **Move over from Pinchflat** or **Move over from ytdl-sub** to bring an existing one. **Move over from WireLoft** only shows when you picked The Daily Wire as a site. Moving over opens the same screens as **Settings › Import**: upload the other program's config folder, check the preview, and start the import. When the import finishes, setup finishes too. **Skip and start fresh** goes back to a new library. See [[Existing-Files-and-Imports]].

Starting fresh adds two Local Media Profiles for collections, **VODLoft Collections (Video)** and **VODLoft Collections (Audio)**. An import during setup doesn't add them, so your profiles are the imported ones, plus **VODLoft Movies** and **VODLoft Videos**, which every installation has.

## 4. Add your first collection, movie or video

Paste a link to a collection, an episode, a movie or a video, such as a Daily Wire show, a YouTube channel or playlist, or an NPO Start series. VODLoft finds the Source that recognises the link, shows a preview, and continues to the normal Add Collection wizard or movie page. A link to an episode opens its collection, and a single video is added under **Videos**. You can also search YouTube, SoundCloud or NPO Start, or browse The Daily Wire's catalogue, instead.

### Collections

When you add a collection, the wizard can set up any combination of:

- the collection itself, with no automatic downloads;
- a **Local Media Profile** describing the file format, download behavior, and output path;
- a **Download Profile** for automatic downloads;
- an **RSS Stream Profile** for a private podcast/video feed.

You do not have to configure everything at once. A good first step is to add the collection, confirm its seasons and episodes look correct, and then add the download/RSS behavior you want.

### Movies

Movies use Video Local Media Profiles and are downloaded manually from their movie page. When The Daily Wire provides extras such as trailers or featurettes, those can be downloaded from the same page using the same profile.

Upcoming movies can remain in your Library before the actual media is available.

## A simple first configuration

For most installations:

1. Make sure `/config` and `/downloads` are persistent.
2. Set `TZ` to your local timezone.
3. Sign in to The Daily Wire under Settings → Sites → Authentication if you use member content.
4. Protect the VODLoft UI if it is not confined to a trusted network.
5. Add one collection with **Add media** in the Library.
6. Create a Local Media Profile with the format and folder structure you want.
7. Add a Download Profile if you want automatic downloads.
8. Add an RSS Stream Profile only if you want to use VODLoft as a private podcast/video feed.

From there, **Home** shows the current health of the instance, **Library** contains your managed media, and **Downloads** shows actual file activity.

For the profile concepts in more detail, see [[Local-Media-Profiles]], [[Download-Profiles]], and [[Podcast-RSS-Feeds]].