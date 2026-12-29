→ These are some loose, very unorganized dev notes.

## Important information about the project.
1. dw_id's cannot be trusted to remain the same. They may change over time. Use slugs instead.


## Building it yourself
The included Docker setup builds the React UI and the FastAPI backend into a
single image.

```bash
docker compose up -d --build
```

Then open http://localhost:8080.

Or with plain `docker`:

```bash
docker build -t vodloft -f .docker/Dockerfile .
docker run -d \
  -p 8080:80 \
  -v $(pwd)/config:/config \
  -v $(pwd)/downloads:/downloads \
  -e TZ=Europe/Amsterdam \
  --name vodloft \
  vodloft
```

### Font Awesome Pro builds

The normal `npm run build` path deliberately uses Font Awesome Free. The same
build can be requested explicitly with `npm run build:free-icons`. The Free
Font Awesome packages are pinned to Font Awesome 7, matching the artwork used
by the paid VODLoft kit so icons available in both sets stay visually aligned.

For a credential-free checkout, install UI dependencies from the public npm
registry:

```bash
npm --prefix ui ci --registry=https://registry.npmjs.org
```

The paid kit is an optional dependency, so unavailable private credentials do
not prevent the normal install. Other optional packages are still installed,
including platform-specific dependencies required by Vite and Rollup.

To validate the real paid icon set, create `ui/.npmrc` (never committed, see
`ui/.gitignore`) with your Font Awesome npm authentication, for example:

```
@awesome.me:registry=https://npm.fontawesome.com/
//npm.fontawesome.com/:_authToken=<your token>
```

Then install dependencies including the paid kit and run:

```bash
npm --prefix ui ci --include=optional
npm run build:pro-icons
```

A Docker image with Pro icons can be built explicitly with:

```bash
docker build -t vodloft -f .docker/Dockerfile . \
  --build-arg VODLOFT_PRO_ICONS=true \
  --secret id=npmrc,src=ui/.npmrc
```

The npm credentials are mounted only into the dependency-install step and are
never copied into the image.

## Publishing a release image
`./deploy.sh [tag]` intentionally builds with Font Awesome Pro icons and pushes
the image to `ghcr.io/samuelvisser/vodloft`. Because releases use the paid
icon set, `ui/.npmrc` is required for this command. You can select the
automatic channel tag explicitly with
`./deploy.sh --tag-level main|pre-release|develop|test`. If no tag level is
given, it is inferred from the current branch: `main`, `pre-release/*`,
`develop`, or `test` for any other branch. Levels cascade through their
channel aliases: `main` publishes `latest`, `pre-release`, `develop`, and
`test`; `pre-release` publishes `pre-release`, `develop`, and `test`;
`develop` publishes `develop` and `test`; and `test` publishes only
`test`. Positional tags are added to that set, or used exactly as supplied
when no level is selected. Version-derived aliases are supplied by
`release.py`; `deploy.sh` does not read or parse the application version.

It needs a GitHub personal access token with `write:packages` scope to log
in to ghcr.io, picked up in order from: the `GHCR_TOKEN` env var, a local
token file (default `~/.config/vodloft/ghcr_token`, override with
`$GHCR_TOKEN_FILE`), or an interactive hidden prompt as a last resort --
which then offers to save it to that file (created with permissions
restricted to your user only) so later runs don't ask again. The token is
never passed as a CLI argument and never printed.

## Automatic deploys

Every push to `main`, to a `pre-release/*` branch or to `test` is installed on the maintainer's own VODLoft server by
[`deploy.yml`](.github/workflows/deploy.yml). `test` is for a build you want on the server without calling it a
pre-release. Open pull requests are not installed: deploy those by hand, as before. The workflow runs on a
self-hosted GitHub Actions runner on that server, which only connects out to GitHub, so no port is opened and the
server needs no GitHub login. The job:

1. builds the image `vodloft:deploy-<commit>` from the pushed commit (with the Pro icons from the deploy folder's
   `secrets/npmrc`), and stops if the migrations have more than one head;
2. refuses to go on unless the server's database stays the same or is upgraded. Every image carries the database and
   background migration revisions it brings a database to as the labels `vodloft.database-revision` and
   `vodloft.background-migration-revision`; the new commit is only installed when its migrations hold the running
   image's revisions. So an older branch, such as `main` while a newer pre-release runs, or a commit without the
   migration of a pull request you installed by hand, is never installed over it. An image without those labels is
   refused too, rather than run to find out. The run turns red and says why;
3. copies a SQLite database to `backups/before-deploy/` in the config folder (the newest 10 copies are kept);
4. restarts VODLoft with the compose files it was started with and waits until it is healthy;
5. checks that the new commit is live, and adds a line to `deployed.log` in the deploy folder.

Only the newest push of a branch is installed, and installs run one at a time. If the build, the check or the backup
fails, the running version is left alone. If the new version does not become healthy, nothing is rolled back,
because the database may already be upgraded: look at `docker logs vodloft` on the server.

The workflow file only works on branches that have it, so it starts working on `main` with the next release.

### Keeping server details out of GitHub

Run logs are readable by anyone, and nothing about the server is kept in GitHub, not even as a secret. The setup script
saves the deploy folder (with `deployed.log` and `secrets/npmrc`) and the optional public address in
`/etc/vodloft-deploy.conf` on the server. Each job reads that file first and masks its values and the server's host
name in the log. Never print container logs, the environment or the compose configuration in the workflow.

### Setting up the runner

Use a separate user that is in the `docker` group. Put the Font Awesome `.npmrc` in `secrets/npmrc` in the deploy
folder, copy [`scripts/server/setup-runner.sh`](scripts/server/setup-runner.sh) to the server and run it while VODLoft
runs:

```bash
sudo ./setup-runner.sh <deploy folder> <runner user> <registration token> [public address]
```

The token comes from **Settings → Actions → Runners → New self-hosted runner** and works for an hour. The public
address, such as `https://vodloft.example.com`, is optional: with it, each deploy also checks that VODLoft answers
there. The script installs the runner as a service, saves the settings and lets the runner's user read the compose
files VODLoft was started with, their `.env` and `secrets/npmrc`. Do not run `update.sh` while a deploy is running.

To change the folder or the address later, or after an editor replaced a compose file and dropped the runner's
permission to read it, run the script again with `-` instead of a token:

```bash
sudo ./setup-runner.sh <deploy folder> <runner user> - [public address]
```

Builds by hand must carry the revision labels too, or the next automatic install refuses to replace them.
[`.docker/migration-revisions.py`](.docker/migration-revisions.py) prints both revisions, and the build checks them
against the code. In a build script:

```bash
read -r database background <<< "$(python3 .docker/migration-revisions.py)"
docker build ... --build-arg VODLOFT_DATABASE_REVISION="$database" \
  --build-arg VODLOFT_BACKGROUND_MIGRATION_REVISION="$background" ...
```

`deploy.sh` does this for the published images. To see the revisions of an image without running it:
`docker image inspect --format '{{index .Config.Labels "vodloft.database-revision"}}' <image>`.

### Keeping the runner safe

The repository is public, so anyone can open a pull request with a workflow that asks for this runner. The runner
refuses every job except this repository's deploy workflow on `main`, `pre-release/*` or `test`, pushed or started by
hand (a check on the server that the repository cannot change). Also:

- set **Settings → Actions → General → Approval for running fork pull request workflows** to **Require approval for
  all external contributors**;
- add a ruleset that lets only the maintainer push to `main`, `pre-release/*` and `test`.

## Development
### UI (React 19, Vite + TypeScript)

A web UI is included for navigation and demonstration purposes. It now uses a proper build step so you can write JSX and TypeScript.

### Develop (recommended)
The UI needs Node.js 26 or newer. The backend runs on Python 3.15; `uv sync` downloads it for you when it is missing.

Bash:
```bash
npm --prefix ui ci --registry=https://registry.npmjs.org
cd <PROJECT_DIR>\vodloft\ui
npm run dev
```
Open the URL shown by Vite (usually http://localhost:5173/). Edits to `.tsx` and `.css` files hot‑reload. The normal dev server uses Font Awesome Free; use `npm run dev:pro-icons` when you specifically need to inspect the paid icon set.

### Build for production
```bash
cd <PROJECT_DIR>\vodloft\ui
npm run build
```

`npm run build` is the credential-free Font Awesome Free build. Use
`npm run build:free-icons` for the explicit equivalent or
`npm run build:pro-icons` with valid Font Awesome credentials to validate the
paid kit.

### Dev backend
A simple backend is included and reads its data from the SQLite database.
Run the backend (in repo root):

```bash
uv sync
backend-api run --debug
```

This starts the backend API at http://127.0.0.1:5001

Run the React UI after installing its dependencies as shown above:

```bash
cd ui
npm run dev
```

### Automated tests

The default backend suite is isolated from both the live Daily Wire API and
`config/vodloft.db`. Install the development dependency group and run it from
the repository root:

```bash
uv sync --group dev
uv run pytest
```

The tests run on every core at once (pytest-xdist). Pass `-n0` to run them in
one process, for example to stop at a breakpoint.

Network sockets are disabled during this suite. Requests in `tests/rest` are
manual integration aids and require an access token supplied through a private
JetBrains HTTP Client environment file.

### Dailywire API
#### DailyWire API CLI

You can list episodes for a DailyWire show using the dailywire-api helper.

Example (bash):
```bash
dailywire-api show list --slug the-ben-shapiro-show
```

Options:
- --all: include all episodes by following seasons and pagination
- --json: output JSON instead of plain lines
- --access-token <JWT>: optional bearer token for premium content
- --membership-plan <PLAN>: optional membership plan (e.g., AllAccess)

### Database (SQLite or PostgreSQL)

The backend uses SQLite unless `VL_DATABASE_URL` (or `databaseUrl` in `config.yml`) names another database.
- Default development DB path: config/vodloft.db
- Docker mounts the same project `config` directory at `/config` and uses `/config/vodloft.db`, so local development and Docker operate on the same database by default.

#### Create and seed the database

Bash (repo root):
```bash
# Create database and tables
backend-api db init

# Seed database with demo data
backend-api db seed

# Use a custom database path
backend-api db init --db <DATA_DIR>/vodloft.db
backend-api db seed --db <DATA_DIR>/vodloft.db
```

#### PostgreSQL

```bash
# Run against PostgreSQL (the database must exist; an empty one gets the current schema)
export VL_DATABASE_URL=postgresql+psycopg://vodloft:password@localhost/vodloft
backend-api db upgrade
backend-api run --debug

# Or name it per command
backend-api db current --database-url postgresql+psycopg://vodloft:password@localhost/vodloft

# Copy a SQLite database into an empty PostgreSQL database (the SQLite file is upgraded first)
backend-api db copy-from-sqlite config/vodloft.db
```

A new PostgreSQL database is created straight from the models and marked current, because the migrations
written so far assume SQLite. Every migration added from now on runs on both databases, so write them with
portable Alembic operations, and keep SQLite-only statements behind a check of `op.get_bind().dialect.name`.

Run the unit tests on PostgreSQL by pointing `VL_TEST_POSTGRESQL_URL` at an empty database they may fill.
Tests that build an in-memory SQLite database then get a PostgreSQL schema of their own, and tests marked
`sqlite_only` are skipped:

```bash
VL_TEST_POSTGRESQL_URL='postgresql+psycopg://postgres@/vodloft_test?host=/var/run/postgresql' uv run pytest
```

#### Backend API commands

```bash
# Start backend server (development mode with auto-reload)
backend-api run --debug

# Start backend server (production mode)
backend-api run

# Start on custom host
backend-api run --host 0.0.0.0 --port 8000

# Stop all running backend processes
backend-api stop
```

Notes:
- Database seeding is idempotent: running it multiple times won't duplicate rows.
