# Releasing VODLoft

VODLoft has one application version and independent versions for each Python workspace package.

- Application releases use Git tags such as `v1.0.0`.
- Python packages use scoped tags such as `backend-v0.1.0` and `dailywire-api-v0.1.0`.
- The root `pyproject.toml` is the single source of truth for the VODLoft application version. The backend settings API reads that value at runtime, so the API and UI always report the same application version.
- Package versions live in each package's `server/*/pyproject.toml`. If a package also exposes `__version__`, the release tool keeps it in sync.
- Release containers carry OCI `version`, `revision`, and `source` metadata in addition to their GHCR tags.

## Normal release

Start from a clean branch containing everything intended for the release, then run:

```bash
./release.py status
./release.py prepare
```

`prepare` fetches the latest tags and checks every `server/*` Python package independently. A package is only considered changed when files under that package changed since its latest scoped tag. For every changed package it prompts for a major, minor, or patch bump. Packages with no tag yet keep their current manifest version so their first release establishes a baseline.

VODLoft itself is prompted separately. You can choose major, minor, patch, or enter an exact semantic version. The command updates the root `pyproject.toml`, updates any changed package manifests and `__version__` constants, then runs `uv lock` once so the workspace lockfile stays consistent.

For automation or a known application version, use:

```bash
./release.py prepare --app-version 1.2.0
./release.py prepare --app-bump minor
./release.py prepare --dry-run
```

Review the resulting diff, run the normal tests/build, commit it, and merge it to `main`.

After the version-preparation commit is on `main`:

```bash
git switch main
git pull --ff-only
./release.py publish
```

`publish` refuses to run unless the worktree is clean and local `main` exactly matches `origin/main`. It then:

1. determines which Python packages need a tag;
2. passes `MAJOR.MINOR.PATCH`, `MAJOR.MINOR`, and `MAJOR` explicitly to `./deploy.sh --tag-level main`; the main level contributes the channel aliases `latest`, `pre-release`, `develop`, and `test`;
3. creates annotated package tags for changed packages (or an initial baseline tag for packages that have never been tagged);
4. creates the application tag `vMAJOR.MINOR.PATCH`;
5. pushes package tags atomically;
6. pushes the application tag separately so GitHub always receives a dedicated `v*` tag push event.

`deploy.sh` accepts `--tag-level main|pre-release|develop|test`. Levels cascade through their sibling channel tags: `main` publishes `latest`, `pre-release`, `develop`, and `test`; `pre-release` publishes `pre-release`, `develop`, and `test`; `develop` publishes `develop` and `test`; and `test` publishes only `test`. Positional tags are added to that set. When neither a tag level nor positional tags are supplied, the level is inferred from the current branch. Version-derived tags remain the release tool's responsibility.

The separate application tag push triggers `.github/workflows/release.yml`. The workflow verifies that the tag matches the version in the root `pyproject.toml` and creates a draft GitHub Release with generated notes. While VODLoft is in beta, every `v0.*` release is marked as a pre-release; from 1.0.0 on, releases are marked as the latest release. Review and edit those notes in GitHub, then publish the Release manually when it is ready.

The draft starts with an **Upgrading** section: back up `config`, then two commands that pull `ghcr.io/samuelvisser/vodloft:MAJOR.MINOR.PATCH`, tag it as `latest` (the tag the shipped `docker-compose.yml` uses) and start it, with a link to the step-by-step guide in the wiki (Backups and Upgrades). Users keep `latest` in their compose file, and the commands on an older release page still install that release. The text lives in `.github/release-notes/upgrade-steps.md`; `./release.py upgrade-steps --version X.Y.Z` prints it for any release. Put upgrade notes that only apply to this release above those lines and keep them short; longer explanations belong in the wiki.

The draft also has the release's `.docker/docker-compose.yml` attached as `docker-compose.yml`, so the compose file for any version can be downloaded from `https://github.com/samuelvisser/vodloft/releases/download/vX.Y.Z/docker-compose.yml`.

### Debian packages and the apt repository

The same workflow builds VODLoft's Debian packages (`vodloft_X.Y.Z_amd64.deb` and `_arm64.deb`, see `.debian/`) and attaches them to the draft with their signed apt index (`Packages`, `Release`, `InRelease`, `Release.gpg`) and the public key users install (`vodloft-archive-keyring.gpg`). The packages take their UI from the release's container image, so `publish` must have pushed the image first.

Users' apt reads `https://github.com/samuelvisser/vodloft/releases/latest/download`, which GitHub sends to the newest published release that is not a pre-release. A version therefore reaches `apt upgrade` when you publish its draft, and never while it is a draft or a `v0.*` pre-release; a pre-release's packages can still be installed from its release page.

The packages also carry the public key (`/etc/apt/keyrings/vodloft-archive-keyring.gpg`), and their first install adds `/etc/apt/sources.list.d/vodloft.sources` unless apt already reads VODLoft from somewhere, so a `.deb` installed by hand is updated by `apt upgrade` too. The index is signed with the `APT_SIGNING_KEY` repository secret. Create that key once with `.debian/new-signing-key.sh`, which prints how to store it, and keep a backup: users trust this key, so replacing it means every user has to install the new one by hand.

To build a package yourself: `.debian/build-deb.sh --ui-image ghcr.io/samuelvisser/vodloft:X.Y.Z --arch amd64` (or `--ui-dir ui/dist` for a UI you built), which needs Docker and writes it to `dist/`. `.debian/smoke-test.sh dist/vodloft_X.Y.Z_amd64.deb debian:12 ubuntu:22.04` installs it in clean containers and checks that VODLoft starts. The **Debian package** workflow does both, and runs lintian, on every pull request that changes the package or VODLoft's dependencies.

The package bundles the Python named in `.python-version`. `uv` only knows the Python releases that were out when it was released, so when `.python-version` moves to a newer Python, raise `UV_VERSION` in `.debian/stage.sh` too; the build stops with that advice when they do not match.

## Release candidates

A release candidate, such as `1.0.0rc1`, tests a release before it reaches users: on Docker and through apt.

```bash
git switch pre-release/1.0.0
git pull --ff-only
./release.py prepare --app-version 1.0.0rc1
# commit the version change and push it to pre-release/1.0.0
./release.py publish
```

A release candidate is published from its `pre-release/*` branch, or from `main` once that branch is merged into it, like
a release. Its version uses Python's spelling (`1.0.0rc1`, tag `v1.0.0rc1`); workspace packages keep their versions and get no tags until the release itself. `publish` pushes only the image tag `ghcr.io/samuelvisser/vodloft:1.0.0rc1`, so `latest` and the other channel tags stay where they are.

The workflow makes it a draft pre-release with Debian packages like any release. apt calls its version `1.0.0~rc1`, which comes before `1.0.0`, so a tester's `apt upgrade` later installs the release.

### The apt beta channel

Since a pre-release is never `latest`, testers follow the beta channel: one GitHub Release, tagged `beta`, whose packages and apt index are always those of the newest published release or release candidate. When you publish a release or release candidate on GitHub, `.github/workflows/apt-beta.yml` copies its `.deb`s and signed index into the `beta` release (and makes that release the first time). It never takes the channel back to an older version, so publishing a fix to an older release leaves it alone. Testers set it up once:

```bash
curl -fsSL https://github.com/samuelvisser/vodloft/releases/download/beta/vodloft-archive-keyring.gpg | sudo tee /usr/share/keyrings/vodloft-archive-keyring.gpg > /dev/null
echo "deb [signed-by=/usr/share/keyrings/vodloft-archive-keyring.gpg] https://github.com/samuelvisser/vodloft/releases/download/beta ./" | sudo tee /etc/apt/sources.list.d/vodloft.list
sudo apt update && sudo apt install vodloft
```

From then on `sudo apt update && sudo apt upgrade` brings every candidate and every release. A release candidate's `.deb` installed by hand adds the beta channel too, rather than `latest`. Publish a release only once its packages are attached: the channel workflow fails for a release without them, and **Actions → Update the apt beta channel → Run workflow** with its tag puts it in the channel afterwards.

If the tag-triggered workflow ever needs to be retried, open **Actions → Publish GitHub Release → Run workflow**, enter the existing application tag (for example `v1.0.0`), and run it. The manual workflow checks out that exact tag and performs the same version verification and draft-release creation as the automatic flow.

If the container has already been published separately, use:

```bash
./release.py publish --skip-container
```

For non-interactive publishing after you have reviewed the planned tags:

```bash
./release.py publish --yes
```

## VODLoft 0.1.0

VODLoft starts at `0.1.0`, forked from WireLoft `1.2.4`. The package tags inherited from WireLoft (`backend-v…`, `downloader-v…` and so on) are not present in this repository, so VODLoft 0.1.0 resets every workspace package to `0.1.0` as well:

```bash
./release.py prepare --app-version 0.1.0 --package-version 0.1.0
```

`--package-version` sets every package under `server/` to one exact version instead of prompting per package. It refuses a version that is not newer than a package's latest tag, so it is only useful for a fresh baseline like this one. The first `publish` then creates `vX.Y.Z` plus a `<package>-v0.1.0` baseline tag for each package.
