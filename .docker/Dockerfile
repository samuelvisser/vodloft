# syntax=docker/dockerfile:1

########################################
# 1) Build the React UI (Vite + TS)
########################################
# The UI is plain files, the same on every platform: build it once, natively, on the
# machine that runs the build, also when the image is built for other platforms.
FROM --platform=$BUILDPLATFORM node:26-alpine AS ui-build

WORKDIR /ui

ARG VODLOFT_PRO_ICONS=false

COPY ui/package.json ui/package-lock.json ./

# Keep npm's package download cache independently of Docker's normal layer cache
RUN --mount=type=secret,id=npmrc,target=/ui/.npmrc,required=false \
    --mount=type=cache,id=vodloft-npm,target=/root/.npm,sharing=locked \
    if [ "$VODLOFT_PRO_ICONS" = "true" ]; then \
        npm ci \
            --include=optional \
            --prefer-offline \
            --no-audit \
            --no-fund; \
    else \
        npm ci \
            --registry=https://registry.npmjs.org \
            --prefer-offline \
            --no-audit \
            --no-fund; \
    fi

# Optional label shown after the version number, e.g. "PR#15" -> "0.1.0 PR#15". It may hold a
# branch name such as "pre-release/0.8.0", so sed uses | and the label's |, & and \ are escaped.
# Test deployments use it to show which build is running. Declared only after
# npm ci on purpose: every RUN after an ARG has that ARG in its cache key, so a
# label that changes per deploy would otherwise reinstall all packages each time.
ARG VODLOFT_BUILD_LABEL=

# Give Vite the correct application version to bake in
COPY pyproject.toml /pyproject.toml
RUN if [ -n "$VODLOFT_BUILD_LABEL" ]; then \
        label=$(printf '%s' "$VODLOFT_BUILD_LABEL" | sed -e 's/[\\|&]/\\&/g'); \
        sed -i -E "s|^version = \"([^\"]*)\"|version = \"\1 $label\"|" /pyproject.toml; \
    fi
COPY ui/ ./

# Every build gets an id of its own, baked into the UI and read by the backend, so an open page
# reloads after a deploy even when the version stays the same, as it does for test builds.
RUN date -u +%Y%m%d%H%M%S%N > /build-id \
    && export VODLOFT_BUILD_ID="$(cat /build-id)" \
    && if [ "$VODLOFT_PRO_ICONS" = "true" ]; then \
        npm run build:pro-icons; \
    else \
        npm run build; \
    fi


########################################
# 2) Backend + runtime image
########################################
FROM python:3.15-slim AS runtime

# ffmpeg -> remuxing downloaded video into .mp4
# nginx  -> serves the built UI and reverse-proxies /api/* to the backend
# tzdata -> lets TZ select a real timezone
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        nginx \
        tzdata \
        bash \
    && rm -rf /var/lib/apt/lists/*

# uv: reproducible installs straight from uv.lock
RUN pip install --no-cache-dir --root-user-action=ignore uv

WORKDIR /app

# Use the Python interpreter already supplied by python:3.15-slim.
ENV UV_PYTHON_PREFERENCE=only-system \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./

# Workspace packages are installed editable and therefore need their source
# trees present when uv sync runs.
COPY server ./server

# Preserve uv's download/build cache independently of Docker's normal layer cache
RUN --mount=type=cache,id=vodloft-uv,target=/root/.cache/uv,sharing=locked \
    uv sync --frozen --no-dev

# Applied after uv sync: the labelled version is for display only, not a valid package version.
ARG VODLOFT_BUILD_LABEL=
RUN if [ -n "$VODLOFT_BUILD_LABEL" ]; then \
        label=$(printf '%s' "$VODLOFT_BUILD_LABEL" | sed -e 's/[\\|&]/\\&/g'); \
        sed -i -E "s|^version = \"([^\"]*)\"|version = \"\1 $label\"|" pyproject.toml; \
    fi

# Default config seed, copied into the /config volume on first run if missing.
COPY config/config.yml.default ./config/config.yml.default

# VODLoft's browser extension, built with the UI, which VODLoft offers as a download (/api/browser-extension)
COPY --from=ui-build /ui/dist-extension ./ui/dist-extension

# Built UI static assets, and the id of the build they are.
COPY --from=ui-build /ui/dist /usr/share/nginx/html
COPY --from=ui-build /build-id ./build-id

# nginx: single entrypoint on :80 serving the UI and proxying /api to uvicorn.
COPY .docker/app/nginx.conf /etc/nginx/conf.d/default.conf

RUN rm -f /etc/nginx/sites-enabled/default

COPY .docker/app/scripts/entrypoint.sh /entrypoint.sh

RUN chmod +x /entrypoint.sh

# The user VODLoft runs as when PUID and PGID are not set. The entrypoint starts as root, makes /config
# theirs, and then drops to this user.
RUN groupadd --system --gid 1000 vodloft \
    && useradd --system --uid 1000 --gid vodloft --home-dir /config/home --no-create-home \
        --shell /usr/sbin/nologin vodloft

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    TZ=UTC \
    VL_CONFIG_FILE=/config/config.yml \
    VL_DATABASE_PATH=/config/vodloft.db \
    PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring \
    XDG_DATA_HOME=/config/keyring/data \
    XDG_CONFIG_HOME=/config/keyring/config

# The database and background migration revisions this image brings a database to, as labels, so they can be read
# without running the image. .docker/migration-revisions.py prints them for --build-arg; the build refuses values
# that are not this code's own. A build without them has no such labels, and automatic deploys refuse to install
# over an image without them.
ARG VODLOFT_DATABASE_REVISION=
ARG VODLOFT_BACKGROUND_MIGRATION_REVISION=
RUN if [ -n "$VODLOFT_DATABASE_REVISION$VODLOFT_BACKGROUND_MIGRATION_REVISION" ]; then \
        python -c 'import os, sys; \
from backend.db.migrations import get_head_revision; \
from backend.db.background_migrations import get_background_migration_head_revision; \
given = (os.environ["VODLOFT_DATABASE_REVISION"], os.environ["VODLOFT_BACKGROUND_MIGRATION_REVISION"]); \
heads = (get_head_revision(), get_background_migration_head_revision() or ""); \
sys.exit(None if given == heads else f"Revisions {given} given, but this code is at {heads}.")'; \
    fi

# OpenContainers metadata.
ARG VODLOFT_VERSION=development
ARG VODLOFT_REVISION=unknown

LABEL org.opencontainers.image.title="VODLoft" \
      org.opencontainers.image.url="https://vodloft.com" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.source="https://github.com/samuelvisser/vodloft" \
      org.opencontainers.image.version="${VODLOFT_VERSION}" \
      org.opencontainers.image.revision="${VODLOFT_REVISION}" \
      vodloft.database-revision="${VODLOFT_DATABASE_REVISION}" \
      vodloft.background-migration-revision="${VODLOFT_BACKGROUND_MIGRATION_REVISION}"

VOLUME ["/config", "/downloads"]

EXPOSE 80

# Healthy while the database answers and the scheduler runs (see /api/health).
# Database migrations run before the API starts, so the first start may take a while.
HEALTHCHECK --interval=1m --timeout=10s --start-period=5m --start-interval=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1/api/health', timeout=8).status == 200 else 1)"

ENTRYPOINT ["/entrypoint.sh"]