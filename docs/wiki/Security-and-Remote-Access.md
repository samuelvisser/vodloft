# Security and Remote Access

VODLoft has two separate kinds of access control:

1. **Signing in** protects the VODLoft web interface and its protected API: with one administrator password, or with [[User Accounts|User-Accounts]] that give each person their own sign-in and only the parts they need.
2. **RSS feed tokens** protect private podcast/video feeds without requiring a podcast app to sign in to the web interface.

A password on the VODLoft UI does not replace the RSS token, and an RSS token does not let someone sign in to the VODLoft UI.

## Protect the web interface

For Docker, the simplest way to enable the administrator login is:

```yaml
environment:
  - VL_ADMIN_AUTH__PASSWORD=choose-a-long-unique-password
```

Restart/recreate the container after changing deployment environment variables.

If no administrator password is configured, anyone who can reach the VODLoft interface can control the application. That can include starting downloads, changing configuration, and using the accounts VODLoft is signed in with on your sites.

A password is therefore strongly recommended whenever VODLoft is reachable outside a fully trusted network.

To share VODLoft with other people, turn on [[User Accounts|User-Accounts]] under **Settings → Users** instead of handing out the administrator password. Each person then gets only what they need, such as just Quick download for a few sites.

### Session lifetime

A signed-in browser stays authenticated for 30 days by default. You can change **Session lifetime** under **Settings → General**.

## Protect your site sign-ins

The persistent `/config` data contains what VODLoft needs to stay signed in on your sites: each site's cookies file, the sign-ins of sites you signed in to with your account, and API keys such as a YouTube Data API key. A cookies file signs in as you, like a password. VODLoft never stores your password on sites that give it a lasting sign-in, such as The Daily Wire, Twitch and Nebula; for Dropout and Niconico it keeps your email address and password beside the cookies files, to sign in again by itself.

Treat `/config` as private data:

- do not publish or share it;
- include it in secure backups;
- protect the host filesystem it lives on;
- keep the application secret key with the rest of the configuration when restoring a backup.

Anyone with full control of your VODLoft instance may be able to use the media access of the accounts it is signed in with. With [[User-Accounts]], the **Members-only media** switch decides who else may use them.

## Links reach your home network

VODLoft opens the links people add from your server, through yt-dlp. A link to another computer on your home network,
such as a router's page, is opened from there too, and what it answers may show in the lookup. Give accounts you do not
fully trust only the sites they need, under **Sites … may use** in their account (see [[User-Accounts#sites]]): then
VODLoft refuses every other address, also one a short link or redirect leads to.

## RSS feed URLs are credentials

A VODLoft feed URL contains a secret token, for example:

```text
https://vodloft.example.com/feeds/rss/<secret-token>/<collection>.xml
```

The token allows podcast clients to use the feed without the VODLoft administrator login.

The addresses of IPTV playlists and TV guides (`/iptv/`) and of WebDAV shares (`/webdav/`) carry their Stream
Profile's token in the same way, and are credentials too.

Treat the complete URL like an API key:

- do not post it publicly;
- redact it from screenshots, logs, and support reports;
- do not commit it to a repository;
- avoid sharing it with people who should not have feed access;
- use HTTPS whenever it travels over an untrusted network.

This is especially important for feeds that stream members-only media through your VODLoft instance.

### If a feed URL leaks

Open its Stream Profile and click **Regenerate**. VODLoft creates a new token and rejects future requests using the old one.

Update your own podcast clients to the new URL afterwards.

Token rotation cannot delete media another client already downloaded.

## Remote-access options

You do not have to expose VODLoft directly to the public internet.

### LAN only

The simplest option. VODLoft and its feeds are available only on your home/local network.

### VPN or private overlay network

A good option when you want remote access without publishing VODLoft on the open internet. Your phone or laptop connects to the private network first and then uses VODLoft as if it were local.

### HTTPS reverse proxy

Useful when normal podcast applications must reach a feed from anywhere without a VPN.

When using Nginx, Caddy, Traefik, or another reverse proxy:

- use HTTPS;
- enable the VODLoft administrator password;
- forward all of VODLoft, including the paths that apps open with a secret token in their address instead of
  signing in: `/feeds/` (podcast feeds, their media, and the media of IPTV channels), `/iptv/` (IPTV playlists and
  TV guides) and `/webdav/` (WebDAV shares);
- pass the `Host` header and `X-Forwarded-Proto`, so the addresses VODLoft gives out, and its sign-in, use your
  public HTTPS address;
- allow long requests: a video streams for as long as it plays, and a WebDAV share also uses requests such as
  `PROPFIND` and `OPTIONS`;
- make sure the hostname stored in each Stream Profile is actually reachable by the podcast client.

Do not put an extra login, such as Authelia or Cloudflare Access, in front of `/feeds/`, `/iptv/` or `/webdav/`:
podcast apps, IPTV players and media players cannot pass it. The token in the address is their credential.

A minimal Caddy site, which passes those headers and streams by itself:

```caddy
vodloft.example.com {
    reverse_proxy localhost:5274
}
```

The same with Nginx:

```nginx
server {
    listen 443 ssl;
    server_name vodloft.example.com;
    # ssl_certificate and ssl_certificate_key as for your other sites

    client_max_body_size 0;

    location / {
        proxy_pass http://127.0.0.1:5274;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_buffering off;
        proxy_read_timeout 1h;
        proxy_send_timeout 1h;
    }
}
```

## Podcast apps that fetch through the cloud

Some podcast applications fetch RSS feeds from the provider's servers rather than directly from your phone.

In that case, a LAN-only or VPN-only hostname may not work even while your phone itself can reach VODLoft. Use a client that fetches directly or provide an appropriately protected reachable HTTPS address.

## Keep the application key persistent

The supplied Docker configuration stores the generated application key under `/config` (normally `/config/vodloft_secret.key`). Keep `/config` persistent and include it in backups.

Changing or losing this key can invalidate protected application/authentication data.

## Configuration secrets

Environment variables take priority over `config.yml`. Sensitive deployment values such as the administrator password and optional TMDB token are often best supplied through your Docker/deployment secret mechanism rather than committed to a configuration repository.

See [[Settings]] for the full configuration reference and [[Podcast-RSS-Feeds]] for feed-specific security.