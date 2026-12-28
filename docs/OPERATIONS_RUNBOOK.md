# MineOpt Pro — Production Operations Runbook

Operational guide for deploying, securing, backing up, upgrading, and monitoring **MineOpt Pro** using the hardened Docker Compose production overlay.

---

## 1. Architecture & Runtime Topology

- **Reverse Proxy / TLS Terminator** (host Nginx, Caddy, Traefik, or cloud load balancer): terminates HTTPS (TLS 1.2/1.3) and forwards traffic to the unprivileged `frontend` container (`127.0.0.1:3000 -> container:8080`). When running behind an outer reverse proxy, configure `set_real_ip_from <outer-proxy-ip>` and `real_ip_header X-Forwarded-For` inside the Nginx container (and preserve `X-Forwarded-Proto`) so client rate limiting does not collapse all traffic onto the Docker bridge gateway IP.
- **Frontend (`nginxinc/nginx-unprivileged:1.27-alpine`, port `8080`)**: serves static SPA bundles, applies strict security headers (`frame-src 'self' blob:` for deck previews), and overwrites `X-Forwarded-For` with `$remote_addr` before proxying `/api/` to `backend:8000`.
- **Backend (`python:3.12-slim`, non-root `appuser`, port `8000` internal only)**: `backend/docker-entrypoint.sh` injects URL-encoded `REDIS_PASSWORD` into `REDIS_URL` (when missing), executes `python -m app.cli migrate --with-lock` **once**, exports `RUN_MIGRATIONS_ON_STARTUP=false`, and `exec`s the Uvicorn command (`--workers 4`).
- **PostgreSQL 16 + PostGIS 3.4 & Redis 7**: internal Docker network only (`ports: !reset []` clears base Compose port mappings in production).

---

## 2. Required Production Environment Variables

Copy `.env.example` to `.env` (never commit `.env`) and populate every required variable:

| Variable | Requirement | Notes |
| :--- | :--- | :--- |
| `POSTGRES_USER` | Optional (`mineopt`) | Database role |
| `POSTGRES_PASSWORD` | **Required** | High-entropy DB password |
| `POSTGRES_DB` | Optional (`mineopt_pro`) | Database name |
| `REDIS_PASSWORD` | **Required in prod** | Automatically injected into `REDIS_URL` by `docker-entrypoint.sh` |
| `SECRET_KEY` | **Required** | >=32 chars, >=12 unique chars, Shannon entropy >=3.0 bits/char (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `CORS_ORIGINS` | **Required in prod** | Exact comma-separated HTTPS origins (e.g., `https://mineopt.example.com`) |
| `TRUSTED_PROXY_IPS` | **Required in prod** | Exact reverse-proxy IP or tight CIDR (avoid blanket RFC1918 ranges) |
| `COOKIE_SECURE` | Locked `"true"` in prod overlay | Enables `Secure` refresh cookies and `Strict-Transport-Security` |
| `METRICS_SCRAPE_TOKEN` | Recommended | Protects `/health/metrics` (`X-Metrics-Token` or Bearer token) |
| `RUN_MIGRATIONS_ON_STARTUP` | Optional (`true`) | Set `false` when running migrations as a separate pre-deploy job |

---

## 3. Deploying with the Production Overlay

Always pass both Compose files in production:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Verify readiness without exposing port `8000` externally:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend \
  python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health/ready').read().decode())"
```

Create the initial admin account:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backend \
  python -m app.cli create-admin --username admin --password "ReplaceWithStrongPassword!"
```

---

## 4. Database Backup & Restore (`pg_dump` / `pg_restore`)

### Automated Backup

```bash
BACKUP_FILE="mineopt_$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  pg_dump -U "${POSTGRES_USER:-mineopt}" -d "${POSTGRES_DB:-mineopt_pro}" -Fc > "$BACKUP_FILE"
sha256sum "$BACKUP_FILE" > "${BACKUP_FILE}.sha256"
```

Also back up the `raster_storage` Docker volume (orthophotos and uploaded rasters) alongside database dumps.

### Restore Drill

```bash
sha256sum -c "${BACKUP_FILE}.sha256"
docker compose -f docker-compose.yml -f docker-compose.prod.yml stop backend
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  pg_restore -U "${POSTGRES_USER:-mineopt}" -d "${POSTGRES_DB:-mineopt_pro}" --clean --if-exists < "$BACKUP_FILE"
docker compose -f docker-compose.yml -f docker-compose.prod.yml start backend
```

Test restores regularly against an isolated staging database before relying on backups for disaster recovery.

---

## 5. Strict Migration Preflight & Remediation

Starting in `v2.49.0`, Alembic migrations (`a7b1c2d3e4f5`, `b8c2d3e4f5a6`) **fail closed** instead of silently nulling or deleting orphaned/duplicate rows:

- If `alembic upgrade head` aborts citing orphaned `demand_schedules`, `demand_fulfillments`, duplicate `horizon_targets`, inverted `leave_maintenance_windows`, or duplicate `shift_assignments`:
  1. Take a `pg_dump` backup first.
  2. Inspect and reconcile the reported sample IDs manually in SQL (preferred).
  3. Only when automatic cleanup/quarantine is explicitly approved, run one locked migration with:
     ```bash
     MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true docker compose -f docker-compose.yml -f docker-compose.prod.yml \
       run --rm --no-deps -e RUN_MIGRATIONS_ON_STARTUP=false backend python -m app.cli migrate --with-lock
     ```
  4. Never leave `MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true` permanently enabled in `.env`.
- Downgrading revision `a7b1c2d3e4f5` when `schedule_run_requests` contains NULL horizon bounds also fails closed unless `MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true` is set (and offline `--sql` mode skips row inspection cleanly).

---

## 6. Secret & Redis Password Rotation

- **`REDIS_PASSWORD`**: update `.env`, restart `redis` and `backend` together (`docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d redis backend`), and verify `/health/ready` reports `"redis": "ok"`.
- **`SECRET_KEY`**: rotate across all backend workers simultaneously; all existing JWTs are invalidated immediately and users must sign in again.

---

## 7. Release Verification & Signed Tag Policy

`.github/workflows/release.yml` binds every release's `provenance.json` to the exact `ci.yml` `run_id`, `run_attempt`, `event`, and job IDs (`backend`, `postgres-migrations`, `frontend`) verified against commit check-runs, then produces an OIDC attestation via `actions/attest-build-provenance`.

To require GPG/SSH-signed release tags before publishing a GitHub Release, set the repository variable:

```text
REQUIRE_SIGNED_TAGS=true
```
