# MineOpt Pro — Production Operations Runbook

Operational guide for deploying, securing, monitoring, backing up, upgrading, and verifying **MineOpt Pro** using the hardened Docker Compose production and operations overlays.

---

## 1. Architecture & Runtime Topology

- **Reverse Proxy / TLS Terminator** (host Nginx, Caddy, Traefik, or cloud load balancer): terminates HTTPS (TLS 1.2/1.3) and forwards traffic to the unprivileged `frontend` container (`127.0.0.1:3000 -> container:8080`). When running behind an outer reverse proxy, configure `set_real_ip_from <outer-proxy-ip>` and `real_ip_header X-Forwarded-For` inside the Nginx container (and preserve `X-Forwarded-Proto`) so client rate limiting does not collapse all traffic onto the Docker bridge gateway IP.
- **Frontend (`nginxinc/nginx-unprivileged:1.27-alpine`, port `8080`)**: serves static SPA bundles, applies strict security headers (`frame-src 'self' blob:` for deck previews), and overwrites `X-Forwarded-For` with `$remote_addr` before proxying `/api/` to `backend:8000`.
- **Backend (`python:3.12-slim`, non-root `appuser`, port `8000` internal only)**: `backend/docker-entrypoint.sh` injects URL-encoded `REDIS_PASSWORD` into `REDIS_URL` (when missing), executes `python -m app.cli migrate --with-lock` **once**, exports `RUN_MIGRATIONS_ON_STARTUP=false`, and `exec`s the Uvicorn command (`--workers 4`).
- **PostgreSQL 16 + PostGIS 3.4 & Redis 7**: internal Docker network only (`ports: !reset []` clears base Compose port mappings in production).

### Outer TLS Proxy Example (Nginx)

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name mineopt.example.com;

    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers on;
    add_header Strict-Transport-Security "max-age=63072000; includeSubDomains; preload" always;

    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
    }
}
```

Inside the frontend Nginx layer behind an outer proxy, configure:

```nginx
set_real_ip_from 10.0.0.0/8;   # Replace with exact outer proxy IP/CIDR
real_ip_header X-Forwarded-For;
real_ip_recursive on;
```

---

## 2. Required Production Environment Variables

Copy `.env.example` to `.env` (never commit `.env`) and populate every required variable:

| Variable | Requirement | Notes |
| :--- | :--- | :--- |
| `POSTGRES_USER` | Optional (`mineopt`) | Database role |
| `POSTGRES_PASSWORD` | **Required** | High-entropy DB password (prefer URL-safe `[A-Za-z0-9_-]`; avoid unescaped `@`, `:`, `/`, `?`, `#`, `%` if constructing raw connection strings) |
| `POSTGRES_DB` | Optional (`mineopt_pro`) | Database name |
| `REDIS_PASSWORD` | **Required in prod** | Automatically URL-encoded and injected into `REDIS_URL` by `docker-entrypoint.sh` |
| `SECRET_KEY` | **Required** | >=32 chars, >=12 unique chars, Shannon entropy >=3.0 bits/char (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `CORS_ORIGINS` | **Required in prod** | Exact comma-separated HTTPS origins (e.g., `https://mineopt.example.com`) |
| `TRUSTED_PROXY_IPS` | **Required in prod** | Exact reverse-proxy IP or tight CIDR (avoid blanket RFC1918 ranges) |
| `COOKIE_SECURE` | Locked `"true"` in prod overlay | Enables `Secure` refresh cookies and `Strict-Transport-Security` |
| `METRICS_SCRAPE_TOKEN` | Recommended | Protects `/health/metrics` (`X-Metrics-Token` or Bearer token) |
| `RUN_MIGRATIONS_ON_STARTUP` | Optional (`true`) | Set `false` when running migrations as a separate pre-deploy job |

---

## 3. Deploying with the Production & Ops Overlays

Always pass both base and production Compose files in production:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

To enable Prometheus scraping and alerting rules (`docs/monitoring/prometheus.yml` + `docs/monitoring/alerts.yml`):

```bash
: "${METRICS_SCRAPE_TOKEN:?Set METRICS_SCRAPE_TOKEN before creating secret file}"
mkdir -p secrets
printf '%s' "$METRICS_SCRAPE_TOKEN" > secrets/mineopt_metrics_token
# prom/prometheus runs as nobody (UID/GID 65534); pre-create and grant read access before `up`.
chown 65534:65534 secrets/mineopt_metrics_token
chmod 400 secrets/mineopt_metrics_token
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.ops.yml --profile ops up -d prometheus
```

*(Alternatively, run `chmod 700 secrets && chmod 644 secrets/mineopt_metrics_token` if not using `chown`. Prometheus listens strictly on `127.0.0.1:9090` with localhost-only `--web.enable-lifecycle`.)*

Verify backend readiness without exposing port `8000` externally:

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

## 4. Recovery Objectives (RPO / RTO) & Backup Verification

| Tier | Target RPO | Target RTO | Mechanism |
| :--- | :--- | :--- | :--- |
| Standard (single-host Compose) | `<= 24 hours` | `<= 30 minutes` | Daily cron running `scripts/backup_and_verify.sh` with off-host copy of `backups/` |
| Production HA (managed PostgreSQL) | `<= 1 hour` (or `<= 5 minutes` with PITR/WAL) | `<= 15 minutes` | Continuous WAL archiving + scheduled `scripts/backup_and_verify.sh` verification drills |

### Automated Backup & Non-Destructive Restore Drill

Use [`scripts/backup_and_verify.sh`](../scripts/backup_and_verify.sh) (pure Unix LF) to capture PostgreSQL via `pg_dump -Fc` + `raster_storage`, verify SHA-256 checksums, run a `pg_restore` drill into an ephemeral scratch database (`mineopt_restore_verify_<ts>_<pid>`), assert table count > 0 and valid `alembic_version`, clean up automatically via `trap`, and prune expired backups:

```bash
BACKUP_DIR=/var/backups/mineopt RETENTION_DAYS=30 ./scripts/backup_and_verify.sh
```

For containerized ad-hoc dumps without shell scripts on the host:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.ops.yml \
  --profile backup run --rm backup-runner
```

### Manual Disaster Recovery Restore

```bash
sha256sum -c "${BACKUP_FILE}.sha256"
docker compose -f docker-compose.yml -f docker-compose.prod.yml stop backend
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  pg_restore -U "${POSTGRES_USER:-mineopt}" -d "${POSTGRES_DB:-mineopt_pro}" --no-owner --no-acl --clean --if-exists < "$BACKUP_FILE"
docker compose -f docker-compose.yml -f docker-compose.prod.yml start backend
```

---

## 5. Strict Migration Preflight & Single Opt-In Policy

Alembic migrations (`a7b1c2d3e4f5`, `b8c2d3e4f5a6`, `k7f1a2b3c4d5`) **fail closed** instead of silently nulling or deleting orphaned/duplicate rows. A single environment variable controls destructive remediation: `MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true` (legacy aliases are intentionally unsupported).

- If `alembic upgrade head` aborts citing orphaned `demand_schedules`, `demand_fulfillments`, duplicate `horizon_targets`, inverted `leave_maintenance_windows`, or duplicate `shift_assignments`:
  1. Take a verified backup via `./scripts/backup_and_verify.sh` first.
  2. Inspect and reconcile the reported sample IDs manually in SQL (preferred).
  3. Only when automatic cleanup/quarantine is explicitly approved, run one locked migration with:
     ```bash
     MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true docker compose -f docker-compose.yml -f docker-compose.prod.yml \
       run --rm --no-deps -e RUN_MIGRATIONS_ON_STARTUP=false backend python -m app.cli migrate --with-lock
     ```
  4. Never leave `MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true` permanently enabled in `.env`.
- Downgrading revision `k7f1a2b3c4d5` fails closed if duplicate `(period_id, personnel_id)` rows exist across multiple schedule versions; deduplicate before downgrading.

---

## 6. Secret & Redis Password Rotation

- **`REDIS_PASSWORD`**: update `.env`, restart `redis` and `backend` together (`docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d redis backend`), and verify `/health/ready` reports `"redis": "ok"`.
- **`SECRET_KEY`**: rotate across all backend workers simultaneously; all existing JWTs are invalidated immediately and users must sign in again.
- **`METRICS_SCRAPE_TOKEN`**: update `.env` and `secrets/mineopt_metrics_token` together (reapplying `chown 65534:65534` and `chmod 400` on the replacement file), restart `backend`, and restart `prometheus` (single-file bind mounts retain the old inode across atomic renames).

---

## 7. Dependency Security Advisory Note (Pillow / `CVE-2026-137940`)

- `backend/requirements.lock` currently pins **`pillow==13.0.0`**, which falls in the affected range (`< 13.1.0`) for **`CVE-2026-137940`** (CVSS 5.7 Medium, `ImageMath` `DIV_I`/`MOD_I` signed 32-bit overflow `INT32_MIN / -1` -> `SIGFPE` DoS, fixed in Pillow **`13.1.0`**).
- MineOpt Pro is **not exposed in practice** because `ImageMath` is never imported or called anywhere in `backend/app` (enforced by `backend/tests/test_wave6_reaudit_security_deps_obs.py`).
- Operators should still bump to **`pillow>=13.1.0`** once available in their mirror/release cycle, run `pip-audit` against `backend/requirements.lock` during release qualification, and restrict raster uploads to authenticated site-scoped planners/admins.

---

## 8. Release Verification & Signed Tag Policy

`.github/workflows/release.yml` binds every release's `provenance.json` to the exact `ci.yml` `run_id`, `run_attempt`, `event`, and job IDs (`backend`, `postgres-migrations`, `container-smoke`, `frontend`) verified against commit check-runs, then produces an OIDC attestation via `actions/attest-build-provenance`.

To require GPG/SSH-signed release tags before publishing a GitHub Release, set the repository variable:

```text
REQUIRE_SIGNED_TAGS=true
```
