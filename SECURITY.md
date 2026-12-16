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

1. **Set Strong Secrets**: Always set `ENVIRONMENT=production` and a cryptographically random `SECRET_KEY` (at least 32 characters). Never use default fallback strings from `.env.example` or `docker-compose.yml`.
2. **Replace Demo Passwords**: Override `MINEOPT_DEMO_PASSWORD` before running any dataset seed script, or create production accounts strictly via `python -m app.cli create-admin`.
3. **Restrict CORS**: Set `CORS_ORIGINS` to your exact HTTPS origin(s).
4. **TLS & Database**: Terminate HTTPS in front of Nginx/Uvicorn and use PostgreSQL with encrypted credentials rather than local SQLite files.
5. **Engineering Outputs**: All technical reserves, blast vibration (PPV), pit slope geometry, and financial valuation reports require independent Competent Person / Registered Engineer verification prior to statutory release.
