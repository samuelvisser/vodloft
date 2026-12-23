#!/usr/bin/env bash
# Install the self-hosted GitHub Actions runner that installs main, pre-release/* and test on this server
# (.github/workflows/deploy.yml). Run it once, on the server, while VODLoft runs:
#   sudo ./setup-runner.sh <deploy folder> <runner user> <registration token>
# The runner user must exist and be in the docker group. See DEV_SETUP.md, "Automatic deploys".
set -euo pipefail

REPO="samuelvisser/vodloft"
CONTAINER="vodloft"
VERSION="2.339.1"   # the runner updates itself after this
SHA256="54f810059f43463d2caf9d57fec2fc04fab8f57fd207c6d77be57ff7f07ba11f"
HOOK="/usr/local/lib/vodloft-runner/allow-job.sh"

if [[ $# -ne 3 || -z "$3" ]]; then
  echo "Usage: sudo $0 <deploy folder> <runner user> <registration token>" >&2
  exit 1
fi
if [[ $EUID -ne 0 ]]; then
  echo "Run this with sudo." >&2
  exit 1
fi
DEPLOY_DIR="$(readlink -f "$1")"; RUNNER_USER="$2"; TOKEN="$3"
[[ -d "$DEPLOY_DIR" ]] || { echo "$DEPLOY_DIR is not a folder." >&2; exit 1; }
grep -qw docker <<< "$(id -nG "$RUNNER_USER")" || { echo "$RUNNER_USER is not in the docker group." >&2; exit 1; }
docker inspect "$CONTAINER" >/dev/null 2>&1 || { echo "Start VODLoft (container $CONTAINER) first." >&2; exit 1; }
RUNNER_DIR="$(getent passwd "$RUNNER_USER" | cut -d: -f6)/actions-runner-vodloft"
if [[ -e "$RUNNER_DIR/.runner" ]]; then
  echo "A runner is already set up in $RUNNER_DIR." >&2
  exit 1
fi
as_runner() { sudo -u "$RUNNER_USER" -H "$@"; }

# The runner reads the compose files VODLoft was started with and the .env beside them, reads the Font Awesome token
# in secrets/npmrc, and appends to deployed.log. Nothing else: it reaches the database through Docker.
label() { docker inspect --format "{{index .Config.Labels \"com.docker.compose.$1\"}}" "$CONTAINER"; }
COMPOSE_DIR="$(label project.working_dir)"
IFS=, read -ra COMPOSE_FILES <<< "$(label project.config_files)"
if [[ -z "$COMPOSE_DIR" || ${#COMPOSE_FILES[@]} -eq 0 ]]; then
  echo "$CONTAINER was not started with docker compose." >&2
  exit 1
fi
for file in "${COMPOSE_FILES[@]}" "$COMPOSE_DIR/.env"; do
  [[ ! -f "$file" ]] || setfacl -m "u:$RUNNER_USER:r" "$file"
done
touch "$DEPLOY_DIR/deployed.log"
setfacl -m "u:$RUNNER_USER:rw" "$DEPLOY_DIR/deployed.log"
if [[ -f "$DEPLOY_DIR/secrets/npmrc" ]]; then
  setfacl -m "u:$RUNNER_USER:x" "$DEPLOY_DIR/secrets"
  setfacl -m "u:$RUNNER_USER:r" "$DEPLOY_DIR/secrets/npmrc"
else
  echo "Note: there is no $DEPLOY_DIR/secrets/npmrc, so automatic builds get the Free icons until you add it."
fi
for file in "${COMPOSE_FILES[@]}"; do
  as_runner test -r "$file" || { echo "$RUNNER_USER cannot read $file." >&2; exit 1; }
done

# Runs before every job, outside the repository's reach: refuse anything but this repository's deploy workflow on
# main, pre-release/* or test. A pull request from a fork can ask for this runner with a workflow of its own; it
# stops here.
install -d -m 755 "$(dirname "$HOOK")"
cat > "$HOOK" <<HOOK_END
#!/usr/bin/env bash
ref="\${GITHUB_WORKFLOW_REF:-}"
prefix="$REPO/.github/workflows/deploy.yml@refs/heads/"
if [[ "\$ref" != "\${prefix}main" && "\$ref" != "\${prefix}test" && "\$ref" != "\${prefix}pre-release/"* ]] \\
   || [[ ! "\${GITHUB_EVENT_NAME:-}" =~ ^(push|workflow_dispatch)\$ ]]; then
  echo "This runner only installs main, pre-release/* and test of $REPO."
  exit 1
fi
HOOK_END
chmod 755 "$HOOK"

echo "Downloading the runner..."
as_runner mkdir -p "$RUNNER_DIR"
cd "$RUNNER_DIR"
as_runner curl -fsSL -o runner.tar.gz \
  "https://github.com/actions/runner/releases/download/v$VERSION/actions-runner-linux-x64-$VERSION.tar.gz"
echo "$SHA256  runner.tar.gz" | sha256sum -c --quiet
as_runner tar xzf runner.tar.gz
as_runner rm runner.tar.gz

# A neutral name: GitHub prints it in every run log.
as_runner ./config.sh --unattended --url "https://github.com/$REPO" --token "$TOKEN" \
  --name vodloft-deploy --labels vodloft --replace
echo "ACTIONS_RUNNER_HOOK_JOB_STARTED=$HOOK" | as_runner tee -a .env >/dev/null

./svc.sh install "$RUNNER_USER"
./svc.sh start
echo "Done: the runner is installed and starts with the server."
