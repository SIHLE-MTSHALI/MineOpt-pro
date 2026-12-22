# MineOpt Pro — Engineering Change Log

Structured log of every versioned remediation and feature milestone, linking semantic versions, audit finding IDs, modified files, and verified test outcomes.

---

## v2.1.0 — 2026-12-22 — Stage P0: Security Containment, Non-Destructive Safety & Honest Reporting

- **Git Tag:** `v2.1.0`
- **Previous Revision:** `05791009` (`v2.0.0` baseline audited in `MineOpt-Pro-Deep-Audit-2026-12-22.md`)
- **Audit IDs Addressed:** `C-01`, `C-02`, `C-03`, `C-04`, `O-10`, `D-02`, `D-07`, `D-12`, `S-01`, `S-02`, `S-03`, `S-04`, `S-05`, `S-06`, `S-07`, `S-08`, `S-09`
- **Key Changes:**
  - Single-source version file (`VERSION` -> `backend/app/version.py`, `frontend/package.json`).
  - Admin router strictly gated on `require_role("admin")`; all 32 business routers gated on `[get_current_user, enforce_site_scope]`; site-filtered `/config/*` list routes and `/reporting/query`.
  - Least-privilege `/auth/register` (`viewer`), disabled by default in production (`ALLOW_PUBLIC_REGISTRATION=false`), sliding-window `AuthRateLimiter` (`429`).
  - Denylisted `dev-only-change-in-production` / `mineopt_secret` + 32-char minimum in production; removed `session_id` from login audit logs; hardened `docker-compose.yml`, `docker-compose.prod.yml`, `.env.example`, and `frontend/nginx.conf`.
  - Added `csv_safety.py`, 25 MB CSV upload caps, LandXML DOCTYPE/ENTITY rejection, generic parser error responses, random one-time demo passwords in seed scripts, and `Blob` URLs replacing `document.write()` in `AdminPanel` and `BudgetingPanel`.
  - Non-destructive CP-SAT shift solver (`409` on infeasible/timeout, preserving existing rosters & capacities).
  - Service-level `Published`/`Archived` immutability in `MaterialFlowOptimizer` (`409`) and one-way non-empty publish guard in `schedule_router` (`409`/`422`).
  - Fail-closed Technical Drafting Memo in `compliance_report_service.py` (no `0.86` yield, no `0.85` probable fallback, no GTIS uplift, no placeholder CP details, full-payload SHA-256, `moisture_basis` HTML escaping).
  - Upgraded frontend production dependencies (`npm audit --omit=dev`: `0` vulnerabilities).
- **Verification:**
  - Backend `pytest`: **359 passed, 0 failed, 2 warnings** (including all `8/8` new tests in `tests/test_p0_security_and_safety.py`).
  - Frontend: `eslint .` clean; Jest `13/13` suites (`29/29` tests) passed; `vite build` passed (`5.97s`); `npm audit --omit=dev` -> `0 vulnerabilities`.
- **Next Milestone:** `v2.2.0` — Stage P1A: Frontend Correctness & State Safety (`F-01`–`F-10`).
