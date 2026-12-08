#!/usr/bin/env bash
# Install a VODLoft package on a clean Debian or Ubuntu and check that VODLoft starts and answers.
#
# Usage: .debian/smoke-test.sh <vodloft_*.deb> <image> [image ...]
#   for example: .debian/smoke-test.sh dist/vodloft_1.0.0_amd64.deb debian:12 ubuntu:22.04
#
# Containers have no systemd, so this starts VODLoft the way its service does, as the vodloft user.
set -euo pipefail

deb="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
shift

for image in "$@"; do
    echo "::group::Install on $image"
    # shellcheck disable=SC2016
    docker run --rm -v "$deb:/tmp/vodloft.deb:ro" "$image" bash -euo pipefail -c '
        export DEBIAN_FRONTEND=noninteractive
        apt-get update -qq
        apt-get install -y -qq curl /tmp/vodloft.deb >/dev/null
        su -s /bin/bash vodloft -c "/opt/vodloft/bin/vodloft-service > /tmp/vodloft.log 2>&1 &"
        for _ in $(seq 1 90); do
            curl -sf http://localhost:5274/api/health >/dev/null && break
            sleep 2
        done
        if ! curl -sf http://localhost:5274/api/health; then
            cat /tmp/vodloft.log
            exit 1
        fi
        echo
        curl -sf http://localhost:5274/ | grep -q "<html" || { echo "The UI does not answer" >&2; exit 1; }
        vodloft db current
        /opt/vodloft/app/.venv/bin/yt-dlp --version
        ffmpeg -hide_banner -version | head -n1
        if [ -f /etc/apt/keyrings/vodloft-archive-keyring.gpg ]; then
            grep -Eq "releases/(latest/download|download/v[0-9.]+rc[0-9]+)/" /etc/apt/sources.list.d/vodloft.sources
            echo "Added the apt repository"
        fi
        apt-get remove -y -qq vodloft >/dev/null
        if [ -f /etc/apt/sources.list.d/vodloft.sources ] && [ ! -f /etc/apt/keyrings/vodloft-archive-keyring.gpg ]; then
            echo "Removing VODLoft left its apt repository without its key" >&2
            exit 1
        fi
        apt-get purge -y -qq vodloft >/dev/null
        for leftover in /opt/vodloft /etc/vodloft /etc/apt/sources.list.d/vodloft.sources \
            /etc/apt/keyrings/vodloft-archive-keyring.gpg; do
            if [ -e "$leftover" ]; then
                echo "Purging left $leftover behind" >&2
                exit 1
            fi
        done
    '
    echo "::endgroup::"
    echo "VODLoft installs and runs on $image"
done
