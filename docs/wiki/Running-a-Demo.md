# Running a Demo

VODLoft can run as a public demo, such as the one at demo.vodloft.com: a VODLoft anyone may try without signing in,
that downloads nothing and starts over every hour.

## What a demo does differently

- **Nothing is downloaded.** Every download, quick download included, runs like a real one, with its progress, but
  ends with a 30-second test video (or test sound, for audio) in the format that was asked for. Artwork, metadata and
  file names are real, so the library looks the way it would. yt-dlp still checks each download with its own
  simulate mode, which downloads nothing: a video that can't be downloaded, such as a private one, fails as it
  would for real, and the test video has the picture size of the version that would have been downloaded (up to
  1080p). yt-dlp never downloads anything in a demo, whatever it is asked to do.
- **Nothing is streamed from a site.** Podcast feeds, IPTV channels and WebDAV shares play the downloaded test videos,
  and a test video in place of anything that would come from the site.
- **Looking things up still works.** Adding a channel, a playlist or a video looks it up at the site, so visitors see
  their own choices. Only sites yt-dlp knows work: the demo does not read pages of other websites.
- **Some things can't be changed.** Settings (task schedules and the log level included), user accounts and
  passwords, site sign-ins, cookies and API keys, your own yt-dlp options, notification destinations, imports from
  other programs (they need an upload), updating yt-dlp, when each collection is checked, and where files end up:
  Local Media Profiles keep their output paths, and no new ones can be added. These show as locked, and tapping one
  says why. VODLoft itself refuses them too, so they can't be changed past the page either. The log can't be read.
  Everything else, from adding collections to changing the rest of a profile, works as usual. Anything new in a
  later VODLoft stays shut in a demo until it is made to work there.
- **It fetches at most 50 GB an hour.** Pictures, artwork and the test videos count, so nobody can fill the disk on
  purpose. Once it is reached, downloads fail with a message saying so until the demo starts over.
- **It starts over every hour**, on the hour. A banner on every page says when. The page opens again by itself once
  the demo is back, which takes about half a minute.

## Turning it on

Only the environment turns a demo on, never a setting, so nobody can turn it off from the demo's own pages. Set
`VL_DEMO_MODE=true`, and leave `VL_ADMIN_AUTH__PASSWORD` unset so visitors don't need to sign in:

```yaml
services:
  vodloft-demo:
    image: ghcr.io/samuelvisser/vodloft:latest
    restart: unless-stopped
    ports:
      - "8080:80"
    volumes:
      - ./config:/config
      - ./downloads:/downloads
    environment:
      - VL_DEMO_MODE=true
```

A demo uses SQLite: it starts over from a copy of its database file. It never runs as root: leave `PUID` and `PGID`
unset, or set them to a user other than 0.

## Choosing what visitors start with

The first time the demo starts, what it holds then becomes its starting state. On a new VODLoft that is the first-run
setup, which the first visitor would go through for everyone. To give visitors a library to look at instead:

1. Start the demo, go through the setup and add the collections, profiles and downloads visitors should find.
2. Save that as the starting state, as the user VODLoft runs as (`PUID`, 1000 unless you changed it):

   ```bash
   docker compose exec --user 1000 vodloft-demo backend-api demo save
   ```

A site that only answers the demo's server after signing in, as YouTube sometimes asks of servers in a data centre,
needs its cookies or account added while `VL_DEMO_MODE` is off, before you save: the demo itself refuses sign-ins.

From the next hour on, the demo starts over from there. Run the command again whenever you change what visitors start
with. The starting state is kept in `/config/demo-start`.

## Updating the demo

Update the demo like any other VODLoft. When the new version brings changes to the database, the demo makes them
once to its starting state before it opens: it runs the update's migrations, including the background ones, while no
visitor can reach it, and then saves the result as the new starting state. A larger update can keep the demo closed
for a few minutes this way, but nothing a visitor does ends up in what the next visitors start with.

## Keeping the demo apart

A demo is open to anyone, and someone will try to break it. VODLoft keeps a visitor inside the demo, but run it so
that even a mistake in VODLoft can't reach anything else:

- **Give it a machine of its own**, such as a virtual machine that runs nothing else, not the server that holds your
  own VODLoft or other services. Give it its own folders too.
- **Let it reach only the internet.** Looking things up at a site lets a visitor choose which address the demo asks.
  Block what the demo's machine sends to your own network and to the private address ranges (`10.0.0.0/8`,
  `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `100.64.0.0/10`, `fc00::/7`, `fe80::/10`), in the firewall of
  the machine or of your network, and allow everything else.
- **Limit what the container may use**, so one visitor can't slow it down for everyone:

  ```yaml
  services:
    vodloft-demo:
      # ...as above, plus:
      mem_limit: 2g
      cpus: 2
      pids_limit: 512
      security_opt:
        - no-new-privileges:true
  ```

- **Limit how often one visitor may ask** at the reverse proxy in front of the demo, such as a few requests a second
  per address, and keep its logs: VODLoft's own log is not shown in the demo.
- **Keep it up to date.** The demo starts over every hour, but only an update fixes what a visitor found.
