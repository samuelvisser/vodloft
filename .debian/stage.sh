#!/usr/bin/env bash
# Runs inside the Debian 12 build container of build-deb.sh: installs VODLoft into /opt/vodloft the way the
# Docker image installs it into /app, and packs it with the files in .debian/files into a .deb.
set -euo pipefail

UV_VERSION="${UV_VERSION:-0.13.13}"
SRC=/src
# The same Python the Docker image and development use. uv only knows the Python releases that were out when
# it was released, so a newer Python here also needs a newer UV_VERSION above.
PYTHON_VERSION="${PYTHON_VERSION:-$(tr -d '[:space:]' < "$SRC/.python-version")}"
PKG=/build/pkg
PREFIX=/opt/vodloft

apt-get update -qq
apt-get install -y -qq --no-install-recommends ca-certificates curl binutils >/dev/null
curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" | env UV_UNMANAGED_INSTALL=/usr/local/bin sh >/dev/null

VERSION="$(sed -n -E 's/^version = "([^"]+)"/\1/p' "$SRC/pyproject.toml" | head -n1)"
# A release candidate such as 1.0.0rc1 is 1.0.0~rc1 to apt, which sorts it before 1.0.0 itself.
DEB_VERSION="$(printf '%s' "$VERSION" | sed -E 's/^([0-9]+\.[0-9]+\.[0-9]+)rc([0-9]+)$/\1~rc\2/')"
echo "Building VODLoft $VERSION ($DEB_VERSION) for $DEB_ARCH"

# The virtual environment names its interpreter by absolute path, so VODLoft is installed at the path it
# will have on the user's computer, and copied into the package from there.
export UV_PYTHON_INSTALL_DIR="$PREFIX/python" \
    UV_PYTHON_PREFERENCE=only-managed \
    UV_PROJECT_ENVIRONMENT="$PREFIX/app/.venv" \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1
uv python install "$PYTHON_VERSION" >/dev/null
installed_python="$(uv python find "$PYTHON_VERSION")"
if [ "$("$installed_python" -c 'import platform; print(platform.python_version())')" != "$PYTHON_VERSION" ]; then
    echo "uv $UV_VERSION installed Python $("$installed_python" -V) instead of $PYTHON_VERSION; raise UV_VERSION." >&2
    exit 1
fi
mkdir -p "$PREFIX/app/config" "$PREFIX/bin" "$PREFIX/lib"
cp "$SRC/pyproject.toml" "$SRC/uv.lock" "$PREFIX/app/"
cp -r "$SRC/server" "$PREFIX/app/server"
find "$PREFIX/app/server" -name __pycache__ -prune -exec rm -rf {} +
(cd "$PREFIX/app" && uv sync --frozen --no-dev --python "$PYTHON_VERSION" >/dev/null)
# Parts of Python that VODLoft never runs: its test suite, IDLE, Tk, pip and the files for building extensions.
rm -rf "$PREFIX"/python/*/lib/python3.*/{test,idlelib,tkinter,turtledemo,turtle.py,ensurepip,site-packages/pip*} \
    "$PREFIX"/python/*/lib/python3.*/lib-dynload/_tkinter* \
    "$PREFIX"/python/*/lib/python3.*/config-* "$PREFIX"/python/*/include "$PREFIX"/python/*/lib/pkgconfig \
    "$PREFIX"/python/*/lib/{tcl,tk,itcl,thread}* "$PREFIX"/python/*/lib/libtcl* "$PREFIX"/python/*/lib/libtk* \
    "$PREFIX"/python/*/bin/{idle,pip,pydoc,python3*-config}* \
    "$PREFIX"/python/.lock "$PREFIX"/python/.temp "$PREFIX"/python/.gitignore \
    "$PREFIX"/app/.venv/.lock "$PREFIX"/app/.venv/.gitignore

# The default settings, with the package's paths in place of the Docker volumes.
{
    printf '%s\n' \
        "# Default VODLoft configuration, copied to /var/lib/vodloft/config.yml when VODLoft starts and" \
        "# finds none. Safe to edit in-place afterwards: it is only ever copied once."
    # The first four lines say where the Docker image copies the file; the lines above replace them.
    sed '1,4d' "$SRC/config/config.yml.default"
} | sed -e 's#/config/#/var/lib/vodloft/#g' \
      -e 's#downloadRoot: /downloads#downloadRoot: /var/lib/vodloft/downloads#' \
      -e 's#^  \# on the /downloads volume: anything outside a mounted volume is lost when#  \# on a disk with room for your media. The vodloft user must be able to write#' \
      -e 's#^  \# the container is recreated\.#  \# in it.#' \
      -e 's#^  \# neither secretKey nor secretKeyFile is set\. Keep this on a persistent#  \# neither secretKey nor secretKeyFile is set. Keep it with the rest of#' \
      -e 's#^  \# volume so logins survive container restarts\.#  \# /var/lib/vodloft so logins survive a restart.#' \
    > "$PREFIX/app/config/config.yml.default"

cp /work/build-id "$PREFIX/app/build-id"
cp -r /work/ui "$PREFIX/ui"
install -m 0755 "$SRC/.debian/files/vodloft-service" "$PREFIX/bin/vodloft-service"
install -m 0644 "$SRC/.debian/files/environment.sh" "$PREFIX/lib/environment.sh"

rm -rf "$PKG"
mkdir -p "$PKG/DEBIAN" "$PKG/opt" "$PKG/usr/bin" "$PKG/usr/lib/systemd/system" "$PKG/etc/vodloft" \
    "$PKG/usr/share/doc/vodloft" "$PKG/usr/share/lintian/overrides"
cp -a "$PREFIX" "$PKG/opt/"
install -m 0755 "$SRC/.debian/files/vodloft" "$PKG/usr/bin/vodloft"
install -m 0644 "$SRC/.debian/files/vodloft.service" "$PKG/usr/lib/systemd/system/vodloft.service"
install -m 0640 "$SRC/.debian/files/vodloft.env" "$PKG/etc/vodloft/vodloft.env"
install -m 0644 "$SRC/.debian/copyright" "$PKG/usr/share/doc/vodloft/copyright"
install -m 0644 "$SRC/LICENSE" "$PKG/usr/share/doc/vodloft/LICENSE"
install -m 0644 "$SRC/.debian/lintian-overrides" "$PKG/usr/share/lintian/overrides/vodloft"
# The key of VODLoft's apt repository, which postinst adds. A conffile, so it stays when VODLoft is removed but
# not purged, and apt can still read the repository to install it again.
if [ -f /work/vodloft-archive-keyring.gpg ]; then
    install -D -m 0644 /work/vodloft-archive-keyring.gpg "$PKG/etc/apt/keyrings/vodloft-archive-keyring.gpg"
fi
# A native package's changelog: what changed is in each release's notes on GitHub.
{
    printf 'vodloft (%s) stable; urgency=medium\n\n' "$DEB_VERSION"
    printf '  * VODLoft %s. What changed is in its release notes:\n    https://github.com/samuelvisser/vodloft/releases/tag/v%s\n\n' \
        "$VERSION" "$VERSION"
    printf ' -- %s  %s\n' "$(sed -n 's/^Maintainer: //p' "$SRC/.debian/control")" \
        "$(date -u -R -d "@$(stat -c %Y "$SRC/pyproject.toml")")"
} | gzip -9n > "$PKG/usr/share/doc/vodloft/changelog.gz"
# The apt repository postinst adds: the latest release's, or for a release candidate the beta channel, which
# then brings the next candidates and the release itself.
case "$VERSION" in
    *rc*) apt_repository="https://github.com/samuelvisser/vodloft/releases/download/beta/" ;;
    *) apt_repository="https://github.com/samuelvisser/vodloft/releases/latest/download/" ;;
esac
for script in postinst prerm postrm; do
    install -m 0755 "$SRC/.debian/files/$script" "$PKG/DEBIAN/$script"
done
sed -i "s|@APT_REPOSITORY@|$apt_repository|" "$PKG/DEBIAN/postinst"
(cd "$PKG" && find etc -type f -printf '/%p\n' | LC_ALL=C sort) > "$PKG/DEBIAN/conffiles"
(cd "$PKG" && find . \( -path ./DEBIAN -o -path ./etc \) -prune -o -type f -printf '%P\0' | LC_ALL=C sort -z | xargs -0 md5sum) \
    > "$PKG/DEBIAN/md5sums"

# The oldest glibc the bundled Python, Deno and compiled modules work with, which decides the oldest
# Debian and Ubuntu the package installs on.
# objdump also fails on the scripts among the executables, which have no glibc to name.
glibc="$({ find "$PKG/opt" -type f \( -name '*.so*' -o -perm -u+x \) -exec objdump -T {} + 2>/dev/null || true; } \
    | grep -o 'GLIBC_[0-9.]*' | sed 's/GLIBC_//' | sort -Vu | tail -n1)"
installed_size="$(du -sk --exclude=DEBIAN "$PKG" | cut -f1)"
sed -e "s/@VERSION@/$DEB_VERSION/" -e "s/@ARCH@/$DEB_ARCH/" -e "s/@INSTALLED_SIZE@/$installed_size/" \
    -e "s/@GLIBC@/$glibc/" "$SRC/.debian/control" > "$PKG/DEBIAN/control"

# The file keeps VODLoft's own version: GitHub renames release files with a ~ in their name.
deb="/out/vodloft_${VERSION}_${DEB_ARCH}.deb"
dpkg-deb --root-owner-group -Zxz --build "$PKG" "$deb" >/dev/null
chown "$HOST_UID:$HOST_GID" "$deb"
echo "Built $(basename "$deb") ($(du -h "$deb" | cut -f1))"
