# Security Policy

## Reporting a Vulnerability

Please do **not** open a public GitHub issue for security vulnerabilities.

Instead, report vulnerabilities privately through **GitHub Security Advisories** (**Security -> Report a vulnerability** on this repository) and include:

- A clear description of the vulnerability and affected files/endpoints.
- Minimal reproduction steps or proof-of-concept request payload.
- Assessment of potential impact.

---

## Deployment Hardening Checklist

Before exposing **MineOpt Pro** outside localhost:

1. **Set Strong Secrets & Rotation Policy**: Always set `ENVIRONMENT=production` and a high-entropy `SECRET_KEY` (minimum 32 chars, 12+ unique chars, Shannon entropy >= 3.0 bits/char; e.g., `python -c "import secrets; print(secrets.token_urlsafe(48))"`). Never use placeholders from `.env.example` or `docker-compose.yml`. Rotating `SECRET_KEY` immediately invalidates all active JWTs and requires users to re-authenticate; in multi-worker development or production, every worker must share the same `SECRET_KEY` and `REDIS_URL` (or shared database) for consistent sessions and atomic rate limiting.
2. **Replace Demo Passwords**: Override `MINEOPT_DEMO_PASSWORD` before running any dataset seed script, or create production accounts strictly via `python -m app.cli create-admin`.
3. **Restrict CORS & Reverse Proxy Exposure**: Set `CORS_ORIGINS` to your exact HTTPS origin(s). Bind PostgreSQL, Redis, and the FastAPI backend to loopback (`127.0.0.1`) or an internal container network only (`docker-compose.prod.yml` clears base published ports via `ports: !reset []`) — never expose Uvicorn directly to the internet. Enable `TRUST_PROXY_HEADERS=true` only behind a reverse proxy listed precisely in `TRUSTED_PROXY_IPS`. The bundled Nginx edge container (`frontend/nginx.conf`, unprivileged port `8080`) overwrites `X-Forwarded-For` with `$remote_addr` to prevent header spoofing.
4. **Browser Session & Token Model**: Refresh tokens are delivered as `HttpOnly; SameSite=Lax; Path=/` cookies (`Secure` enabled by default in production; locked `COOKIE_SECURE=true` with `Strict-Transport-Security` in `docker-compose.prod.yml`) and short-lived access tokens are held in memory only (never stored in `localStorage`).
5. **TLS, Redis Auth, Database & Dependency Monitoring**: Terminate HTTPS in front of Nginx/Uvicorn, configure `REDIS_PASSWORD` (injected automatically into `REDIS_URL` by `backend/docker-entrypoint.sh`), and use PostgreSQL with encrypted credentials. Untrusted image uploads are restricted by magic bytes, dimensions, pixel cap (`50 MP`), and allowed Pillow modes (`ImageMath` is never used). Temporary CI advisory allowlist for Pillow `CVE-2026-137940` expires for review on **`2027-02-01`**.
6. **Release Provenance & Signed Tags**: `.github/workflows/release.yml` binds `provenance.json` to the exact `ci.yml` `run_id`, `run_attempt`, `event`, and job IDs verified against commit check-runs before generating OIDC attestations (`actions/attest-build-provenance`). Maintainers can enforce cryptographically signed release tags by setting repository variable `REQUIRE_SIGNED_TAGS=true`.
7. **Engineering Outputs**: All technical reserves, blast vibration (PPV), pit slope geometry, and financial valuation reports require independent Competent Person / Registered Engineer verification prior to statutory release.
