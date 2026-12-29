#!/usr/bin/env bash
# ==============================================================================
# VereinsDraht - Production Self-Hosting Update & Rollback Script
#
# Performs a safe, backup-first production upgrade:
#   1. Verify .env exists
#   2. Dump PostgreSQL via pg_dump inside the running postgres container
#   3. Pull pinned base images & rebuild companion-backend
#   4. Run Alembic database migrations
#   5. Recreate/start services and print health summary
#
# Supports both `docker compose` and rootless `podman compose` (or COMPOSE_CMD).
# ==============================================================================

set -euo pipefail

CALLER_PWD="$(pwd)"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

DRY_RUN=false
COMPOSE_FILE="docker-compose.yml"
VERSION_ARG=""
ROLLBACK_FILE=""

usage() {
  cat <<'EOF'
Usage: scripts/update.sh [OPTIONS]

Options:
  --dry-run                Print every planned step without modifying state
  --version <ver>          Version label for pre-migration backup filename
                           (defaults to APP_VERSION in .env, or 0.1.0)
  --rollback <backup.sql>  Validate backup file, restore into postgres via psql,
                           and restart companion-backend
  --compose-file <path>    Compose file path (default: docker-compose.yml)
  -h, --help               Show this help message
EOF
}

log() {
  printf '[update] %s\n' "$*"
}

err() {
  printf '[update] ERROR: %s\n' "$*" >&2
}

# Read a simple KEY=VALUE entry from .env without executing shell code.
read_dotenv_var() {
  local key="$1"
  local default_val="${2:-}"
  local env_file="${REPO_ROOT}/.env"

  if [[ ! -f "${env_file}" ]]; then
    printf '%s' "${default_val}"
    return 0
  fi

  local line val=""
  while IFS= read -r line || [[ -n "${line}" ]]; do
    line="${line%$'\r'}"
    [[ -z "${line}" || "${line}" =~ ^[[:space:]]*# ]] && continue
    if [[ "${line}" =~ ^[[:space:]]*${key}[[:space:]]*=(.*)$ ]]; then
      val="${BASH_REMATCH[1]}"
      # Trim leading/trailing whitespace and matching outer quotes
      val="${val#"${val%%[![:space:]]*}"}"
      val="${val%"${val##*[![:space:]]}"}"
      if [[ "${#val}" -ge 2 ]]; then
        if [[ "${val:0:1}" == '"' && "${val: -1}" == '"' ]]; then
          val="${val:1:${#val}-2}"
        elif [[ "${val:0:1}" == "'" && "${val: -1}" == "'" ]]; then
          val="${val:1:${#val}-2}"
        fi
      fi
    fi
  done < "${env_file}"

  if [[ -n "${val}" ]]; then
    printf '%s' "${val}"
  else
    printf '%s' "${default_val}"
  fi
}

sanitize_version() {
  local raw="$1"
  local cleaned
  cleaned="$(printf '%s' "${raw}" | sed -E 's/[^A-Za-z0-9._-]+/_/g; s/^[._-]+//; s/[._-]+$//')"
  if [[ -z "${cleaned}" ]]; then
    cleaned="unknown"
  fi
  printf '%s' "${cleaned}"
}

detect_compose_cmd() {
  if [[ -n "${COMPOSE_CMD:-}" ]]; then
    read -r -a COMPOSE_ARR <<< "${COMPOSE_CMD}"
    return 0
  fi

  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    COMPOSE_ARR=(docker compose)
    return 0
  fi

  if command -v podman >/dev/null 2>&1 && podman compose version >/dev/null 2>&1; then
    COMPOSE_ARR=(podman compose)
    return 0
  fi

  if [[ "${DRY_RUN}" == "true" ]]; then
    # Allow --dry-run on hosts without an active container runtime (e.g. CI/sandbox)
    if command -v podman >/dev/null 2>&1; then
      COMPOSE_ARR=(podman compose)
    else
      COMPOSE_ARR=(docker compose)
    fi
    return 0
  fi

  err "Neither 'docker compose' nor 'podman compose' is available (override with COMPOSE_CMD)."
  exit 1
}

compose() {
  "${COMPOSE_ARR[@]}" -f "${COMPOSE_FILE}" "$@"
}

wait_for_postgres() {
  local pg_user="$1"
  local pg_db="$2"
  local attempt
  for attempt in $(seq 1 30); do
    if compose exec -T postgres pg_isready -U "${pg_user}" -d "${pg_db}" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  err "PostgreSQL did not become ready within 60 seconds."
  return 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    --version)
      [[ $# -lt 2 ]] && { err "--version requires an argument."; exit 1; }
      VERSION_ARG="$2"
      shift 2
      ;;
    --rollback)
      [[ $# -lt 2 ]] && { err "--rollback requires a backup SQL file path."; exit 1; }
      ROLLBACK_FILE="$2"
      shift 2
      ;;
    --compose-file)
      [[ $# -lt 2 ]] && { err "--compose-file requires a path."; exit 1; }
      COMPOSE_FILE="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      err "Unknown option: $1"
      usage >&2
      exit 1
      ;;
  esac
done

# Resolve relative --rollback path from caller's working directory before cd
if [[ -n "${ROLLBACK_FILE}" && "${ROLLBACK_FILE}" != /* ]]; then
  ROLLBACK_FILE="${CALLER_PWD}/${ROLLBACK_FILE}"
fi

cd "${REPO_ROOT}"

detect_compose_cmd

if [[ ! -f "${COMPOSE_FILE}" ]]; then
  err "Compose file not found: ${COMPOSE_FILE}"
  exit 1
fi

if [[ "${DRY_RUN}" != "true" && ! -f ".env" ]]; then
  err "Missing .env file in ${REPO_ROOT}. Copy .env.example to .env and configure secrets first."
  exit 1
fi

POSTGRES_USER="$(read_dotenv_var "POSTGRES_USER" "vereinsdraht")"
POSTGRES_DB="$(read_dotenv_var "POSTGRES_DB" "vereinsdraht")"
BACKUP_DIR="$(read_dotenv_var "BACKUP_DIR" "backups")"
if [[ "${BACKUP_DIR}" == "/app/backups" ]]; then
  # Map container backup mount path back to host ./backups directory
  BACKUP_DIR="backups"
fi

# ------------------------------------------------------------------------------
# Rollback Mode
# ------------------------------------------------------------------------------
if [[ -n "${ROLLBACK_FILE}" ]]; then
  if [[ ! -f "${ROLLBACK_FILE}" ]]; then
    err "Rollback backup file does not exist: ${ROLLBACK_FILE}"
    exit 1
  fi
  if [[ ! -s "${ROLLBACK_FILE}" ]]; then
    err "Rollback backup file is empty (0 bytes): ${ROLLBACK_FILE}"
    exit 1
  fi

  if [[ "${DRY_RUN}" == "true" ]]; then
    log "[dry-run] Compose command: ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE}"
    log "[dry-run] Step 1 (rollback): Validate non-empty backup file: ${ROLLBACK_FILE}"
    log "[dry-run] Step 2 (rollback): Restore into postgres via: ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE} exec -T postgres psql -v ON_ERROR_STOP=1 -U ${POSTGRES_USER} -d ${POSTGRES_DB} < ${ROLLBACK_FILE}"
    log "[dry-run] Step 3 (rollback): Restart backend via: ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE} restart companion-backend"
    exit 0
  fi

  log "Restoring PostgreSQL backup from ${ROLLBACK_FILE}..."
  wait_for_postgres "${POSTGRES_USER}" "${POSTGRES_DB}"
  compose exec -T postgres psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" < "${ROLLBACK_FILE}"
  log "Restarting companion-backend..."
  compose restart companion-backend
  log "Rollback complete. Current service status:"
  compose ps
  exit 0
fi

# ------------------------------------------------------------------------------
# Standard Update Flow
# ------------------------------------------------------------------------------
RAW_VERSION="${VERSION_ARG:-$(read_dotenv_var "APP_VERSION" "0.1.0")}"
SAFE_VERSION="$(sanitize_version "${RAW_VERSION}")"
UTC_TS="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="${BACKUP_DIR}/pre-migrate-${UTC_TS}-${SAFE_VERSION}.sql"

if [[ "${DRY_RUN}" == "true" ]]; then
  if [[ ! -f ".env" ]]; then
    log "[dry-run] Note: .env not found (required when running without --dry-run)."
  fi
  log "[dry-run] Compose command: ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE}"
  log "[dry-run] Step 1: Verify .env exists in ${REPO_ROOT}"
  log "[dry-run] Step 2: Create pre-migration backup at ${BACKUP_FILE} via: ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE} exec -T postgres pg_dump --clean --if-exists --no-owner --no-privileges -U ${POSTGRES_USER} -d ${POSTGRES_DB}"
  log "[dry-run] Step 3: Pull pinned images and rebuild backend: ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE} pull --ignore-buildable && ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE} build companion-backend"
  log "[dry-run] Step 4: Run Alembic migrations: ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE} run --rm companion-backend alembic -c alembic.ini upgrade head (or host fallback: backend/.venv/bin/python scripts/migrate.py --skip-backup if /app/alembic.ini is not yet in image)"
  log "[dry-run] Step 5: Start updated stack and check health: ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE} up -d --remove-orphans && ${COMPOSE_ARR[*]} -f ${COMPOSE_FILE} ps"
  exit 0
fi

# Step 2: Mandatory pre-migration backup inside running postgres container
mkdir -p "${BACKUP_DIR}"
log "Creating pre-migration PostgreSQL backup at ${BACKUP_FILE}..."
wait_for_postgres "${POSTGRES_USER}" "${POSTGRES_DB}"
if ! compose exec -T postgres pg_dump --clean --if-exists --no-owner --no-privileges -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" > "${BACKUP_FILE}"; then
  rm -f "${BACKUP_FILE}"
  err "pg_dump failed; aborting update before pulling or migrating."
  exit 1
fi
if [[ ! -s "${BACKUP_FILE}" ]]; then
  rm -f "${BACKUP_FILE}"
  err "Pre-migration backup file is 0 bytes (${BACKUP_FILE}); aborting update."
  exit 1
fi
log "Backup created successfully (${BACKUP_FILE})."

# Step 3: Pull pinned images & build updated backend container
log "Pulling pinned images and building companion-backend..."
compose pull --ignore-buildable
compose build companion-backend

# Step 4: Run Alembic database migrations
# Note: backend/Dockerfile currently copies only app/ into /app/app/.
# Once alembic.ini and alembic/ are included in the image, this runs directly
# inside the companion-backend container; otherwise it falls back to host venv.
log "Ensuring postgres is running before migrations..."
compose up -d postgres
wait_for_postgres "${POSTGRES_USER}" "${POSTGRES_DB}"

if compose run --rm --no-deps --entrypoint test companion-backend -f /app/alembic.ini >/dev/null 2>&1; then
  log "Running Alembic upgrade head inside companion-backend container..."
  compose run --rm companion-backend alembic -c alembic.ini upgrade head
elif [[ -x "backend/.venv/bin/python" && -f "scripts/migrate.py" ]]; then
  log "Container /app/alembic.ini not present; running scripts/migrate.py --skip-backup via host venv..."
  backend/.venv/bin/python scripts/migrate.py --skip-backup
else
  err "Cannot run Alembic migrations: /app/alembic.ini is missing in companion-backend image and backend/.venv/bin/python is unavailable."
  exit 1
fi

# Step 5: Start/recreate updated services and print health summary
log "Starting updated services..."
compose up -d --remove-orphans
log "Health summary:"
compose ps
