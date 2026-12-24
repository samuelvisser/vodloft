# Installation

Docker is the recommended way to run VODLoft. On Debian and Ubuntu you can also [install it with apt](#install-on-debian-or-ubuntu). The published container includes the backend, web interface, FFmpeg, and the web server used to expose them through one HTTP port.

## Quick start

```bash
mkdir vodloft && cd vodloft
curl -O https://raw.githubusercontent.com/samuelvisser/vodloft/main/.docker/docker-compose.yml
echo "PUID=$(id -u)" > .env && echo "PGID=$(id -g)" >> .env
docker compose up -d
```

The third line makes VODLoft run as you, so the files it downloads are yours. See [[Installation#run-as-your-own-user]].

Open:

```text
http://localhost:5274
```

The supplied Compose file is equivalent to:

```yaml
services:
  vodloft:
    image: ghcr.io/samuelvisser/vodloft:latest
    container_name: vodloft
    restart: unless-stopped
    ports:
      - "5274:80"
    volumes:
      - ./config:/config
      - ./downloads:/downloads
    environment:
      - TZ=UTC
      - PUID=${PUID:-1000}
      - PGID=${PGID:-1000}
      # - VL_ADMIN_AUTH__PASSWORD=change-me
```

After VODLoft opens, continue with [[First-Run-Setup]]. 

## Install on Debian or Ubuntu

VODLoft is also a normal Debian package for Debian 12 or newer and Ubuntu 22.04 or newer, on 64-bit PCs (amd64) and 64-bit ARM, such as a Raspberry Pi 4 or 5 (arm64). It installs everything it needs, including its own Python, and runs as a service that starts with the computer. `apt upgrade` keeps it up to date along with the rest of your system.

Run these commands in a terminal. The first one makes apt trust VODLoft's packages, the second tells apt where they are, and the last one installs VODLoft:

```bash
curl -fsSL https://github.com/samuelvisser/vodloft/releases/latest/download/vodloft-archive-keyring.gpg | sudo tee /usr/share/keyrings/vodloft-archive-keyring.gpg > /dev/null
echo "deb [signed-by=/usr/share/keyrings/vodloft-archive-keyring.gpg] https://github.com/samuelvisser/vodloft/releases/latest/download ./" | sudo tee /etc/apt/sources.list.d/vodloft.list
sudo apt update && sudo apt install vodloft
```

Then open `http://<your server>:5274` in your browser and continue with [[First-Run-Setup]].

To test release candidates before they reach everyone, use the **beta channel** instead: in the first two commands, replace `latest/download` with `download/beta`. The beta channel gets every release candidate and every release, so `apt upgrade` installs whichever is newest. To go back to releases only, change it back; apt keeps the version you have until the next release is newer.

Where things are:

- `/var/lib/vodloft` holds VODLoft's settings (`config.yml`), database, keys and yt-dlp's updates. This is the folder to back up, like `/config` in Docker.
- Downloads go to `/var/lib/vodloft/downloads` until you choose another **Download root** in Settings. VODLoft runs as the `vodloft` user, so that user must be able to write to the folder you choose, for example after `sudo chown vodloft:vodloft /srv/media`, or by adding `vodloft` to the group that owns it (`sudo usermod -aG media vodloft`).
- `/etc/vodloft/vodloft.env` holds the few settings of the service itself: the port, and a password to require a login (`VL_ADMIN_AUTH__PASSWORD`). After changing it, run `sudo systemctl restart vodloft`.

`sudo systemctl status vodloft` shows whether VODLoft runs, and `sudo journalctl -u vodloft` shows its log. VODLoft's own commands run with `sudo vodloft`, for example `sudo vodloft db current`.

## Persistent storage

VODLoft keeps the application itself inside the container and stores persistent data in mounted directories. Recreating or upgrading the container is therefore safe as long as these mounts are preserved.

### `/config` — required

Persist the entire `/config` directory. It contains VODLoft's database, configuration, secret-key material, yt-dlp's updates, and each site's sign-in, cookies file and API key.

If `/config` is lost, VODLoft should be treated as a new installation.

### `/downloads` — your media library

The supplied Compose file maps `./downloads` on the host to `/downloads` in the container. Set **Download root** to `/downloads` when using this layout.

Local Media Profiles use paths beginning with `/downloads/`. VODLoft resolves that virtual prefix from the configured Download root. See [[Local-Media-Profiles]] and [[Settings#downloads]].

You can point Plex, Jellyfin, Audiobookshelf, or another media application at the appropriate folders inside the host's download directory.

VODLoft uses temporary download mode by default. Its **Temporary download folder** defaults to container-local storage so remuxing and metadata processing stay off network media mounts. You can point it at another suitable local disk or mount if needed.

## Choose a database

VODLoft keeps its database in a single SQLite file in `/config` (`vodloft.db`). That needs no setup. VODLoft can also use a PostgreSQL server instead. PostgreSQL copes better when a lot happens at once, such as many downloads running together or bulk actions on thousands of downloads.

To run VODLoft with PostgreSQL, use the PostgreSQL Compose file. It starts a PostgreSQL container next to VODLoft:

```bash
mkdir vodloft && cd vodloft
curl -o docker-compose.yml https://raw.githubusercontent.com/samuelvisser/vodloft/main/.docker/docker-compose.postgresql.yml
echo "PUID=$(id -u)" > .env && echo "PGID=$(id -g)" >> .env
echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)" >> .env
docker compose up -d
```

The third line makes VODLoft run as you. The fourth makes a random database password and keeps it in `.env`, next to the Compose file. Docker Compose reads it from there, and refuses to start without it. The database lives in `./postgres`, next to `./config`. Back up `.env` together with them.

To use a PostgreSQL server you already run, set `VL_DATABASE_URL` (or `databaseUrl` in `config.yml`) to `postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE`. The database must exist and be empty; VODLoft creates its tables itself.

### Move an existing installation to PostgreSQL

1. Back up `./config` (see [[Backups-and-Upgrades]]).
2. Add the `postgres` service and the `VL_DATABASE_URL` line from the PostgreSQL Compose file to your own Compose file, and make the `.env` file with its password as above. Keep your `./config` mount as it is.
3. Run `docker compose up -d`.

On its first start with the empty PostgreSQL database, VODLoft copies everything from `/config/vodloft.db` into it. It then renames that file to `vodloft.db.copied-to-postgresql`, so it is never copied twice and you keep it as a backup. If the copy fails, nothing is changed, PostgreSQL stays empty and the container log says why.

To go back to SQLite, remove `VL_DATABASE_URL` and rename the file back to `vodloft.db`. Changes made while VODLoft ran on PostgreSQL are not in that file.

## Set your timezone

Change `TZ` to your local [IANA](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones#List)
timezone, for example:

```yaml
environment:
  - TZ=Europe/Amsterdam
```

The timezone affects scheduled jobs and how VODLoft displays and interprets time-based behavior.

## Run as your own user

VODLoft runs as the user and group that `PUID` and `PGID` name, so the files it downloads belong to them. Docker
Compose cannot look up who you are, so the installation steps write your numbers to `.env`, next to
`docker-compose.yml`, and the Compose files take them from there. Without them they use `1000`, the first user on most
Linux systems.

Run those steps as yourself, not as `root`. To use another user, such as the one that owns the rest of your media, put the
numbers `id <name>` shows in `.env`:

```
PUID=1000
PGID=1000
```

If your `docker-compose.yml` is from before 1.0, add these lines under `environment` first. `UMASK` is optional:

```yaml
environment:
  - PUID=${PUID:-1000}
  - PGID=${PGID:-1000}
  - UMASK=002
```

Then run `docker compose up -d` to use them.

Without `PUID` and `PGID`, VODLoft runs as its own user in the image, `vodloft`, which is also 1000. `PUID=0` runs it
as `root`.

On start, VODLoft gives that user everything in `/config`, and the `/downloads` folder itself. The rest of
`/downloads` keeps its owner, so make sure that user may write in the folders VODLoft saves to.

When you change `PUID`, or upgrade from a version that ran as `root`, VODLoft gives the files it wrote itself to the new
user, once: its downloads with their artwork, NFO and subtitle files, and the collection artwork it saved. Files an
import adopted keep their owner, and so does everything else. A folder only changes owner when everything in it is
VODLoft's; the container log names a folder that keeps its owner because it holds other files too.

### Downloads on a network share

A share from a NAS, over NFS or SMB, often decides itself who owns its files and does not let VODLoft change that.
That is fine: VODLoft only needs to be able to write there. It starts without a word as long as its user can write
in `/downloads`, and can rename and delete the files it downloaded before. Where it cannot, Home shows it under
**Needs attention**. Then set `PUID` and `PGID` to the user the share gives its files to, or let VODLoft's user write
on the share in the NAS's own settings.

`UMASK` sets the permissions of the files and folders VODLoft creates. `022` (the default) lets only the owner change
them; `002` lets the group change them too, which helps when other programs, such as a media server, share the
folder.

## Protect the web interface

On a trusted LAN you can run VODLoft without its own administrator password. If other people can reach the service, or if you expose it through a reverse proxy, configure one:

```yaml
environment:
  - VL_ADMIN_AUTH__PASSWORD=choose-a-long-unique-password
```

Restart the container after changing deployment environment variables:

```bash
docker compose up -d
```

This password protects the VODLoft web interface. Private RSS feeds use their own secret URLs instead. See [[Security-and-Remote-Access]].

## Configuration

For normal use, configure VODLoft from **Settings** in the web interface. Changes are saved to the persistent `config.yml` under `/config`.

Environment variables can override settings when you need deployment-level control. If a setting is controlled by an environment variable, the Settings page shows that override and explains the UI cannot overwrite it.

See [[Settings]] for the full reference.

## Reverse proxy and remote access

If VODLoft will be available outside your trusted local network:

- use HTTPS;
- enable the VODLoft administrator password;
- make sure the hostname stored in RSS Stream Profiles is reachable by your podcast clients;
- forward all of VODLoft, including `/feeds/`, `/iptv/` and `/webdav/`, which apps open without signing in (see
  [[Security-and-Remote-Access#https-reverse-proxy]]);
- keep RSS feed URLs private, because the token in the URL is the feed credential.

A VPN or private overlay network is also a good option when you do not want to expose VODLoft publicly. See [[Security-and-Remote-Access]].

## Updating VODLoft

To upgrade to the newest version:

```bash
docker compose pull
docker compose up -d
```

Each [VODLoft release](https://github.com/samuelvisser/vodloft/releases) also lists the commands to install exactly that version.

VODLoft applies database migrations when the container starts. Back up `/config` before important upgrades. See [[Backups-and-Upgrades]].