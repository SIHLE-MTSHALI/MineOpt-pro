#!/usr/bin/env bash
set -euo pipefail

# MineOpt Pro — Automated Backup & Non-Destructive Restore Verification Drill
# Usage:
#   BACKUP_DIR=/var/backups/mineopt ./scripts/backup_and_verify.sh
# Optional env overrides:
#   COMPOSE_FILES="-f docker-compose.yml -f docker-compose.prod.yml"
#   POSTGRES_USER=mineopt
#   POSTGRES_DB=mineopt_pro
#   RASTER_VOLUME=mineopt-pro_raster_storage
#   ALPINE_IMAGE=alpine:3.20   # Pin by digest for air-gapped environments
#   RETENTION_DAYS=30
#   VERIFY_RESTORE=true

COMPOSE_FILES="${COMPOSE_FILES:--f docker-compose.yml -f docker-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
POSTGRES_USER="${POSTGRES_USER:-mineopt}"
POSTGRES_DB="${POSTGRES_DB:-mineopt_pro}"
RASTER_VOLUME="${RASTER_VOLUME:-mineopt-pro_raster_storage}"
ALPINE_IMAGE="${ALPINE_IMAGE:-alpine:3.20}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
VERIFY_RESTORE="${VERIFY_RESTORE:-true}"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
SCRATCH_DB="mineopt_restore_verify_${TIMESTAMP//[^0-9]/}_$$"
DUMP_FILE="${BACKUP_DIR}/mineopt_${TIMESTAMP}_$$.dump"
DUMP_TMP="${DUMP_FILE}.tmp"
RASTER_ARCHIVE="${BACKUP_DIR}/mineopt_rasters_${TIMESTAMP}_$$.tar.gz"
RASTER_TMP="${RASTER_ARCHIVE}.tmp"
VERIFIED=0

mkdir -p "${BACKUP_DIR}"
BACKUP_ABS="$(cd "${BACKUP_DIR}" && pwd)"

read -r -a COMPOSE_ARGS <<< "${COMPOSE_FILES}"

cleanup() {
  if [[ "${VERIFY_RESTORE}" == "true" ]]; then
    docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
      psql -U "${POSTGRES_USER}" -d postgres -v ON_ERROR_STOP=0 \
      -c "DROP DATABASE IF EXISTS \"${SCRATCH_DB}\";" >/dev/null 2>&1 || true
  fi
  if [[ "${VERIFIED}" -ne 1 ]]; then
    rm -f "${DUMP_TMP}" "${DUMP_TMP}.sha256" "${RASTER_TMP}" "${RASTER_TMP}.sha256" \
      "${DUMP_FILE}" "${DUMP_FILE}.sha256" "${RASTER_ARCHIVE}" "${RASTER_ARCHIVE}.sha256"
  fi
}
trap cleanup EXIT

echo "[backup] Dumping PostgreSQL database '${POSTGRES_DB}' -> ${DUMP_FILE}"
docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
  pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc --no-owner --no-acl \
  > "${DUMP_TMP}"
DUMP_HASH="$(sha256sum "${DUMP_TMP}" | awk '{print $1}')"
printf '%s  %s\n' "${DUMP_HASH}" "${DUMP_FILE}" > "${DUMP_TMP}.sha256"

if docker volume inspect "${RASTER_VOLUME}" >/dev/null 2>&1; then
  echo "[backup] Archiving raster volume '${RASTER_VOLUME}' -> ${RASTER_ARCHIVE}"
  docker run --rm \
    -v "${RASTER_VOLUME}:/data:ro" \
    -v "${BACKUP_ABS}:/backup" \
    "${ALPINE_IMAGE}" \
    tar -czf "/backup/$(basename "${RASTER_TMP}")" -C /data .
  RASTER_HASH="$(sha256sum "${RASTER_TMP}" | awk '{print $1}')"
  printf '%s  %s\n' "${RASTER_HASH}" "${RASTER_ARCHIVE}" > "${RASTER_TMP}.sha256"
else
  echo "[backup] Raster volume '${RASTER_VOLUME}' not found; skipping raster archive."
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
sha256sum -c "${DUMP_FILE}.sha256"
if [[ -f "${RASTER_TMP}" ]]; then
  mv "${RASTER_TMP}" "${RASTER_ARCHIVE}"
  mv "${RASTER_TMP}.sha256" "${RASTER_ARCHIVE}.sha256"
  sha256sum -c "${RASTER_ARCHIVE}.sha256"
fi
VERIFIED=1

if [[ "${RETENTION_DAYS}" =~ ^[0-9]+$ && "${RETENTION_DAYS}" -gt 0 ]]; then
  echo "[prune] Removing backup artifacts older than ${RETENTION_DAYS} days"
  find "${BACKUP_DIR}" -maxdepth 1 -type f \( -name "mineopt_*.dump*" -o -name "mineopt_rasters_*.tar.gz*" \) \
    -mtime "+${RETENTION_DAYS}" -delete
fi

echo "[done] Backup and verification complete: ${DUMP_FILE}"
