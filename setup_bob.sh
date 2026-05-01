#!/usr/bin/env bash
# Bob bootstrap script for Debian (Pi OS Bookworm) / Ubuntu 22.04+.
# Idempotent where feasible. Fails loudly on any step.
#
# Run as your normal user from a checkout of the repo:
#     bash setup_bob.sh
#
# Provisions a `bob` system user, deploys the repo to /home/bob/bob-src,
# builds a venv, installs deps, sets ACLs so bob can read Clippy's walnuts,
# creates symlinks so memory.py's Path.home() references resolve to the
# shared locations, installs the systemd unit, and enables it (without --now).
# Operator finishes by editing .env and starting the service.

set -euo pipefail

log()  { printf '\033[1;36m[bob]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[bob]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[bob]\033[0m %s\n' "$*" >&2; exit 1; }

[[ "$(uname -s)" == "Linux" ]] || die "setup_bob.sh is Linux-only."
[[ $EUID -ne 0 ]] || die "Run as your normal user; sudo will be invoked as needed."

REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

SERVICE_USER="bob"
SERVICE_HOME="/home/${SERVICE_USER}"
DEPLOY_DIR="${SERVICE_HOME}/bob-src"
RUNTIME_DIR="${SERVICE_HOME}/bob"
VENV_DIR="${DEPLOY_DIR}/venv"
ENV_FILE="${DEPLOY_DIR}/.env"
SYSTEMD_DIR="/etc/systemd/system"
UNIT_FILE="${SYSTEMD_DIR}/bob.service"

# Where Clippy lives — Bob reads its walnuts from here via symlinks + ACLs.
CLIPPY_USER="clippy"
CLIPPY_HOME="/home/${CLIPPY_USER}"
CLIPPY_RESEARCH_WALNUTS="${CLIPPY_HOME}/clippy/walnuts"      # ai-tech.md, finance-geo.md, etc.
CLIPPY_PROJECT_WALNUTS="${CLIPPY_HOME}/walnuts"              # agent-network/, klaus/, cre-llm/

# --- baseline packages ------------------------------------------------------

log "Updating apt and installing baseline packages"
sudo apt-get update
sudo apt-get install -y \
    build-essential git curl rsync ufw acl \
    ca-certificates \
    python3 python3-venv python3-dev

# --- service user + deploy dir ----------------------------------------------

if ! id -u "${SERVICE_USER}" >/dev/null 2>&1; then
    log "Creating system user ${SERVICE_USER}"
    sudo useradd --system --create-home --home-dir "${SERVICE_HOME}" \
        --shell /bin/bash "${SERVICE_USER}"
fi

if ! id -u "${CLIPPY_USER}" >/dev/null 2>&1; then
    die "Clippy user does not exist on this host. Bob shares Clippy's walnuts and expects Clippy to be installed first. Run setup_clippy.sh from the Clippy repo, then re-run this."
fi

log "Deploying repo to ${DEPLOY_DIR}"
sudo mkdir -p "${DEPLOY_DIR}"
# --delete is intentional so files removed in source disappear on redeploy.
# .env and venv are preserved so secrets and the installed venv survive.
sudo rsync -a --delete \
    --exclude 'venv/' \
    --exclude '.env' \
    --exclude '__pycache__/' \
    --exclude '.git/' \
    --exclude '.DS_Store' \
    --exclude '.claude/' \
    "${REPO_DIR}/" "${DEPLOY_DIR}/"
sudo chown -R "${SERVICE_USER}:${SERVICE_USER}" "${DEPLOY_DIR}"

# --- runtime dir (~/bob/ as the bob user — output/, bob.log, builds.json) ---

log "Creating runtime dir ${RUNTIME_DIR}"
sudo -u "${SERVICE_USER}" mkdir -p "${RUNTIME_DIR}/output"

# --- ACLs so bob can read Clippy's walnuts ----------------------------------
#
# /home/clippy is mode 0700 by default on Trixie — the bob user can't traverse
# it without explicit grant. We use ACLs (not group membership or chmod o+r)
# so the rest of Clippy's home stays private, and only the specific walnut
# directories become readable.
#
# Pattern:
#   - traverse-only `--x` on /home/clippy and /home/clippy/clippy
#   - recursive `r-x` on /home/clippy/walnuts and /home/clippy/clippy/walnuts
#   - default ACL `r-x` on those same dirs so future files inherit access

log "Granting bob ACL access to Clippy's walnut directories"

sudo setfacl -m "u:${SERVICE_USER}:--x" "${CLIPPY_HOME}"

if [[ -d "${CLIPPY_RESEARCH_WALNUTS}" ]]; then
    sudo setfacl -m "u:${SERVICE_USER}:--x" "${CLIPPY_HOME}/clippy"
    sudo setfacl -R -m "u:${SERVICE_USER}:r-x" "${CLIPPY_RESEARCH_WALNUTS}"
    sudo setfacl -R -d -m "u:${SERVICE_USER}:r-x" "${CLIPPY_RESEARCH_WALNUTS}"
else
    warn "${CLIPPY_RESEARCH_WALNUTS} does not exist yet — bob will see no Clippy research until Clippy starts producing walnuts."
fi

if [[ -d "${CLIPPY_PROJECT_WALNUTS}" ]]; then
    sudo setfacl -R -m "u:${SERVICE_USER}:r-x" "${CLIPPY_PROJECT_WALNUTS}"
    sudo setfacl -R -d -m "u:${SERVICE_USER}:r-x" "${CLIPPY_PROJECT_WALNUTS}"
else
    warn "${CLIPPY_PROJECT_WALNUTS} does not exist yet — Robert's project walnuts must be at ${CLIPPY_PROJECT_WALNUTS}/{agent-network,klaus,cre-llm}/. Migrate them before starting bob."
fi

# --- symlinks so memory.py's Path.home() references resolve ----------------
#
# Bob's memory.py uses Path.home() / "walnuts" and Path.home() / "clippy" / "walnuts".
# Rather than fork the code with an env-var override, we put symlinks in
# /home/bob/ that point at Clippy's directories. Read access is gated by the
# ACLs above. If a future deploy ever needs Bob to have its own walnuts, just
# remove the symlinks and put real directories there.

log "Creating symlinks in ${SERVICE_HOME} so Path.home() resolves to shared walnuts"
sudo -u "${SERVICE_USER}" bash <<EOF
set -euo pipefail
ln -sfn '${CLIPPY_PROJECT_WALNUTS}' '${SERVICE_HOME}/walnuts'
ln -sfn '${CLIPPY_HOME}/clippy'     '${SERVICE_HOME}/clippy'
EOF

# --- Python venv as the service user ----------------------------------------

log "Creating Python venv at ${VENV_DIR} (as ${SERVICE_USER})"
sudo -u "${SERVICE_USER}" bash <<EOF
set -euo pipefail
[[ -d '${VENV_DIR}' ]] || python3 -m venv '${VENV_DIR}'
'${VENV_DIR}/bin/pip' install --upgrade pip
'${VENV_DIR}/bin/pip' install -r '${DEPLOY_DIR}/requirements.txt'
EOF

# --- .env -------------------------------------------------------------------

if ! sudo test -f "${ENV_FILE}"; then
    log "Generating .env from template (operator must fill in secrets)"
    sudo -u "${SERVICE_USER}" cp "${DEPLOY_DIR}/.env.template" "${ENV_FILE}"
    sudo chmod 600 "${ENV_FILE}"
fi

# --- systemd unit -----------------------------------------------------------

log "Writing systemd unit ${UNIT_FILE}"
sudo tee "${UNIT_FILE}" >/dev/null <<EOF
[Unit]
Description=Bob the Inventor
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_USER}
WorkingDirectory=${DEPLOY_DIR}
EnvironmentFile=${ENV_FILE}
ExecStart=${VENV_DIR}/bin/python ${DEPLOY_DIR}/main.py --no-bot
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
log "Enabling bob.service (not started yet — fill in .env first)"
sudo systemctl enable bob.service >/dev/null

# --- summary ----------------------------------------------------------------

cat <<EOF

[bob] Install complete.

  Service user:    ${SERVICE_USER}
  Repo deployed:   ${DEPLOY_DIR}
  Runtime dir:     ${RUNTIME_DIR}
  Env file:        ${ENV_FILE}
  Venv:            ${VENV_DIR}
  Walnut symlinks: ${SERVICE_HOME}/walnuts -> ${CLIPPY_PROJECT_WALNUTS}
                   ${SERVICE_HOME}/clippy  -> ${CLIPPY_HOME}/clippy

Next steps:

  1. Fill in ${ENV_FILE} with secrets:
       sudo -u ${SERVICE_USER} \$EDITOR ${ENV_FILE}
     Required: ANTHROPIC_API_KEY, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID
     For Darwin integration: DARWIN_INGEST_URL, DARWIN_API_KEY
       (e.g. http://NintendoPI.local:8769/ingest and the key from Darwin's .env)

  2. Smoke-test proposal generation manually (does not wait for Saturday 02:00):
       sudo -u ${SERVICE_USER} ${VENV_DIR}/bin/python ${DEPLOY_DIR}/main.py --run build

  3. Start the service:
       sudo systemctl start bob.service

  4. Watch the journal:
       sudo journalctl -u bob.service -f

  5. Verify Bob can read Clippy's walnuts (should print file listings, not Permission denied):
       sudo -u ${SERVICE_USER} ls -la ${SERVICE_HOME}/walnuts/
       sudo -u ${SERVICE_USER} ls -la ${SERVICE_HOME}/clippy/walnuts/

EOF
