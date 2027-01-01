#!/bin/bash
#
# Deploy Postbox to production.
#
# Usage:
#   cd ~/projects/postbox && ./scripts/deploy.sh
#
# This script:
#   1. Pulls latest code from main
#   2. Creates a backup of the database
#   3. Rebuilds Docker image (if needed)
#   4. Gracefully restarts containers (preserves data; brief interruption)
#   5. Waits for health check
#
# Preflight failures stop deployment before the running container is touched.
#

set -euo pipefail

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'  # No Color

# Logging
log() {
  echo -e "${GREEN}[$(date +'%Y-%m-%d %H:%M:%S')]${NC} $*"
}

warn() {
  echo -e "${YELLOW}[$(date +'%Y-%m-%d %H:%M:%S')] WARNING:${NC} $*"
}

error() {
  echo -e "${RED}[$(date +'%Y-%m-%d %H:%M:%S')] ERROR:${NC} $*" >&2
  exit 1
}

# Configuration
REPO_DIR="${REPO_DIR:-.}"
DATA_DIR="${REPO_DIR}/data"
BACKUP_DIR="${REPO_DIR}/backups"

log "Starting Postbox deployment..."
log "Repository: $REPO_DIR"

# Validate .env file exists
if [[ ! -f "${REPO_DIR}/.env" ]]; then
  error ".env file not found in $REPO_DIR. Create it before deployment."
fi

cd "$REPO_DIR" || error "Failed to enter repository directory"

set -a
# shellcheck disable=SC1091
source .env
set +a

command -v infisical >/dev/null 2>&1 || error "Infisical CLI is not installed"

INFISICAL_AUTH_FILE="${INFISICAL_AUTH_FILE:-$HOME/.config/infisical/postbox-auth.env}"
if [[ ! -r "$INFISICAL_AUTH_FILE" ]]; then
  error "Infisical Machine Identity credentials are missing or unreadable"
fi

# shellcheck disable=SC1090
source "$INFISICAL_AUTH_FILE"
: "${INFISICAL_CLIENT_ID:?INFISICAL_CLIENT_ID is missing}"
: "${INFISICAL_CLIENT_SECRET:?INFISICAL_CLIENT_SECRET is missing}"
: "${INFISICAL_PROJECT_ID:?INFISICAL_PROJECT_ID is missing}"

INFISICAL_TOKEN="$(infisical login \
  --method=universal-auth \
  --client-id="$INFISICAL_CLIENT_ID" \
  --client-secret="$INFISICAL_CLIENT_SECRET" \
  --silent \
  --plain)"
export INFISICAL_TOKEN
unset INFISICAL_CLIENT_ID INFISICAL_CLIENT_SECRET

infisical_run() {
  infisical run \
    --projectId="$INFISICAL_PROJECT_ID" \
    --env=prod \
    --path=/postbox \
    -- "$@"
}

log "Validating production configuration..."
infisical_run bash scripts/validate-production-config.sh
infisical_run docker compose config --quiet

# 1. Fetch latest code
log "Fetching latest code from main branch..."
git fetch origin main || error "Failed to fetch from remote"

# Check if main is ahead of current
LOCAL_MAIN=$(git rev-parse main)
REMOTE_MAIN=$(git rev-parse origin/main)
if [[ "$LOCAL_MAIN" != "$REMOTE_MAIN" ]]; then
  log "Pulling latest changes..."
  git reset --hard origin/main || error "Failed to reset to origin/main"
else
  log "Already up to date"
fi

POSTBOX_VERSION="$(git describe --tags --always)"  # in every log record
export POSTBOX_VERSION

# 2. Backup database before deployment
if [[ -f "${DATA_DIR}/postbox.db" ]]; then
  log "Creating database backup..."
  mkdir -p "$BACKUP_DIR"

  TIMESTAMP=$(date -u +'%Y-%m-%dT%H%M%SZ')
  BACKUP_FILE="${BACKUP_DIR}/pre-deploy-${TIMESTAMP}.db"

  if command -v sqlite3 &>/dev/null; then
    sqlite3 "${DATA_DIR}/postbox.db" "VACUUM INTO '${BACKUP_FILE}'" || \
      error "Failed to backup database"
    log "Backup created: $BACKUP_FILE"
  else
    warn "sqlite3 not found; skipping database backup"
  fi
else
  log "No database file found; skipping backup"
fi

# 3. Build image
log "Preparing Docker image..."
if infisical_run docker compose build --no-cache; then
  log "Docker image built"
else
  warn "Docker build had issues, but continuing..."
fi

# 4. Gracefully restart containers
log "Restarting containers (graceful restart, brief interruption)..."

# Stop all containers gracefully (sends SIGTERM)
infisical_run docker compose stop --timeout 30 || warn "Some containers did not stop cleanly"

# Remove stopped containers (but not volumes!)
infisical_run docker compose rm -f || warn "Failed to remove containers"

# Start containers fresh
infisical_run docker compose up -d || error "Failed to start containers"

log "Containers started"

# 5. Wait for health check
log "Waiting for service to become healthy..."
HEALTH_URL="http://127.0.0.1:8014/api/ready"
MAX_ATTEMPTS=30
ATTEMPT=0

while [[ $ATTEMPT -lt $MAX_ATTEMPTS ]]; do
  if curl -s --fail "$HEALTH_URL" >/dev/null 2>&1; then
    log "✅ Service is healthy"
    break
  fi

  ATTEMPT=$((ATTEMPT + 1))
  if [[ $ATTEMPT -lt $MAX_ATTEMPTS ]]; then
    echo -n "."
    sleep 2
  fi
done

if [[ $ATTEMPT -ge $MAX_ATTEMPTS ]]; then
  error "Service did not become healthy after $((MAX_ATTEMPTS * 2)) seconds"
fi

# 6. Show status
log "Container status:"
infisical_run docker compose ps

# 7. Show recent logs
log "Recent logs:"
infisical_run docker compose logs --tail=20 postbox

log "✅ Deployment successful!"
log "Public URL: $(grep POSTBOX_PUBLIC_URL .env | cut -d= -f2 || echo 'not configured')"
log "To rollback: git reset --hard <commit-hash> && ./scripts/deploy.sh"

exit 0
