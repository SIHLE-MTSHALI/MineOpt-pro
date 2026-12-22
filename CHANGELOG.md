# Changelog

All notable releases of **MineOpt Pro** are documented here.

The single source of truth for the application version is [`VERSION`](VERSION) (loaded at runtime by `backend/app/version.py` and mirrored in `frontend/package.json`). Detailed per-milestone engineering notes, audit IDs, and verification outputs are tracked in [`docs/ENGINEERING_LOG.md`](docs/ENGINEERING_LOG.md).

## [2.2.0] — 2026-12-22 (Stage P1A: Frontend Correctness, Site-Switch Isolation & Accessibility)

### Fixed
- **3D Pit Bench Height Calculation (`F-01`)**: `Viewport3DPanel.handleProjectPit` now computes per-bench height (`|topRL - bottomRL| / numBenches`, clamped `0.5–50 m`) instead of sending total RL span as `bench_height_m`, and explicitly sends `projection_direction: 'up_from_toe'` and `clip_to_topography: true`.
- **Cross-Site State Isolation & Budget Error Handling (`F-02`, `F-05`)**: Added `workspaceStore.resetSiteScopedState()`, invoked automatically on site switch inside `SiteContext`; `BudgetingPanel` clears stale draft/KPI/Monte Carlo state on site switch, cancels stale async loads, and surfaces load/evaluate errors visibly.
- **Honest Three-State Quality Blending (`F-03`)**: Removed fabricated `13.4` Ash and `23.5` CV defaults in `ScheduleGanttPanel`; periods with coal tasks lacking measured Ash/CV now report `compliance_status: 'unknown'` with an explicit `NO DATA` badge instead of falsely showing `IN SPEC`.
- **Authenticated CAD DXF Export (`F-04`)**: Added `cadStringAPI.downloadSiteExport` using authenticated Axios `responseType: 'blob'` downloads in `WorkspaceRibbon` and `CadDraftingPanel` instead of bare `window.open()` calls that dropped Bearer tokens.
- **Transient Outage Session Preservation (`F-07`)**: `AuthContext.refreshUser` now clears stored tokens only on HTTP `401`/`403` and preserves tokens with a visible `authError` on network/5xx errors.
- **Dynamic Timeline Bounds & API Helper Alignment (`F-08`, `F-10`)**: Replaced hardcoded `% 14` / `max 13` playback scrubber limits in `Viewport3DPanel` with dynamic calendar period bounds (`P{n}/{total}`); aligned `precedenceAPI`, `stockpileAPI`, `stagedStockpileAPI`, `washTableAPI`, and `demandAPI` helper paths against live OpenAPI routes; removed non-functional `Undo CAD Sketch Step` ribbon entry.

### Improved
- **Modal Accessibility & Focus Indicators (`F-09`)**: Added `aria-modal="true"`, Escape handling, `combobox`/`listbox`/`option` roles, `aria-selected`, and visible `focus-visible:ring-2` styles to `CommandPaletteModal`, `WorkflowGuideDrawer`, and `LoginPage`.

### Added
- **P1A Frontend Hardening Tests**: Added `frontend/src/__tests__/P1AFrontendHardening.test.jsx` covering `resetSiteScopedState`, `AuthContext` 503 vs 401 handling, and `CommandPaletteModal` ARIA/Escape behavior.

## [2.1.0] — 2026-12-22 (Stage P0: Security Containment, Non-Destructive Safety & Honest Reporting)

### Added
- **Version Tracking Foundation**: Added root `VERSION` (`2.1.0`), `backend/app/version.py` (`APP_VERSION` wired into FastAPI metadata and `/health`), `frontend/package.json` (`2.1.0`), and [`docs/ENGINEERING_LOG.md`](docs/ENGINEERING_LOG.md).
- **Central Site-Scope & RBAC Guard (`C-01`, `S-01`)**: Added `enforce_site_scope`, `require_any_role`, `filter_query_by_site`, and `AuthRateLimiter` in `backend/app/services/security.py`, plus `POST /admin/users/{user_id}/sites` for explicit site membership management.
- **Shared CSV Formula Sanitizer (`S-05`)**: Added `backend/app/services/csv_safety.py` (`sanitize_csv_cell`) and applied it across all CSV exporters (`report_generator_service`, `compliance_report_service`, `budget_service`, `reporting_router`, `csv_export_router`).
- **P0 Security & Safety Regression Suite**: Added `backend/tests/test_p0_security_and_safety.py` covering two-tenant isolation, RBAC enforcement, production secret checks, login rate limiting, non-destructive infeasible shift solves, published schedule immutability, fail-closed drafting memos, CSV/XML safety, and query bounds.

### Security
- **Admin & Business Router Lockdown (`C-01`)**: Mounted `admin_router` exclusively with `require_role("admin")` and added handler-level admin checks across all admin endpoints; mounted all 32 business routers with `[get_current_user, enforce_site_scope]`; filtered `/config/*` list routes by user site membership.
- **Least-Privilege Registration & Rate Limiting (`C-01`, `S-04`)**: Disabled public registration by default in production (`ALLOW_PUBLIC_REGISTRATION=false`), assigned least-privilege `viewer` role when registration is enabled in dev/test, and enforced sliding-window rate limits on `/auth/token` and `/auth/register`.
- **Secrets, Audit Logs & Exposure Hardening (`C-02`, `D-02`, `D-12`, `S-06`)**: Added `dev-only-change-in-production`, `mineopt_secret`, `changeme`, and `change-this` to `_INSECURE_SECRET_PLACEHOLDERS`; enforced minimum 32-char `SECRET_KEY` in production; removed `session_id` from login audit details; bound Compose backend port to `127.0.0.1:8000` with `/health/ready`; required non-default `POSTGRES_PASSWORD` and closed exposed DB/Redis/backend ports in `docker-compose.prod.yml`; removed hardcoded `ChangeMe!Demo2026` fallbacks from seed scripts.
- **HTTP Headers, Uploads, XML & Error Hygiene (`S-02`, `S-03`, `S-08`, `S-09`, `D-07`)**: Added `Content-Security-Policy`, `Permissions-Policy`, and production `Strict-Transport-Security` headers in FastAPI and Nginx (repeated in `location` blocks that set `add_header`); replaced `window.open().document.write()` with `Blob` URLs in `AdminPanel` and `BudgetingPanel`; enforced 25 MB streaming caps on CSV upload routes; rejected LandXML `<!DOCTYPE`/`<!ENTITY` declarations (`400`); scrubbed raw parser exception details; fixed all production `npm audit --omit=dev` advisories (`0` vulnerabilities).

### Fixed
- **Non-Destructive Shift Solver (`C-03`)**: `shift_scheduling_service.solve_roster` now returns immediately without deleting existing `ShiftAssignment` rows or modifying `ResourcePeriodParameters` when CP-SAT fails or is infeasible; `POST /shift-scheduling/solve` returns HTTP `409` with diagnostics.
- **Published Schedule & Flow Immutability (`O-10`)**: `MaterialFlowOptimizer.optimize` refuses `Published`/`Archived` versions with `PermissionError` (mapped to HTTP `409`) and clears stale flow `DecisionExplanation` rows on draft re-solve; `POST /schedule/versions/{id}/publish` rejects already-published/archived versions (`409`) and empty 0-task versions (`422`).
- **Bounded, Site-Scoped Reporting Query (`S-01`)**: `POST /reporting/query` clamps `limit` to `1..500`, uses explicit per-table column allowlists (no `dir()` reflection), and filters rows to accessible sites.

### Changed
- **Honest Fail-Closed Technical Drafting Memo (`C-04`, `S-07`)**: Retitled compliance outputs to `Technical Drafting Memo (DRAFT — Not for Statutory Sign-Off)`, rejected unknown `standard` values (`422`), removed fabricated `0.86` yield, `0.85` probable-reserve, GTIS uplift, and placeholder Competent Person defaults, surfaced `missing_inputs` and `INCOMPLETE_DRAFT` readiness, escaped `moisture_basis` and all HTML fields, and computed `payload_integrity_sha256` over the complete report payload.

## [2.0.0] — Commercial Open-Cast Engineering Platform

### Added
- **Unified CAD-First Dockable Workspace**: 7-stage pipeline ribbon, `15` dockable React/Dockview panels, Three.js / R3F `3D Model Space` with Float64 floating-origin precision, synchronized `3D + Sec` split cross-section view (`E–W`, `N–S`, `NW–SE`), and `Ctrl+K` / `⌘K` Command Palette.
- **Geology & Spatial Modeling**: Multi-seam stratigraphic surface gridding, `PyKrige` 2D & 3D Ordinary Kriging, borehole fence correlation diagrams, Grid Math & strip-ratio cut-off corridors, variography, and Coal Quality Analytics (`Ash % vs CV MJ/kg` OLS regression & directional swaths).
- **Ultimate Pit Optimization & Blasting**: Exact 3D Max-Flow / Min-Cut nested Revenue Factor optimizer (`0.40`–`1.20`) with Best/Specified/Worst NPV curves and 3D pit projection, nested pushback phasing, CAD polygon Boolean operations (`Union`/`Intersect`/`Subtract`), and Cunningham Kuz-Ram fragmentation + detonation timing / USBM PPV vibration analysis.
- **Scheduling, CHPP Wash Plant & Haulage**: Google OR-Tools MILP production scheduling with slice mass conservation, quality blending compliance, multi-period ROM stockpile & Tromp-partition (`Ep`) wash plant optimization, and 3D rimpull truck fleet sizing.
- **Financial Risk, Workforce & Technical Reporting**: LOM cashflow & NPV studio (dual-axis cashflow chart, unit-cost margin waterfall, 1,000-trial Monte Carlo NPV simulation, tornado sensitivity, multi-scenario comparison), OR-Tools CP-SAT shift rostering, `F1`/`F2`/`F3` survey reconciliation, and print-ready SAMREC (2016) / SANS 10320 & JORC (2012) Table 1, Executive Pack, Budget, and Schedule reports.
- **Hardened Auth & Schema**: `bcrypt` + `PyJWT` authentication, database-backed session revocation, RBAC permissions, audit logs, and a unified `69`-table Alembic PostgreSQL/SQLite schema.
