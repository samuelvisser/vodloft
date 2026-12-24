#!/usr/bin/env bash
set -euo pipefail

CONFIG_FILE="${VL_CONFIG_FILE:-/config/config.yml}"
DATABASE_PATH="${VL_DATABASE_PATH:-/config/vodloft.db}"
# Matches downloadSettings.downloadRoot in config/config.yml.default; not an
# env var since download_root is set via that file (see its header comment).
DOWNLOAD_ROOT=/downloads
KEYRING_DATA_HOME="${XDG_DATA_HOME:-/config/keyring/data}"
KEYRING_CONFIG_HOME="${XDG_CONFIG_HOME:-/config/keyring/config}"

# Make sure every directory backed by a volume mount actually exists. The
# database file itself is created by Alembic when migrations run below.
mkdir -p \
    "$(dirname "$CONFIG_FILE")" \
    "$(dirname "$DATABASE_PATH")" \
    "$DOWNLOAD_ROOT" \
    "$KEYRING_DATA_HOME" \
    "$KEYRING_CONFIG_HOME"

# UMASK: the permissions VODLoft gives the files and folders it creates, such as 002 for files the
# group may change too. Unset keeps the image's default, 022.
if [ -n "${UMASK:-}" ]; then
    if [[ ! "$UMASK" =~ ^0?[0-7]{3}$ ]]; then
        echo "[entrypoint] UMASK must be three octal digits, such as 022 or 002, not '$UMASK'" >&2
        exit 1
    fi
    umask "$UMASK"
fi

# PUID and PGID: the user and group VODLoft runs as, so its files belong to the same user as the rest
# of your media. Unset runs it as the image's own user, vodloft (1000:1000), the way PostgreSQL's image
# runs as postgres; PUID=0 runs it as root. The entrypoint itself runs as root to set this up, and nginx
# keeps running as root to listen on :80.
PUID="${PUID:-${PGID:-1000}}"
PGID="${PGID:-$PUID}"
if [[ ! "$PUID" =~ ^[0-9]+$ ]] || [[ ! "$PGID" =~ ^[0-9]+$ ]]; then
    echo "[entrypoint] PUID and PGID must be numbers, such as 1000, not '$PUID' and '$PGID'" >&2
    exit 1
fi
# Programs VODLoft runs, such as yt-dlp, keep their caches in the home folder.
export HOME="$(dirname "$CONFIG_FILE")/home"
TEMPORARY_ROOT="${TMPDIR:-/tmp}/vodloft-downloads"
mkdir -p "$HOME" "$TEMPORARY_ROOT"

# Seed a default config.yml on first run (mirrors config/config.yml.default).
new_install=false
if [ ! -f "$CONFIG_FILE" ] && [ -f /app/config/config.yml.default ]; then
    new_install=true
    cp /app/config/config.yml.default "$CONFIG_FILE"
    echo "[entrypoint] Seeded default config at $CONFIG_FILE"
fi

# give_to_user FOLDER NEEDED [find options]: what in FOLDER belongs to someone else becomes VODLoft's user's, as
# PostgreSQL's image does with its data folder; only that is changed, so later starts are quick. A share, such as an
# NFS folder on a NAS, may not let root change owners. That is fine, and says nothing, while VODLoft's user can write
# everything it would have changed. Only what it then cannot write is named: in a folder VODLoft NEEDS that stops the
# start, elsewhere it warns.
give_to_user() {
    local folder="$1" needed="$2"
    shift 2
    if find "$folder" "$@" \( \! -uid "$PUID" -o \! -gid "$PGID" \) -exec chown "$PUID:$PGID" {} + 2>/dev/null; then
        return
    fi
    local unwritable
    unwritable="$(setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- \
        find "$folder" "$@" \! -writable -print -quit 2>/dev/null || true)"
    if [ -z "$unwritable" ]; then
        return
    fi
    echo "[entrypoint] User $PUID cannot write $unwritable, and could not be given it, such as on a share that does" \
        "not allow it. Set PUID and PGID to the user and group that own it, or let that user write there." >&2
    if [ "$needed" = needed ]; then
        exit 1
    fi
}

# Everything in /config and the temporary downloads; of /downloads only the folder itself, so your media keeps its
# owners. Without /downloads VODLoft still starts, but downloads fail until its user may write there.
for folder in "$(dirname "$CONFIG_FILE")" "$(dirname "$DATABASE_PATH")" "$KEYRING_DATA_HOME" "$KEYRING_CONFIG_HOME" \
        "$HOME" "$TEMPORARY_ROOT"; do
    give_to_user "$folder" needed
done
give_to_user "$DOWNLOAD_ROOT" optional -maxdepth 0

# .downloads-owner in /config holds the user VODLoft wrote its downloads as. When that is not who it runs
# as now, because it ran as root before it had a user of its own or PUID changed, the files VODLoft wrote
# become the new user's once, after the database is upgraded (give_downloads_to below). Only those: the
# rest of /downloads keeps its owner. A new install wrote nothing yet.
OWNER_FILE="$(dirname "$CONFIG_FILE")/.downloads-owner"
previous_owner="$(cat "$OWNER_FILE" 2>/dev/null || echo 0:0)"
if [ "$new_install" = true ] || [ "$previous_owner" = "$PUID:$PGID" ]; then
    echo "$PUID:$PGID" > "$OWNER_FILE"
fi
chown "$PUID:$PGID" "$OWNER_FILE" 2>/dev/null || true

# While this file is there, the downloads still have to be checked: VODLoft's user could not change all of them yet.
UNCHECKED_FILE="$(dirname "$CONFIG_FILE")/.downloads-unchecked"

give_downloads_to() {
    if [ "$(cat "$OWNER_FILE" 2>/dev/null)" != "$PUID:$PGID" ]; then
        touch "$UNCHECKED_FILE"
        previous_uid="${previous_owner%%:*}"
        echo "[entrypoint] Giving the files VODLoft wrote as user $previous_uid to user $PUID and group $PGID"
        # As root: only root may change who owns a file.
        backend-api downloads give-to --user "$PUID" --group "$PGID" --from-user "$previous_uid" ||
            echo "[entrypoint] Could not give the files VODLoft wrote to user $PUID; it tries again on its next start" >&2
        # Reading the database as root may have made SQLite's -wal and -shm files root's.
        give_to_user "$(dirname "$DATABASE_PATH")" needed
        give_to_user "$(dirname "$CONFIG_FILE")" needed
    fi
    if [ ! -e "$UNCHECKED_FILE" ]; then
        return
    fi
    # As VODLoft's user: a share may have kept its owners, and only that user finds out what it lets them do.
    if "${as_user[@]}" backend-api downloads check; then
        echo "$PUID:$PGID" > "$OWNER_FILE"
        chown "$PUID:$PGID" "$OWNER_FILE" 2>/dev/null || true
        rm -f "$UNCHECKED_FILE"
    else
        echo "[entrypoint] User $PUID cannot change every file VODLoft downloaded. VODLoft's Home page says so, and" \
            "it checks again on its next start." >&2
    fi
}

as_user=()
if [ "$PUID" != 0 ] || [ "$PGID" != 0 ]; then
    as_user=(setpriv --reuid="$PUID" --regid="$PGID" --clear-groups --)
fi
echo "[entrypoint] Running VODLoft as user $PUID and group $PGID"

# The UI is served from the API's own address, so no other page may call the API with
# the user's sign-in, unless VL_CORS_ORIGINS names it.
export VL_CORS_ORIGINS="${VL_CORS_ORIGINS-}"

# The UI fetches /config.json at startup for the API base URL. Regenerate it
# on every boot so it always matches how this container is being served,
# while still allowing an override via API_URL.
cat > /usr/share/nginx/html/config.json <<EOF
{"API_URL": "${API_URL:-/api}"}
EOF

# VL_DEMO_MODE makes this VODLoft the public demo: it downloads nothing, and starts over from its saved starting
# state on every whole hour, which `backend-api demo serve` takes care of, upgrading the database each time.
case "${VL_DEMO_MODE:-}" in
    1|[Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|[Oo][Nn]) demo=true ;;
    *) demo=false ;;
esac
# The public demo is open to anyone, so VODLoft never runs as root there.
if [ "$demo" = true ] && { [ "$PUID" = 0 ] || [ "$PGID" = 0 ]; }; then
    echo "[entrypoint] The VODLoft demo does not run as root: leave PUID and PGID unset, or set a user other than 0" >&2
    exit 1
fi

run_supervised() {
    echo "[entrypoint] Starting VODLoft backend on 127.0.0.1:5001"
    if [ "$demo" = true ]; then
        "${as_user[@]}" backend-api demo serve --host 127.0.0.1 --port 5001 &
    else
        "${as_user[@]}" backend-api run --host 127.0.0.1 --port 5001 &
    fi
    backend_pid=$!

    echo "[entrypoint] Starting nginx on :80 (UI + /api proxy)"
    nginx -g 'daemon off;' &
    nginx_pid=$!

    shutdown() {
        trap - TERM INT
        kill -TERM "$backend_pid" "$nginx_pid" 2>/dev/null || true
        wait "$backend_pid" "$nginx_pid" 2>/dev/null || true
    }
    trap shutdown TERM INT

    # If either process exits, tear the other down and stop the container so
    # Docker's restart policy can bring it back up cleanly.
    wait -n
    exit_code=$?
    shutdown
    exit "$exit_code"
}

if [ "$#" -eq 0 ]; then
    if [ "$demo" = false ]; then
        echo "[entrypoint] Applying database migrations"
        "${as_user[@]}" backend-api db upgrade
    fi
    give_downloads_to
    run_supervised
else
    # Escape hatch for one-off maintenance, e.g.:
    #   docker compose run --rm vodloft backend-api db current
    exec "${as_user[@]}" "$@"
fi
