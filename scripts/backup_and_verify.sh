#!/usr/bin/env bash
set -euo pipefail
umask 077

# MineOpt Pro — Automated Backup & Non-Destructive Restore Verification Drill
# Usage:
#   BACKUP_DIR=/var/backups/mineopt ./scripts/backup_and_verify.sh
# Optional env overrides:
#   COMPOSE_FILES="-f docker-compose.yml -f docker-compose.prod.yml"
#   COMPOSE_PROJECT_NAME=mineopt-pro
#   POSTGRES_USER=mineopt
#   POSTGRES_DB=mineopt_pro
#   RASTER_VOLUME=<project>_raster_storage
#   ALPINE_IMAGE=alpine:3.21   # Pin by digest for air-gapped environments
#   RETENTION_DAYS=30
#   VERIFY_RESTORE=true
#   ALLOW_MISSING_RASTER_VOLUME=false
#   ALLOW_IN_REPO_BACKUP=false
#   METRICS_TEXTFILE_DIR=/var/lib/node_exporter/textfile_collector

resolve_physical_path() {
  local target="$1"
  if command -v realpath >/dev/null 2>&1; then
    realpath -m "${target}"
    return 0
  fi
  local cur="${target}"
  local tail=""
  while [[ ! -e "${cur}" ]]; do
    local base
    base="$(basename "${cur}")"
    if [[ -n "${tail}" ]]; then
      tail="${base}/${tail}"
    else
      tail="${base}"
    fi
    local parent
    parent="$(dirname "${cur}")"
    if [[ "${parent}" == "${cur}" ]]; then
      break
    fi
    cur="${parent}"
  done
  local base_phys
  base_phys="$(cd "${cur}" && pwd -P)"
  if [[ -n "${tail}" ]]; then
    printf '%s/%s\n' "${base_phys%/}" "${tail}"
  else
    printf '%s\n' "${base_phys}"
  fi
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd -P)"

COMPOSE_FILES="${COMPOSE_FILES:--f docker-compose.yml -f docker-compose.prod.yml}"
COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-mineopt-pro}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/mineopt}"
POSTGRES_USER="${POSTGRES_USER:-mineopt}"
POSTGRES_DB="${POSTGRES_DB:-mineopt_pro}"
RASTER_VOLUME="${RASTER_VOLUME:-${COMPOSE_PROJECT_NAME}_raster_storage}"
ALPINE_IMAGE="${ALPINE_IMAGE:-alpine:3.21}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
VERIFY_RESTORE="${VERIFY_RESTORE:-true}"
ALLOW_MISSING_RASTER_VOLUME="${ALLOW_MISSING_RASTER_VOLUME:-false}"
ALLOW_IN_REPO_BACKUP="${ALLOW_IN_REPO_BACKUP:-false}"
METRICS_TEXTFILE_DIR="${METRICS_TEXTFILE_DIR:-/var/lib/node_exporter/textfile_collector}"

# DEP-9-03: Validate canonical physical BACKUP_DIR BEFORE mkdir/chmod so repo dirs are never mutated.
BACKUP_CANON="$(resolve_physical_path "${BACKUP_DIR}")"
if [[ "${ALLOW_IN_REPO_BACKUP}" != "true" ]]; then
  case "${BACKUP_CANON%/}/" in
    "${REPO_ROOT%/}/"*)
      echo "[backup] ERROR: BACKUP_DIR ('${BACKUP_CANON}') is inside repository checkout '${REPO_ROOT}'." >&2
      echo "[backup] Set BACKUP_DIR outside the repo (default: /var/backups/mineopt) or set ALLOW_IN_REPO_BACKUP=true." >&2
      exit 1
      ;;
  esac
fi

mkdir -p "${BACKUP_CANON}"
chmod 700 "${BACKUP_CANON}"
BACKUP_ABS="$(cd "${BACKUP_CANON}" && pwd -P)"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
SCRATCH_DB="mineopt_restore_verify_${TIMESTAMP//[^0-9]/}_$$"
DUMP_FILE="${BACKUP_ABS}/mineopt_${TIMESTAMP}_$$.dump"
DUMP_TMP="${DUMP_FILE}.tmp"
RASTER_ARCHIVE="${BACKUP_ABS}/mineopt_rasters_${TIMESTAMP}_$$.tar.gz"
RASTER_TMP="${RASTER_ARCHIVE}.tmp"
VERIFIED=0

write_backup_metrics() {
  local exit_code="$1"
  local now_ts
  now_ts="$(date +%s)"
  if [[ -n "${METRICS_TEXTFILE_DIR}" && -d "${METRICS_TEXTFILE_DIR}" && -w "${METRICS_TEXTFILE_DIR}" ]]; then
    local prom_tmp="${METRICS_TEXTFILE_DIR}/.mineopt_backup.prom.tmp.$$"
    local prom_out="${METRICS_TEXTFILE_DIR}/mineopt_backup.prom"
    local prev_ts=""
    if [[ "${exit_code}" -ne 0 && -f "${prom_out}" ]]; then
      prev_ts="$(grep -E '^backup_last_success_timestamp_seconds\{service="mineopt"\} ' "${prom_out}" | tail -n1 | awk '{print $2}' || true)"
    fi
    {
      echo "# HELP backup_last_exit_code Exit code of the latest MineOpt Pro backup run (0 = success)."
      echo "# TYPE backup_last_exit_code gauge"
      echo "backup_last_exit_code{service=\"mineopt\"} ${exit_code}"
      if [[ "${exit_code}" -eq 0 ]]; then
        echo "# HELP backup_last_success_timestamp_seconds Unix timestamp of the latest verified MineOpt Pro backup."
        echo "# TYPE backup_last_success_timestamp_seconds gauge"
        echo "backup_last_success_timestamp_seconds{service=\"mineopt\"} ${now_ts}"
      elif [[ -n "${prev_ts}" ]]; then
        echo "# HELP backup_last_success_timestamp_seconds Unix timestamp of the latest verified MineOpt Pro backup."
        echo "# TYPE backup_last_success_timestamp_seconds gauge"
        echo "backup_last_success_timestamp_seconds{service=\"mineopt\"} ${prev_ts}"
      fi
    } > "${prom_tmp}"
    chmod 644 "${prom_tmp}"
    mv "${prom_tmp}" "${prom_out}"
  fi
}

read -r -a COMPOSE_ARGS <<< "${COMPOSE_FILES}"

cleanup() {
  local rc=$?
  if [[ "${VERIFY_RESTORE}" == "true" ]]; then
    docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
      psql -U "${POSTGRES_USER}" -d postgres -v ON_ERROR_STOP=0 \
      -c "DROP DATABASE IF EXISTS \"${SCRATCH_DB}\" WITH (FORCE);" >/dev/null 2>&1 || true
  fi
  if [[ "${VERIFIED}" -ne 1 ]]; then
    if [[ "${rc}" -eq 0 ]]; then
      rc=1
    fi
    rm -f "${DUMP_TMP}" "${DUMP_TMP}.sha256" "${RASTER_TMP}" "${RASTER_TMP}.sha256" \
      "${DUMP_FILE}" "${DUMP_FILE}.sha256" "${RASTER_ARCHIVE}" "${RASTER_ARCHIVE}.sha256"
    write_backup_metrics "${rc}"
  fi
}
trap cleanup EXIT

echo "[backup] Dumping PostgreSQL database '${POSTGRES_DB}' -> ${DUMP_FILE}"
docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
  pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc --no-owner --no-acl \
  > "${DUMP_TMP}"
DUMP_HASH="$(sha256sum "${DUMP_TMP}" | awk '{print $1}')"
printf '%s  %s\n' "${DUMP_HASH}" "$(basename "${DUMP_FILE}")" > "${DUMP_TMP}.sha256"
chmod 600 "${DUMP_TMP}" "${DUMP_TMP}.sha256"

# DEP-9-05: Refuse to mark backup VERIFIED if the raster volume is missing unless explicitly allowed.
if docker volume inspect "${RASTER_VOLUME}" >/dev/null 2>&1; then
  echo "[backup] Archiving raster volume '${RASTER_VOLUME}' -> ${RASTER_ARCHIVE}"
  docker run --rm \
    -v "${RASTER_VOLUME}:/data:ro" \
    -v "${BACKUP_ABS}:/backup" \
    "${ALPINE_IMAGE}" \
    sh -c 'umask 077 && tar -czf "/backup/$1" -C /data .' _ "$(basename "${RASTER_TMP}")"
  echo "[verify] Verifying raster archive integrity via tar -tzf"
  tar -tzf "${RASTER_TMP}" >/dev/null
  RASTER_HASH="$(sha256sum "${RASTER_TMP}" | awk '{print $1}')"
  printf '%s  %s\n' "${RASTER_HASH}" "$(basename "${RASTER_ARCHIVE}")" > "${RASTER_TMP}.sha256"
  chmod 600 "${RASTER_TMP}" "${RASTER_TMP}.sha256"
elif [[ "${ALLOW_MISSING_RASTER_VOLUME}" == "true" ]]; then
  echo "[backup] WARNING: Raster volume '${RASTER_VOLUME}' not found; continuing due to ALLOW_MISSING_RASTER_VOLUME=true." >&2
else
  echo "[backup] ERROR: Raster volume '${RASTER_VOLUME}' not found. Refusing to mark backup VERIFIED." >&2
  echo "[backup] Verify COMPOSE_PROJECT_NAME/RASTER_VOLUME or set ALLOW_MISSING_RASTER_VOLUME=true for DB-only runs." >&2
  exit 1
fi

if [[ "${VERIFY_RESTORE}" == "true" ]]; then
  echo "[verify] Performing non-destructive restore drill into '${SCRATCH_DB}'"
  docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
    psql -U "${POSTGRES_USER}" -d postgres -v ON_ERROR_STOP=1 \
    -c "CREATE DATABASE \"${SCRATCH_DB}\";" >/dev/null

  docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
    pg_restore -U "${POSTGRES_USER}" -d "${SCRATCH_DB}" --no-owner --no-acl --exit-on-error \
    < "${DUMP_TMP}"

  TABLE_COUNT="$(docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
    psql -U "${POSTGRES_USER}" -d "${SCRATCH_DB}" -tAc \
    "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public';" | tr -d '[:space:]')"
  ALEMBIC_REV="$(docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
    psql -U "${POSTGRES_USER}" -d "${SCRATCH_DB}" -tAc \
    "SELECT version_num FROM alembic_version LIMIT 1;" | tr -d '[:space:]')"

  if [[ ! "${TABLE_COUNT}" =~ ^[0-9]+$ || "${TABLE_COUNT}" -le 0 ]]; then
    echo "[verify] ERROR: restored database has invalid/empty table count ('${TABLE_COUNT}')" >&2
    exit 1
  fi
  if [[ -z "${ALEMBIC_REV}" ]]; then
    echo "[verify] ERROR: restored database is missing alembic_version revision" >&2
    exit 1
  fi
  echo "[verify] Restore drill OK: tables=${TABLE_COUNT}, alembic_version=${ALEMBIC_REV}"
fi

echo "[commit] Promoting verified backup artifacts atomically"
mv "${DUMP_TMP}" "${DUMP_FILE}"
mv "${DUMP_TMP}.sha256" "${DUMP_FILE}.sha256"
chmod 600 "${DUMP_FILE}" "${DUMP_FILE}.sha256"
(cd "${BACKUP_ABS}" && sha256sum -c "$(basename "${DUMP_FILE}.sha256")")
if [[ -f "${RASTER_TMP}" ]]; then
  mv "${RASTER_TMP}" "${RASTER_ARCHIVE}"
  mv "${RASTER_TMP}.sha256" "${RASTER_ARCHIVE}.sha256"
  chmod 600 "${RASTER_ARCHIVE}" "${RASTER_ARCHIVE}.sha256"
  (cd "${BACKUP_ABS}" && sha256sum -c "$(basename "${RASTER_ARCHIVE}.sha256")")
fi
VERIFIED=1
write_backup_metrics 0

if [[ "${RETENTION_DAYS}" =~ ^[0-9]+$ && "${RETENTION_DAYS}" -gt 0 ]]; then
  echo "[prune] Removing backup artifacts older than ${RETENTION_DAYS} days"
  find "${BACKUP_ABS}" -maxdepth 1 -type f \( -name "mineopt_*.dump*" -o -name "mineopt_rasters_*.tar.gz*" \) \
    -mtime "+${RETENTION_DAYS}" -delete
fi

echo "[done] Backup and verification complete: ${DUMP_FILE}"
