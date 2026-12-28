# Changelog

All notable releases of **MineOpt Pro** are documented here.

The single source of truth for the application version is [`VERSION`](VERSION) (loaded at runtime by `backend/app/version.py` and mirrored in `frontend/package.json`). Version numbering follows the strategic effort-proportional SemVer policy in [`docs/RELEASE_POLICY.md`](docs/RELEASE_POLICY.md). Detailed per-milestone engineering notes, audit IDs, and verification outputs are tracked in [`docs/ENGINEERING_LOG.md`](docs/ENGINEERING_LOG.md).

## [2.42.0] — 2026-12-28 (Wave 31: Artifact Security, Viewer Purity & Per-Site RBAC)

### Fixed & Hardened
- **HTML Stakeholder Deck XSS & CSP (`SEC-7-01`)**: Escaped `<`, `\u2028`, and `\u2029` in embedded JSON payload (`deck_payload`), added strict `<meta http-equiv="Content-Security-Policy">` (`default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none';`), and replaced `svg.innerHTML` with DOM-safe `createElementNS` / `textContent` / `replaceChildren`. Switched `ScheduleExportModal.jsx` preview iframe to a revoked `blob:` URL with stale-request race guards and unmount cleanup.
- **Spreadsheet, CSV, DXF, Surpac & XML Injection (`SEC-7-02`)**: Added `_safe_append` across all 7 XLSX sheets enforcing `sanitize_csv_cell`, `data_type = "s"`, and `quotePrefix = True`; sanitized headers/cells in `TabularParser.export_to_csv` and `crs_router.transform_file` (positional column indexing + `is_string_dtype`); sanitized DXF layer names & text control chars in `schedule_export_service.py`, `cad_string_router.py`, and `dxf_service.py` (capturing `safe_layer` in all exporters and stripping `,`, `` ` ``, `\x7f`); sanitized Surpac `.str` fields; stripped XML 1.0 illegal control chars in MSP XML export.
- **HTTP Header & Print-CSS Hardening**: Hardened and quoted `Content-Disposition` filenames in `surface_router.py`, `file_format_router.py`, `reporting_router.py`, and `budget_router.py`; rebuilt `css_title_esc` in `report_generator_service.py` from raw titles without HTML entities; fixed double-escaped currency/doc_ref in `budget_service.py` and `compliance_report_service.py`.
- **Viewer Purity & Per-Site RBAC (`security.py`, `budget_*`, `reconciliation_router.py`)**: Added `user_can_write_site()` intersecting global role with per-site `UserSiteAccess.access_level` (so global `planner` with site `access_level="viewer"`/`"read"` is read-only on that site); replaced dead read-only POST allowlist entries with 53 AST-verified read-only POST routes; added `persist` & `auto_seed` flags to `BudgetService` so viewer/read-only evaluations, comparisons, listings, and exports cause zero DB writes; gated `GET /reconciliation/site/{site_id}/kpis?save_snapshot=true` behind write access and added `POST /reconciliation/site/{site_id}/snapshots`.

## [2.41.0] — 2026-12-28 (Wave 30: Multi-Format Stakeholder Schedule Export Suite & Export Bugfixes)

### Added & Fixed
- **Multi-Format Stakeholder Schedule Export Suite (`schedule_export_service.py`, `schedule_export_router.py`, `ScheduleExportModal.jsx`)**: Added `GET /schedule/versions/{version_id}/export/formats` and `/export` supporting 7 formats sharing canonical `Playback4DService` data: Interactive HTML Stakeholder Deck (offline 2D SVG pit scrubber & Play/Pause), Board-Pack PDF (WeasyPrint + pure-Python PDF 1.4 fallback), 7-sheet `openpyxl` Excel `.xlsx` with native stacked bar & progress charts, 3D CAD `.dxf`, GIS `.geojson`, MS Project `.xml`, and formula-sanitized CSV/ZIP bundle, plus client-side 3D 1080p PNG Snapshot, Multi-Period Storyboard PNG, and WebM Timelapse recorder.
- **Export, Reporting & RBAC Bugfixes**: Fixed `/csv/export/decisions/{id}` and batch `include_decisions` `AttributeError` 500s, added `/csv/export/tasks/{id}`, hardened `Content-Disposition` filenames and ZIP member names against header injection & path traversal; fixed `planned_vs_actual` `KeyError: 0` 500, used real `ActualProductionRecord` survey/weighbridge actuals and real `Period` hours in `ReportGeneratorService`; aligned `/reporting/tables` & `/reporting/query` 1:1 (including `flow_nodes`), enforced site check & explicit `0.0` formatting in `executive-pack`; enabled `viewer` role on read-only POST report/export/evaluation endpoints; fixed `csvExportAPI.listTemplates` URL (`/csv/templates`) and replaced unauthenticated surface `<a href>` links in `ImportExportModal.jsx` with authenticated blob downloads.

## [2.40.0] — 2026-12-28 (Wave 29: Next-Gen 4D Excavation Visualization)

### Added & Fixed
- **4D Playback & Dynamic EOP Surface API (`playback_4d_service.py`, `schedule_router.py`)**: Added `GET /schedule/versions/{version_id}/playback-4d` (ordered calendar periods, canonicalized `ActivityArea` geometry, per-period 5-state excavation frames, cumulative KPIs & strip ratio, stockpile balances) and `GET /schedule/versions/{version_id}/eop-surface/{period_id}` (original non-carved terrain depressed to EOP block elevations).
- **Fixed Broken Period Scrubber (`Viewport3DPanel.jsx`)**: Stored `periods` in `sceneData` and synchronized with `playback-4d` frames, displaying real period labels (`P{i}/{N} · {name}`), Live 4D Period Telemetry Banner, and playback speed selector (`0.5× / 1× / 2× / 4×`).
- **5-State Visual Language & 6 Themes (`miningGeometry.js`, `Viewport3DPanel.jsx`, `ViewportHudOverlay.jsx`)**: Active Coal (amber-gold glow), Active Waste (cyan-teal glow), Partial (stepped-down solid + translucent cut-void cap), Mined-Out (`EOP Void` / `Ghost` / `Sequence Wave`), and Future bench envelopes; `Isolate Active Bench` & `EOP Surface` toggles; dynamic stockpile cone scaling from `InventoryBalance`; dynamic site-aware seam legend replacing hardcoded seam names; `preserveDrawingBuffer: true` for WebGL captures.

## [2.39.0] — 2026-12-28 (Wave 28: Reconciliation, Budgeting, Compliance & Frontend Async Stability)

### Fixed
- **Reconciliation Windowing, Vintage Alignment & Exclusivity (`SIX-13`, `SIX-14`, `SIX-15`)**: Rejected reversed/zero-length horizons (`422`) and filtered/prorated planned `Task` tonnages to the evaluated window; exposed `source_coverage_dates` and emitted `STALE_SURVEY_COVERAGE` when surveys lag weighbridge/plant_feed by >14 days or cover <50% of their span; enforced mutually exclusive `area_id`/`node_id` on mine surveys (rejecting dual-tagged CSV rows with `422`); fixed CSV timezone-aware UTC conversion; fixed Three.js Y/Z axis swap in `_area_centroid_footprint()`.
- **Budgeting Bankability, Actuals Date-Matching & IRR (`SIX-17`)**: Gated `is_bankable` on zero excluded other-calendar actuals, zero excluded shifts, and zero unassigned-period actuals; date-matched `period_id=None` actuals into enclosing `[start, end)` calendar periods; upgraded `_compute_irr_detailed()` to denser grid with full distinct-root detection (`multiple_roots`); fixed `0.0%` IRR rendering as `"N/A%"` in HTML export.
- **Compliance HTML Per-Factor Provenance**: Rendered individual provenance badges for every modifying factor (`geological_loss_pct`, `roof_loss_m`, `floor_loss_m`, `roof_dilution_m`, `floor_dilution_m`, `dilution_ash`, `chpp_yield_pct`) in `ComplianceReportService.export_html()`.
- **Frontend Async Stability & XSS (`SIX-26`)**: Replaced numeric `busyCount` reset with a token-Set (`activeOpsRef`) in `BudgetingPanel` so late-aborting Site A requests cannot re-enable Site B Save/Fork during pending evaluation, and cleared stuck Print/PDF loading state on abort/sequence change; stopped Axios from retrying aborted GET requests and shared `_runRefresh()` (`refreshPromise`) with `authAPI.refresh()`; fixed `lazyWithRetry.reset()` to delete the previous epoch; escaped HTML entities in `ShiftRosterPanel.handleExportHandoverSheet()`.

## [2.38.0] — 2026-12-28 (Wave 27: Pit Safety, Terrain Conformance, Surface & Kriging Parity)

### Fixed
- **Terrain-Conforming Pit Floor & Interior Clearance Audit (`SIX-05`)**: Added `_tessellate_floor_terrain_conforming()` using interior Steiner points + Delaunay triangulation clamped to the terrain TIN so concave funnel pits no longer penetrate terrain between ring vertices; strengthened the clearance audit oracle to sample triangle centroids, edge midpoints, and quarter-barycentric points, reporting `interior_samples_above_terrain` and `worst_clearance_point`.
- **Safe Repeated Pit Materialization (`SIX-06`)**: Excluded `source_type="pit_carved"` from automatic terrain selection in `pit_optimizer_service.materialize_pit_shell`, validated consistency when both `num_benches` and `base_rl` are supplied, returned `effective_base_rl`, and updated `MineDesignPanel` to default to non-carved terrain and send `top_surface_id` explicitly.
- **Kriging Fallback Parity (`SIX-23`)**: Unified `allow_idw_fallback` acceptance between the PyKrige-installed and missing-dependency (`_kriging_simple`) branches so both return identical `idw_fallback` values, methods, and `num_samples`.
- **Pinched Polygons, Cut/Fill Edges, Blast PPV & `SurfaceResponse`**: Handled zero-bench pinched-out polygons cleanly before TIN stitching; integrated cut/fill remainder edge strips with exact per-cell `dx_i * dy_j` area; computed 8ms MIC & USBM PPV from the true designed burden × spacing grid even when `>900` holes are downsampled for rendering; exposed `source_type`/`source_reference` on `SurfaceResponse` and fixed falsy-zero extent handling (`is not None`); sanitized non-finite `cv_rmse` in `BlockModelService`.

## [2.37.0] — 2026-12-28 (Wave 26: Material Flow, CHPP & Stockpile Fidelity)

### Fixed
- **Idempotent Opening Quality Coverage (`SIX-03`)**: Added nullable `inventory_balances.opening_quality_coverage` (migration `g3b7c8d9e0f1`) and restored persisted coverage on repeated material-flow optimizations instead of synthesizing `1.0` (legacy NULL rows fail closed to `{}`).
- **Fail-Closed CHPP Validation (`SIX-04`)**: Hardened `chpp_circuit_service.adjust_wash_for_feed_quality_checked()` to unconditionally validate finite `yield_frac` in `(0, 1]` and product/reject bounds, reject missing feed metadata as unverified, and verify ash/CV conservation even when `feed_ash == ref_feed_ash`.
- **Unified Fallback CHPP Plant (`SIX-22`)**: Extracted shared `evaluate_default_chpp_fallback()` used by both `simulate_chpp_circuit(wash_rows=None)` and `material_flow_optimizer` synthetic fallbacks so dry yield, product Ash/CV, and reject Ash/CV agree identically.
- **`ParcelTracked` Coverage Recomputation (`SIX-19`)**: Recomputed exact tonnage-weighted assay coverage across remaining positive-tonne parcels on both deposit and FIFO/LIFO/BlendedProportional reclaim, clearing coverage to `{}` when empty.
- **Staged Stockpile Atomicity (`SIX-20`)**: Resolved candidate `Building`/`Full` piles and pending `BuildSpec`s read-only and validated quantity/capacity/reclaim bounds before mutating status or flushing.
- **Canonical Basis-Aware Coverage & Strict Alias Hygiene (`SIX-21`)**: Added `resolve_coverage_field_value()` to `canonical_quality.py` and wired `quality_service.check_compliance()` to it; rejected all duplicate normalized keys (even equal values) and stopped `required_basis` lookups from accepting sole different-basis entries.

## [2.36.0] — 2026-12-28 (Wave 25: Schedule, Calendar, Shift & Haulage Parity)

### Fixed
- **Async Optimization Parity (`SIX-02`)**: Forwarded `horizon_start_period_id`, `horizon_end_period_id`, `time_limit_seconds`, and `discount_rate_per_period` into `/optimization/jobs`, added preflight validation before enqueueing, bound/unbound tenant `user_ctx`, rolled back DB on cancellation, and returned `effective_params` in job status/results.
- **Legacy Schedule Endpoints (`SIX-07`)**: Added `calendar_id` support to `/schedule/optimize` and `/schedule/run/fast-pass`, forwarded `calendar_id` + `time_limit_seconds`, and mapped `ValueError` validation errors to HTTP `422` instead of `500`.
- **Coarse Period Working Capacity (`SIX-16`)**: Added nullable `periods.working_hours` column (migration `f2a6b7c8d9e0`), computed effective working hours across holidays/weekends/maintenance windows without marking coarse periods simultaneously working and maintenance, updated `split_period` / `recompute_calendar_periods` / period CRUD, and wired `production_optimizer` to `effective_working_hours`.
- **Shift Roll-up & Fatigue Validator Parity (`SIX-11`, `SIX-12`)**: Shared `recompute_resource_period_availability()` between `solve_roster` and manual reassign (excluding `Retired` units, counting multi-operator hours once, upserting missing RPP rows, flushing assignments before roll-up); aligned validator and CP-SAT consecutive-shift/consecutive-night calendar-day span windows including off-period-bridged spans and `_align_dt`.
- **Optimizer, Precedence & Haulage Parity**: Preserved explicit `discount_rate_per_period` over `MineBudgetScenario`, honored `sl.get("is_coal")`, added elapsed-time discounting on variable/hybrid calendars, warned on self-area `PrecedenceRule`s, added `start_start` support and rejected empty/self-area rules (`422`), rejected `{"period_id": null}` on target updates (`422`), validated finite/non-zero haul routes, inferred single calendar + `effective_working_hours` (fixing ~60× monthly truck over-estimation), and flagged synthetic haul fallbacks.
- **UI Calendar & Horizon Selectors (`SIX-18`)**: Added Calendar + Horizon Start/End selectors in `ScheduleGanttPanel` (removed `.slice(0, 14)` truncation, forwarded IDs to sync & async optimization, displayed `effective_params`) and Calendar + Schedule Version selectors in `BudgetingPanel` (forwarded `calendar_id` across evaluate, Monte Carlo, compare, and export).

## [2.35.0] — 2026-12-27 (Wave 24: Tenant Guard Expansion, Auth Hardening, Observability Idempotency, OIDC Provenance & Dev Toolchain Audit)

### Security & Fixed
- **Tenant Isolation Expansion (`SIX-10`, `NEW-01`–`NEW-04`)**: Hardened `backend/app/services/tenant_guard.py` to reject cross-site ownership/FK reassignment in bulk `UPDATE SET` clauses, guard Core `insert()` / `bulk_insert_mappings()` / `insert().from_select()`, tenant-filter top-level Core `select(Table)`, filter nested subqueries inside bulk `UPDATE`/`DELETE`, and unwrap `Alias` FROM clauses.
- **Auth CSRF & Rate-Limit Hardening**: Enforced `_verify_cookie_origin` before cookie/rate-limit handling on `/auth/token/refresh` and `/auth/logout`, stopped emitting `Set-Cookie` deletion headers on cookie-less requests, stopped spamming anonymous logout audit logs, removed pre-auth IP rate limits that blocked cookie clearing on logout, and replaced cross-IP global username lockout (`login:user:<name>`) with scoped per-IP and per-`(IP, username)` throttling.
- **Observability Idempotency (`SIX-24`)**: Routed direct `increment_metric` Redis writes through the idempotent Lua flush path (eliminating non-idempotent `hincrby` commit-then-timeout double-counting), respected `_flush_pending_redis_deltas` return value in `get_metrics_snapshot()`, and serialized + cleaned `applied:*` markers in `reset_metrics()`.
- **Release Workflow Trust & OIDC Attestations (`SIX-25`)**: Fixed `gh api --paginate` multi-page jq bug with `jq -rs`, bound release verification to `.github/workflows/ci.yml` + `postgres-migrations` check run on the exact commit SHA, kept GPG tag check advisory-recorded, and added SHA-pinned `actions/attest-build-provenance@v2.4.0` for `provenance.json` and `SHA256SUMS.txt`.
- **Docs Generator & Test DB Hygiene**: Fixed `generate_api_docs.py` (`GET /health/` → `Public`, `/auth/logout` → `Public / Optional JWT`, `/auth/users/me` & session routes → `JWT (User Scope)`), removed nonexistent `/health/live`, and disposed SQLAlchemy `engine` before unlinking temp SQLite files in `conftest.py`.

## [2.34.0] — 2026-12-27 (Wave 23: PostgreSQL Migration Parity, PG 16 CI Gate & Production Runtime Hardening)

### Fixed
- **Critical PostgreSQL Migration Fix (`SIX-01`, `SIX-08`)**: Replaced SQLite-only `rowid` deduplication in `b8c2d3e4f5a6` (Wave 17) with deterministic portable SQLAlchemy deduplication with warning logs; added explicit preflight checks and actionable diagnostics across Waves 16 (`a7b1c2d3e4f5`), 17 (`b8c2d3e4f5a6`), `b2e5c9a1d7f3`, and 22 (`d0e4f5a6b7c8`), including `pg_extension` check for `btree_gist`, inverted/overlap period preflights, and safe Wave 16 `downgrade()` handling for NULL run horizons (`NEW-05`, `NEW-06`).
- **Period Bounds, Timezone-Aware Rate Limiting & FK Indexes (`e1f5a6b7c8d9`)**: Added `CHECK (end_datetime > start_datetime)` (`ck_periods_valid_bounds`) on `periods` (`NEW-07`), converted `auth_rate_limit_events.created_at` to `TIMESTAMPTZ` / `DateTime(timezone=True)` (`NEW-08`), and added 10 missing lookup indexes on high-cardinality foreign keys (`NEW-10`).
- **Real PostgreSQL 16 CI Gate (`NEW-09`)**: Added a `postgres-migrations` job (PostGIS 16) in `.github/workflows/ci.yml` testing fresh upgrade, full `downgrade base` / re-upgrade, ORM table+column parity, pre-Wave-17 upgrade with duplicate `horizon_targets`, zero-duration/overlap rejection, and `python -m app.cli migrate --with-lock`. Upgraded SQLite Alembic check to full `downgrade base` + column parity.
- **Docker, Startup, Proxy & Observability Hardening (`NEW-16`–`NEW-20`)**: Added LF-only `backend/docker-entrypoint.sh` using `python -m app.cli migrate --with-lock` (PostgreSQL advisory lock) and `exec uvicorn` for clean `SIGTERM`; enabled `TRUST_PROXY_HEADERS` and CIDR support in `resolve_client_ip`; added `SECRET_KEY` fail-fast validation in `main.py` `lifespan` and `/health/ready`; closed Redis clients in `/health/ready`; fixed double-set `correlation_id_var` leak; added explicit `COOKIE_SECURE` override for local HTTP Docker Compose (defaulting `True` in production); added optional `REDIS_PASSWORD` support in `docker-compose.yml` and `.env.example`.
- **Clean `requirements.lock`**: Recompiled `backend/requirements.lock` with `--no-header` and SHA-256 hashes (eliminating leaked local user path and resolving PyPI drift on `coverage`, `fastapi`, and `python-dotenv`).

## [2.33.2] — 2026-12-26 (README Alignment with Latest Release, Hardening Summary & Video Chapters)

### Documentation
- **Aligned `README.md` to `v2.33.2`**: Updated release link (`v2.12.0` → `v2.33.2`), refreshed walkthrough chapter descriptions (Parts `02`, `05`, `07`, `08`, `09`) with a version-alignment note while preserving all **11** inline playable GitHub videos, YouTube links, offline MP4 links, and all **14** workspace screenshots.
- **Updated Pipeline, Hardening Summary, Architecture & Verification Metrics**: Documented `v2.13.0` → `v2.33.2` engineering and security hardening highlights and synced verified counts (`74` ORM / `75` physical tables, `35` mounted routers / `388` OpenAPI paths / `442` operations, `579` backend tests, `2` root module tests, `21` Jest suites / `60` frontend tests).

## [2.33.1] — 2026-12-26 (Wave 22: Fifth Deep Audit Residual Polish)

### Fixed
- **Repo Hygiene (`.gitignore`)**: Added `*.ratelimit.lock` so local SQLite rate-limiter lock files are never tracked as untracked noise.
- **Inline Edit Calendar Settings UI (`CAL-F11`)**: Displayed each calendar's IANA timezone badge in `ProjectSetupModal.jsx` and added inline **Edit Calendar Settings** (`timezone`, `week_start_day`, `fiscal_year_start_month`) wired to `PUT /calendar/{id}` with automatic period refresh.
- **PostgreSQL Concurrent Period Non-Overlap Exclusion (`CAL-F12`)**: Added Alembic migration `d0e4f5a6b7c8` adding PostgreSQL `EXCLUDE USING gist` constraint `excl_periods_no_overlap` (clean no-op on SQLite) and mapped commit-time `IntegrityError` to HTTP `409` on `create_period` and `update_period`.
- **Idempotent Redis Lua Metrics Flush (`DEL-F01`)**: Upgraded `_flush_pending_redis_deltas` in `observability.py` to execute an idempotent Redis Lua script keyed by a persistent per-batch UUID (`_INFLIGHT_BATCH`), eliminating double-counting on timeout-after-commit retries while keeping fallback support for legacy mocks.
- **Concave Pit Floor Ear-Clipping, Winding Audit & Carved Terrain Auto-Swap (`H-05`, `H-06`)**: Replaced centroid-fan cap triangulation in `pit_design_service.py` with 2D ear-clipping and CCW ring normalization so concave simple polygons keep all cap triangles strictly inside the floor with upward normals; added `degenerate_triangles`, `floor_cap_upward_normals_ok`, and `consistent_wall_winding` to `geometry_audit`; returned `carved_from_surface_id` and `carved_surface_id` from `materialize_pit_shell`; wired `carve_into_surface_id` and automatic `setSurfaceHidden` terrain swap into `MineDesignPanel.jsx` and `Viewport3DPanel.jsx`.
- **Safety-First Fail-Closed Undated Qualifications (`SOL-MINOR`)**: Updated `ShiftSchedulingService.has_valid_qualification` to reject qualifications missing both `issued_date` and `expiry_date` by default (`allow_undated=False`) and reject inverted date windows; enforced `422` validation on `AssignQualificationRequest`.

### Testing
- Added `backend/tests/test_wave22_fifth_audit_residuals.py` covering `.gitignore`, `d0e4f5a6b7c8`, `IntegrityError -> 409`, Lua timeout-after-commit idempotency, concave L-shaped pit floor winding, `materialize_pit_shell` carve metadata, and fail-closed undated qualification enforcement.
- Added `frontend/src/__tests__/Wave22ResidualPolish.test.jsx` covering inline calendar settings edits and automatic carved-terrain visibility swapping.

## [2.33.0] — 2026-12-25 (Fifth Deep Audit Wave 21: Tenant DML/Count Guard, Auth CSRF/Cookies, Atomic Metrics, Delivery Provenance & Real Lazy Recovery)

### Fixed
- **Tenant Guard for Counts, Subqueries, Bulk DML & `sites` Writes (`SEC-F01`, `#182`)**: Extended `tenant_guard.py` `_do_orm_execute_tenant_guard` to inject tenant `WHERE` predicates into bulk ORM `UPDATE`/`DELETE` statements and nested `Select`/subquery/CTE/join clauses (closing `Query.count()` bypassing `with_loader_criteria`); enforced `sites` table write/delete ownership in `_before_flush_tenant_guard` and `_after_flush_tenant_guard`.
- **Legacy `/auth` Cookie Clearing & Login CSRF Protection (`SEC-F02`, `SEC-F03`, `#182`)**: Cleared BOTH `/` and legacy `/auth` refresh cookies with matching security attributes (`httponly`, `samesite="lax"`, `secure` in production); enforced `_verify_cookie_origin(request)` on `POST /auth/token` before credential checks or cookie writes; rate-limited `/auth/token/refresh` and `/auth/logout`; added constant-time dummy bcrypt check on missing/inactive accounts; removed unused `TokenRefreshRequest`.
- **Atomic Redis Outage Recovery Metrics Flush (`DEL-F01`, `#182`)**: Guarded Redis metrics client globals under `_METRICS_LOCK`; serialized and atomically claimed/cleared pending deltas under `_FLUSH_LOCK` (re-queuing only unflushed items on error) so concurrent `Barrier(2)` threads cannot double-count or drive pending counts negative; returned `{}` when Redis is empty; emitted valid per-metric Prometheus `# TYPE` headers.
- **Metrics Scraper Wiring, API Auth Docs & Release Provenance (`DEL-F02`, `DEL-F03`, `#182`)**: Wired `METRICS_SCRAPE_TOKEN` into `docker-compose.yml`, `docker-compose.prod.yml`, and `.env.example`; added sample `docs/monitoring/prometheus.yml`; corrected `generate_api_docs.py` auth classification for `/health/detailed`, `/health/metrics`, and `/auth/audit`; hardened `.github/workflows/release.yml` with `--paginate`, `app.slug == "github-actions"`, latest-run selection requiring both `backend` and `frontend`, `VERSION` tag match assertion, `36×15s` polling, and SHA-256 `provenance.json` / `SHA256SUMS.txt` manifests.
- **Budget Panel Unified Op Sequence & Ref-Counted Busy (`DEL-F04`, `#182`)**: Unified `load`, `select`, `save`, and `fork` under `scenarioOpSeqRef`, aborted `load`/`fork`/`mc`/`compare`/`export` on site/scenario switch, and replaced boolean `busy` with ref-counted `busyCount` so stale forks cannot overwrite a newer selection or prematurely clear `busy`.
- **Genuine Lazy Chunk Recovery (`DEL-F05`, `#182`)**: Added `frontend/src/utils/lazyWithRetry.js` (`createReloadableLazy`) so `ErrorBoundary` "Recover View" recreates `React.lazy(loader)` and re-attempts rejected dynamic imports instead of hitting React's cached rejection; wired route-level `ErrorBoundary` in `App.jsx` and `resetKey`/`onReset` across all 15 `PanelSlot`s in `WorkspaceDock.jsx`.

### Testing
- Added `backend/tests/test_fifth_audit_wave21_security_and_delivery.py` covering `SEC-F01`–`SEC-F03` and `DEL-F01`–`DEL-F02`.
- Added `frontend/src/__tests__/Wave21RealAppResilience.test.jsx` testing real `createReloadableLazy` + `ErrorBoundary` chunk-rejection recovery and overlapping `BudgetingPanel` Fork-vs-Select race safety.

## [2.32.0] — 2026-12-25 (Fifth Deep Audit Wave 20: Like-for-Like Reconciliation, Per-Factor Provenance & Financial Tail/IRR Hardening)

### Fixed
- **Like-for-Like Reconciliation & Site Scoping (`H-09`, `#181`)**: Site-scoped `schedule_version_id` in `ReconciliationService.compute_kpis` (returning `404` for foreign/missing versions, never leaking another site's version name); restricted actuals/quality/spatial compliance to the evaluated schedule horizon (reporting `excluded_out_of_horizon_records`/`tonnes` + warnings); computed quality & spatial comparison strictly from the single comparable mine-actual source (`survey` or `weighbridge`); removed silent weighbridge substitution for missing `plant_feed` (`f2_mine_to_plant = None` + warning); returned `spatial_compliance_pct = None` when `areas_compared == 0` instead of fabricating `100.0%`.
- **Canonical Per-Factor Modifying-Factor Provenance (`FIN-F02`, `#181`)**: Included `dilution_ash`, `waste_density`, and `bow_depth_m` in `seam_modeling_service.py` defaults/source tracking and emitted canonical `modifying_factors_provenance` (`{factor: {value, source}}`); propagated actual `dilution_ash`/`dilution_density`/`waste_density` and per-factor provenance badges into `compliance_report_service.py`; removed dead `has_verified_mod_override`; replaced `or 'N/A'`/`or '—'` with explicit `is not None` checks so numeric `0.0` renders faithfully.
- **Depreciation Horizon Tail Disclosure (`FIN-F03`, `#181`)**: Computed and disclosed `undepreciated_basis_beyond_horizon` and `depreciation_horizon_convention: "truncated_at_horizon_end"` inside `budget_service.py` with a `DEPRECIATION_HORIZON_TAIL` warning whenever asset life exceeds the evaluated horizon.
- **Multi-Bracket IRR / Dated XIRR & Explicit Status (`FIN-F04`, `#181`)**: Added `_compute_irr_detailed` scanning `[-0.9999, ..., 50.0]` with scaled tolerance and signed asymptote handling, accurately converging on deep negative returns (e.g. `-100 -> +5` = `-95%`) and exposing `irr_status` (`converged | no_sign_change | multiple_roots | no_root_in_bracket`).

### Testing
- Added `backend/tests/test_fifth_audit_wave20_reconciliation_and_finance.py` covering `H-09`, `FIN-F02`, `FIN-F03`, and `FIN-F04`.

## [2.31.0] — 2026-12-25 (Fifth Deep Audit Wave 19: Open-Pit TIN Integrity, Crest Carve, Shell Materialization, Prismoidal Volume & Kriging Parity)

### Fixed
- **Corner-Preserving Open-Pit TIN & No Top Lid (`H-05`, `#180`)**: Updated `PitDesignService._stitch_rings_to_tin` to align ring start indices, preserve exact polygon breakpoint corners (direct 1:1 pairing or merged arc-length corner fractions), and omit top/crest lid caps on downward excavation shells (`cap_base=False, cap_floor_ring=True`).
- **Crest-Ring Terrain Carve (`H-06`, `#180`)**: Updated `project_pit_benches` to carve using the daylight crest ring (`rings_3d[0]` for `down`, `rings_3d[-1]` for `up`) instead of always `rings_3d[-1]`; updated `carve_pit_into_surface` to preserve exact crest corners, remove interior/boundary terrain duplicates, and drop bridging chords crossing the opening.
- **Prismoidal Volume & Pre-Clamp Ramp Clearance (`GEO-R1`, `GEO-R8`, `#180`)**: Replaced the conical frustum approximation with exact mid-section prismoidal integration `(dh/6) * (A0 + 4*Amid + A1)`, matching analytical rectangular volumes to machine precision; evaluated ramp `terrain_clearance_compliant` against pre-clamp terrain overhang instead of post-clamp tautology.
- **Optimizer Shell Materialization Contract & Unclamped Ranking (`H-07`, `GEO-R3`, `#180`)**: Added `base_rl`, `top_rl`, `bench_height_m`, and `num_benches` to each optimizer shell; ranked `opt_shell` on unclamped robust NPV (`selection_basis` / `selected_from_clamped_npv`); required `num_benches` or `base_rl` in `materialize_pit_shell` (never hardcoding `num_benches=3`), defaulted terrain lookup to newest surface, carved the pit automatically, and updated `MineDesignPanel.jsx` to send `bench_height_m` and forward solved shell depth.
- **Canonical Pit Request Schema & Viewport Clipping (`GEO-LEGACY`, `#180`)**: Set `extra="forbid"` on `ProjectPitRequest`/`MaterializeShellRequest` so legacy keys return `422` instead of silently falling back; updated `Viewport3DPanel.jsx` to send `direction: 'up'`, `clip_to_surface_id`, `Math.max(1.0, ...)`, and `clippingPlanes` on surface edges.
- **CAD Area Aggregate Fields & Kriging Anisotropy Parity (`GEO-R5`, `GEO-R6`, `GEO-R7`, `#180`)**: Returned `primary_area_m2`, `total_area_m2`, `area_ha`, `total_area_ha`, `hole_count`, and `holes` on `GET /cad-strings/{id}/area` (`404` when missing); unified anisotropy/azimuth validation & transforms across PyKrige and no-PyKrige fallback paths, corrected `idw_fallback` labeling when `used_count == 0`, and removed dead unreachable code.

### Testing
- Added `backend/tests/test_fifth_audit_wave19_geology_and_pits.py` with independent mathematical oracles covering `H-05`, `H-06`, `H-07`, `GEO-R1`, `GEO-R3`, `GEO-R5`, `GEO-R6`, `GEO-R7`, `GEO-R8`, and `GEO-LEGACY`.

## [2.30.0] — 2026-12-25 (Fifth Deep Audit Wave 18: Reject-Stream Quality Constraints, Persisted Stockpile Coverage & Canonical Quality)

### Fixed
- **Reject-Stream Quality, Persistence & Idempotent Stockpile Sync (`H-03`, `#179`)**: Tracked per-stream CHPP reject variables (`wp_rej_stream_arc`) inside `material_flow_optimizer.py` so reject streams obey all hard/soft `ArcQualityObjective` rules (plus `Target` objectives), missing-quality exclusions, and MILP arc costs; removed duplicate-basis synthetic fallback keys; persisted tonnage-weighted reject quality vectors on `FlowResult` and `InventoryBalance` (including `additions_quality_vector`, `additions_quality_coverage`, `closing_quality_coverage`); synced final-period closing state idempotently to `StockpileConfig` (restoring period-0 baseline on repeated runs without intervening reclaim).
- **Persisted Stockpile Assay Coverage (`H-04`, `#179`)**: Added `current_quality_coverage` on `StockpileConfig` and `additions_quality_coverage`/`closing_quality_coverage` on `InventoryBalance` via Alembic `c9d3e4f5a6b7`; threaded coverage through `StockpileService` and cleared both grade and coverage on empty.
- **Delayed BuildSpec Auto-Assignment (`FLOW-R1`, `#179`)**: Updated `StagedStockpileService` to auto-assign pending `BuildSpec` records when accepting material with no `"Building"` pile, FIFO-order `"Full"` piles, zero dust at `<= 1e-6`, and enforce single `"Building"`/`"Depleting"` invariants.
- **CHPP Physical Validity & Unified Fallback (`FLOW-R3`, `FLOW-R7`, `#179`)**: Added `adjust_wash_for_feed_quality_checked` returning `(yield, prod_q, rej_q, is_valid, violations)`; excluded clamped/non-conserving operating points from the MILP with `CHPP_INVALID_OPERATING_POINT` diagnostics; wrapped conflicting wash-table lookups cleanly; unified no-table synthetic fallback reference ash to `DEFAULT_REF_FEED_ASH = 24.0` across CHPP simulation and material flow optimization.
- **Mandatory Coverage Enforcement & Strict Canonical Quality (`FLOW-R5`, `FLOW-R6`, `#179`)**: Required `field_coverage` (unless explicit `allow_unassessed=True`) and validated finite `[0, 1]` non-bool coverage on `/quality/check-constraints`; updated `canonical_quality.py` to reject normalized key collisions, equal-value cross-basis conflicts, and silent `CV -> GCV` / `TM -> IM` fallbacks.

### Testing
- Added `backend/tests/test_fifth_audit_wave18_flow_and_stockpiles.py` covering `H-03`, `H-04`, `FLOW-R1`, `FLOW-R3`, `FLOW-R5`, `FLOW-R6`, and `FLOW-R7`.

## [2.29.0] — 2026-12-25 (Fifth Deep Audit Wave 17: Pinned Vertical Precedence, Horizon Uniqueness & Unified Shift Validator)

### Fixed
- **Original-Order Vertical Precedence (`H-08`, `#183`)**: Walked `orig_area_slice_order` in `production_optimizer.py` Constraint C so fully-pinned predecessor slices are never dropped or skipped — enforcing strict prior-period start after every pinned top/middle slice; aligned self-area `PrecedenceRule` filtering identically across pinned validation and MILP.
- **Horizon Target Uniqueness (`SOL-F04`, `#183`)**: Added `UniqueConstraint("horizon_id", "period_id")` via Alembic `b8c2d3e4f5a6`, failed closed with `DUPLICATE_HORIZON_TARGET` in `production_optimizer.py`, and exposed/validated `period_id` (site/calendar ownership + `409` duplicate check) on `planning_horizon_router.py` `TargetUpdate`/`TargetResponse`.
- **Persisted Fatigue Rule Set, Calendar-Day Sliding Window & Hybrid Roll-Up (`SOL-F02`, `SOL-F03`, `SOL-F05`, `SOL-MINOR`, `#183`)**: Added nullable `fatigue_rule_set_id` FK on `shift_assignments` + partial unique `(period_id, personnel_id)` index + `end_datetime > start_datetime` window check; failed closed on invalid/cross-site rule sets; enforced calendar-day sliding-window consecutive cap (`>24h` gap parity with CP-SAT), retired equipment checks, changeover loss, and `ResourcePeriodParameters` refresh on manual reassign; skipped `>24h` periods in shift delete & RPP roll-up; aligned `is_window_overlapping` naive/aware datetimes; added `"solved": False` on `NO_PERIODS`; defaulted `GET /shift-scheduling/roster/{site_id}` to the site default calendar.

### Testing
- Added `backend/tests/test_fifth_audit_wave17_prod_and_shifts.py` covering `H-08`, `SOL-F02`–`SOL-F05`, and `SOL-MINOR`.

## [2.28.0] — 2026-12-25 (Fifth Deep Audit Wave 16: Calendar Horizon Preflight, Demand FKs, DST Normalizer & Test DB Isolation)

### Fixed
- **Horizon & Calendar Preflight (`H-01`, `CAL-F02`, `SOL-F06`, `#178`)**: Validated calendar existence, non-empty periods, explicit horizon boundary ownership, and `start <= end` inside `ScheduleEngine.validate_calendar_and_horizon` before persisting `ScheduleRunRequest` (making `horizon_start_period`/`horizon_end_period` nullable in Alembic `a7b1c2d3e4f5`, never writing `""` FKs). `/optimization/run-fast` and `/run-full` return `422` instead of `500` on missing/unknown/empty calendars; `production_optimizer.py` fails closed with `INVALID_HORIZON_BOUND` instead of silently widening to the full calendar; `AsyncJobRequest` / `job_manager.py` forward horizon bounds, `time_limit_seconds`, and `discount_rate_per_period`.
- **Demand Foreign Keys (`H-02`, `#178`)**: Added `ForeignKey("periods.period_id")` on `demand_schedules.period_id` and `demand_fulfillments.period_id` (+ `schedule_versions.version_id` on `demand_fulfillments.schedule_version_id`) via Alembic `a7b1c2d3e4f5`, enabling `assert_periods_unused` to return `409` before split/merge/delete.
- **Strict Calendar Normalizer, Interval Flags, Merge & Settings Recompute (`CAL-F04`–`CAL-F08`, `CAL-F12`, `#178`)**: Added `normalize_calendar_datetime` (converting offset-aware ISO timestamps cleanly into local wall time and rejecting spring-forward nonexistent DST times with `422`); computed full-interval working/maintenance flags and always recomputed split children independently; blocked `["p1", "p1"]` self-merges and flag-destroying heterogeneous merges; recomputed derived period duration/group labels on `PUT /calendar/{id}`; enforced `assert_periods_unused` on period date edits, half-open `[start, end)` filtering, timezone-aware `/current-period`, and Hybrid/split `<= 1095` caps.
- **Budget Calendar API, Exclusion Provenance & UI Timezone (`CAL-F09`–`CAL-F11`, `#178`)**: Added `calendar_id` query parameter across all `/budget/*` endpoints, mapped `MIXED_CALENDAR_SCHEDULE`/`INVALID_CALENDAR`/`INVALID_CORRELATION_MATRIX` to `422` (not `404`), reported excluded other-calendar actuals/shifts with warnings, scaled fixed overhead proportionally on heterogeneous-duration calendars, and seeded/sent calendar `timezone` in `ProjectSetupModal.jsx`.
- **Test Database Isolation (`DEL-F06`, `#178`)**: Configured an isolated temporary SQLite database in `backend/tests/conftest.py` *before* importing `app.database`/`app.main` with strict `Path.relative_to` validation and automatic `Base.metadata.create_all`.

### Testing
- Added `backend/tests/test_fifth_audit_wave16_calendars_and_horizons.py` covering `H-01`, `H-02`, `CAL-F02`, `CAL-F04`–`CAL-F10`, `CAL-F12`, `SOL-F06`, and `DEL-F06`.

## [2.27.0] — 2026-12-24 (Fourth Deep Audit Wave 15: Delivery Hardening, Observability Resilience & UI Abort Isolation)

### Fixed
- **Semantic CI Lock Verification (`DEL-R1`, `#171`)**: Upgraded `.github/workflows/ci.yml` lockfile check to compile with matching `--python-platform x86_64-unknown-linux-gnu` and assert exact normalized package/version equality (`cur == comp`) with full drift diffs (`only_in_lock`, `only_in_compiled`, `version_mismatches`).
- **Supply-Chain Action SHA Pinning & Least Privilege (`DEL-R3`, `#171`)**: Pinned every `uses:` action in `.github/workflows/ci.yml` and `.github/workflows/release.yml` to immutable 40-char commit SHAs (`actions/checkout`, `actions/setup-python`, `actions/setup-node`) and declared explicit minimal `permissions: { contents: read }` in CI. Retained the expiry-enforced Pillow `CVE-2026-137940` allowlist (`2027-02-01`) as PyPI latest remains `13.0.0` (`DEL-R2`).
- **Redis Outage Delta Buffering & Metrics Scraper Auth (`DEL-R4`, `#171`)**: Buffered metric increments during Redis outages in `_PENDING_REDIS_DELTAS`, flushed them on recovery without losing concurrent increments, cleared local/pending/Redis state in `reset_metrics()`, and added constant-time `METRICS_SCRAPE_TOKEN` auth (`X-Metrics-Token` / `Authorization: Bearer`) alongside admin JWT fallback on `GET /health/metrics`.
- **Budget Panel Per-Operation Abort Isolation (`UI-R2`, `#171`)**: Replaced the shared `abortRef` in `BudgetingPanel.jsx` with dedicated `loadAbortRef`, `mcAbortRef`, `compareAbortRef`, and `forkAbortRef`, aborting prior in-flight calls per operation and aborting all four on site switch/unmount; forwarded `{ signal }` in `handleForkScenario`.

### Testing
- Added `backend/tests/test_fourth_audit_wave15_delivery_and_obs.py` covering `DEL-R1`, `DEL-R3`, `DEL-R4` (Redis outage buffer/flush + `METRICS_SCRAPE_TOKEN` auth), and `DEL-R5` (ASGI reverse-proxy `/api/...` cookie refresh/logout flow).
- Added `frontend/src/__tests__/Wave15RealAppResilience.test.jsx` covering real `App`/`ProtectedRoute`/`WorkspaceDock` lazy/error boundaries (`UI-R1`) and `BudgetingPanel` per-operation abort isolation (`UI-R2`).

## [2.26.0] — 2026-12-24 (Fourth Deep Audit Wave 14: Staged Stockpiles, CHPP Rejects, Frustum Volume, CAD Holes & Kriging)

### Fixed
- **Staged Stockpile Flush & Cycle-Scoped Coverage (`FLOW-R1`, `FLOW-R2`, `#170`)**: Flushed `Empty` transition before `_assign_next_build_spec` in `staged_stockpile_service.py` (fixing `autoflush=False` stalls); scoped assay coverage strictly to `"Addition"` transactions after the most recent depletion (`pile_tonnes_after <= 1e-6`).
- **CHPP Energy Closure, Reject Integration & Coverage (`FLOW-R3`, `FLOW-R4`, `FLOW-R5`, `FLOW-R7`, `#170`)**: Rebalanced reject CV in `adjust_wash_for_feed_quality` to close energy balance alongside dry ash; unified fallback reference ash to `24.0%`; integrated `wp_rej_arc` into stockpile capacity and `InventoryBalance` accounting; switched `stockpile_service.py` to `calculate_incremental_blend_with_coverage` and forwarded optional `field_coverage` on `/quality/check-constraints`.
- **Strict Canonical Quality Aliases (`FLOW-R6`, `#170`)**: Separated `CV` vs `GCV` alias groups and routed `lookup_ash`/`lookup_cv`/`lookup_moisture` through strict conflict-detecting `resolve_quality_field_value` (skipping `None` aliases cleanly while rejecting conflicting multi-basis aliases).
- **Exact Frustum Volume & Ramp Pre-Clamp Audit (`GEO-R1`, `GEO-R8`, `#170`)**: Replaced trapezoid approximation with exact frustum `dh/3*(A0+A1+sqrt(A0*A1))` (100×100 → 80×80 × 10 = `81,333.33 m³`), fixed upward `volume_basis` label, updated Wave 2 test oracle, and exposed `max_z_above_terrain_pre_clamp_m` on ramp audits.
- **Specified-Case Pit Life, CAD Holes & Anisotropic IDW (`GEO-R2`–`GEO-R7`, `#170`)**: Reported `mine_life_years` from `t_yr_sp` with `best_case_mine_life_years`/`specified_case_npv_raw`/`specified_case_clamped`; subtracted linked `hole` rings prior to CAD boolean ops with explicit `primary_area_m2`/`total_area_m2`; applied `_transform_aniso` and exact used sample count in IDW fallback; rejected non-finite anisotropy inputs (`422`).

### Testing
- Added `backend/tests/test_fourth_audit_wave14_flow_and_geology.py` with independent analytical oracles for `FLOW-R1`–`R7` and `GEO-R1`–`R8`; updated `test_third_audit_wave2_bench_and_ramp.py` to exact frustum oracle.

## [2.25.0] — 2026-12-24 (Fourth Deep Audit Wave 13: Dated XIRR, Unified Bankability, Tri-State Classifier & Provenance)

### Fixed
- **Dated XIRR (`FIN-R1`, `#169`)**: Updated `budget_service._compute_irr` to discount by true `elapsed_years` exponents whenever period timestamps are present (e.g., 2026 `-60k` → 2029 `+90k` = `14.47%` instead of uniform index `50%`).
- **Shared Bankability Gate (`FIN-R2`, `#169`)**: Extracted `_evaluate_bankability` and reused it identically in both `evaluate_scenario` and `run_monte_carlo`, ensuring `unknown_material_tonnes > 0` and excluded other-calendar tasks block bankability in Monte Carlo as well as deterministic runs.
- **Tri-State Material Classifier (`FIN-R3`, `FIN-R5`, `#169`)**: Added `classify_material_tristate(kpi_tags, material_type) -> "coal" | "waste" | "unknown"` in `material_classification.py` and used it identically in `budget_service.py` (Tasks **and** `ActivityArea` fallback slices) and `compliance_report_service.py`, tracking unknown material explicitly instead of defaulting it to waste.
- **Per-Factor Modifying-Factor Provenance & Drilling Status (`FIN-R4`, `#169`)**: Marked `modifying_factors` provenance as `"derived"` only when **all** factors are explicit overrides, `"partially_verified"` when mixed (listing default factors in `missing_inputs`), and `"default_unverified"` when none; marked `Drilling Techniques & Survey Control` as `"Partial"` without explicit drilling method/survey evidence.
- **Reconciliation Source Normalization & Non-PSD Rejection (`FIN-R6`, `FIN-R7`, `#169`)**: Normalized `source_type` on write and reused `is_comparable_mine_survey_record` in `reconciliation_service.py`; rejected non-PSD correlation matrices (`min(eigvalsh) <= 1e-8`) in `run_monte_carlo` with `INVALID_CORRELATION_MATRIX` instead of silently repairing them. Added `aisc_note` clarifying legacy lifecycle cost scope (`FIN-05`).

### Testing
- Added `backend/tests/test_fourth_audit_wave13_finance_and_compliance.py` covering `FIN-R1`–`FIN-R7`.

## [2.24.0] — 2026-12-24 (Fourth Deep Audit Wave 12: Pinned Precedence, Valuation Exposure, Shift Validator & Granularity)

### Fixed
- **Pinned & Partial-Pin Precedence Validation (`PROD-R1`, `#168`)**: Moved `PrecedenceRule` loading and pinned area/vertical precedence validation above the `PINNED_ONLY` early return; enforced `max_possible_by_req = orig_total - pinned_after_req` for both area-level and vertical slice ordering; kept `valid_prec_rules` active even when the successor area is fully pinned and included pinned successor vertical requirements in Constraint C.
- **Horizon Ambiguity Guard & Cross-Site Validation (`PROD-R2`, `PROD-R4`, `#168`)**: Moved overlapping `HorizonTarget` ambiguity detection above the `PINNED_ONLY` early return so fully-pinned schedules cannot bypass `AMBIGUOUS_HORIZON_TARGETS`; validated `PlanningHorizon.site_id == config.site_id` (`INVALID_PLANNING_HORIZON`).
- **Valuation & Mass-Balance Evidence Exposure (`PROD-R3`, `#168`)**: Exposed `valuation_source`, `mass_conservation_verified`, `opening_tonnes`, `unmined_closing_tonnes`, and `total_penalty` in `/optimization/run-full`, async job requests/results (`job_manager.py`), and compact inline badges in `ScheduleGanttPanel.jsx`.
- **Shift Candidate Validator Parity (`SHIFT-R1`, `#168`)**: Passed `(period.start_datetime, period.end_datetime)` into `has_valid_qualification` (eliminating `AttributeError: 'Period' object has no attribute 'tzinfo'`); added equipment maintenance window checks, non-working/maintenance/>24h checks, general-pool (`crew_id=None`) alignment, and full fatigue parity (min rest, consecutive shifts, consecutive nights, rolling 7-day hours).
- **Long-Period Shift Staffing Guard (`SHIFT-R2`, `#168`)**: Excluded working periods exceeding `24.0 h` from shift staffing variable creation and returned `INVALID_CALENDAR_GRANULARITY` when no shift-scale working periods remain.

### Testing
- Added `backend/tests/test_fourth_audit_wave12_prod_and_shift.py` covering `PROD-R1`–`PROD-R4` and `SHIFT-R1`–`SHIFT-R2`.

## [2.23.0] — 2026-12-24 (Fourth Deep Audit Wave 11: Flexible Calendar Integrity & Cross-Service Selection)

### Fixed
- **Immutable Origin-Anchored Date Arithmetic (`CAL-01`, `#167`)**: Replaced chained boundary clamping with `_advance_from_origin(origin, gran, step_index)` across `generate_flexible_calendar` (including per-segment `Hybrid` calendars) and `split_period`, preventing Jan 31 and Feb 29 anchor drift and ensuring Jan 31–Jan 31 quarter splits emit exactly 4 children.
- **Period-Reference Preflight & 409 Conflict Handling (`CAL-02`, `#167`)**: Added `assert_periods_unused` checking all 8 period-referencing tables (`Task`, `ShiftAssignment`, `ResourcePeriodParameters`, `HorizonTarget`, `ActualProductionRecord`, `InventoryBalance`, `FlowResult`, `WashPlantOperatingPoint`) and mapped `PeriodInUseError` / `IntegrityError` to HTTP `409 Conflict` across split, merge, and delete routes.
- **Split Flag Recomputation & Heterogeneous Merge Guard (`CAL-03`, `#167`)**: Recomputed split child `is_working_period`/`is_maintenance_window` flags from calendar template (`working_days_of_week`, `non_working_dates`, `maintenance_dates`) + parent override; refused merging periods with mixed flags (`422`) unless `allow_heterogeneous=True`.
- **Exact Contiguity & DST-Aware Durations (`CAL-04`, `CAL-05`, `CAL-06`, `#167`)**: Enforced exact `0s` gap/overlap contiguity in `merge_periods`; validated IANA timezones via `zoneinfo.ZoneInfo` and computed true UTC elapsed hours across DST transitions (`America/New_York` 2026-03-08 01:30–13:30 = `11.0 h`); rejected overlapping manual `POST`/`PUT` periods with HTTP `409`.
- **Single-Calendar Selection Across Optimizers & Budget (`CAL-07`, `CAL-08`, `CAL-09`, `#167`)**: Made `production_optimizer.py` and `schedule_engine.py` honor `config.calendar_id` (site-checked, else site default); made `budget_service.py` fail closed (`MIXED_CALENDAR_SCHEDULE`) on mixed-calendar schedules or disclose excluded tasks & set `is_bankable=False` when `calendar_id` is explicit; added `calendar_id` to `FlowOptimizeRequest` and made `material_flow_optimizer.py` infer task calendar first and fail closed (`VALIDATION_ERROR`) on mixed/out-of-calendar tasks.
- **Calendar Week Labels & Frontend Race/Delete Guards (`CAL-10`, `UI-R3`, `#167`)**: Honored `week_start_day` in `week_bucket_label`; added `AbortController` + request sequence + error toast in `ProjectSetupModal.jsx` `loadCalPeriods` and confirmation dialog (warning when deleting default calendar).

### Testing
- Added `backend/tests/test_fourth_audit_wave11_calendars.py` (`CAL-01`–`CAL-10`) and `frontend/src/__tests__/Wave11CalendarUI.test.jsx` (`CAL-10`/`UI-R3`).

## [2.22.0] — 2026-12-24 (Fourth Deep Audit Wave 10: Auth Proxy Cookie Path, Tenant Guard Relationships, Atomic Rotation & Limiter)

### Fixed & Hardened
- **Refresh Cookie Proxy Path (`SEC-R1`, `#166`)**: Changed `REFRESH_COOKIE_PATH` default from `"/auth"` to `"/"` (env-configurable via `REFRESH_COOKIE_PATH`) in `auth_router.py` so browsers include the httpOnly refresh cookie on `/api/auth/token/refresh` and `/api/auth/logout` requests through Vite/nginx reverse proxies.
- **Tenant Guard Relationship Inspection (`SEC-R2`, `#166`)**: Extended `tenant_guard.py` `before_flush` to inspect already-loaded ORM relationship targets via `sa_inspect(obj).dict` (without triggering lazy loads) and added an `after_flush` listener inside the same transaction re-verifying all populated scalar FKs after relationship synchronization.
- **Atomic Refresh Rotation & Reuse Revocation (`SEC-R3`, `#166`)**: Replaced check-then-write JTI rotation with an atomic conditional SQL `UPDATE ... WHERE session_id = :sid AND refresh_token_jti = :old_jti AND revoked_at IS NULL`; replay/reuse revokes the session family, logs `token_refresh_reuse_detected`, clears the cookie, and returns 401.
- **Annotation Entity Link Validation (`SEC-R4`, `#166`)**: Added `_validate_entity_link` across `create_annotation`, `update_annotation`, and `link_to_entity` rejecting unknown entity types (`422`), paired-field mismatches (`422`), and nonexistent/dangling entity IDs (`404`); stopped `create_borehole_labels` from attaching empty-string links.
- **SQLite Rate Limiter Lock & Fail-Closed Option (`SEC-R5`, `#166`)**: Removed the silent `BEGIN IMMEDIATE` exception swallow and serialized SQLite DB rate-limiting with a real cross-process OS file lock (`msvcrt.locking` on Windows, `fcntl.flock` on POSIX); fails closed with HTTP `503` when `REQUIRE_DISTRIBUTED_RATE_LIMIT=true`.
- **Cookie Origin/CSRF Verification (`SEC-R6`, `#166`)**: Added `_verify_cookie_origin` rejecting cross-site `Origin`/`Referer` headers (`403`) on cookie-authenticated `/auth/token/refresh` and `/auth/logout` requests.

### Testing
- Added `backend/tests/test_fourth_audit_wave10_auth_and_tenant.py` covering `SEC-R1`–`SEC-R6`.
- Updated `test_wave6_reaudit_security_deps_obs.py` (`Path=/`) and `test_annotation_service.py` (same-site link resolution mock).

## [2.21.0] — 2026-12-24 (Third Deep Audit Wave 9: CI Provenance, Compose Posture, Multi-Worker Observability & Release Hygiene)

### Fixed & Hardened
- **CI Lockfile & Release Provenance (`SEC-08`, `#156`)**: Pinned `ruff==0.17.8`, `mypy==2.5.0`, `pip-audit==2.10.1`, and `uv==0.14.0` in `.github/workflows/ci.yml` and added semantic `uv pip compile` lock verification; restricted `.github/workflows/release.yml` workflow-level permissions to `contents: read` (job-level `contents: write`, `checks: read`) and added a gate requiring green `backend` and `frontend` CI check runs on the tagged commit before publishing.
- **Base Docker Compose Hardening (`SEC-08`, `#156`)**: Removed hardcoded default database password from `docker-compose.yml` (enforcing `${POSTGRES_PASSWORD:?...}` and `${SECRET_KEY:?...}`), defaulted `ENVIRONMENT` to `production`, and explicitly set `ALLOW_PUBLIC_REGISTRATION: "false"`.
- **Multi-Worker Observability & Prometheus Endpoint (`SEC-08`, `#156`)**: Added Redis-backed multi-worker counter aggregation (with graceful in-process fallback and 30 s retry cooldown) in `observability.py`; added admin-gated Prometheus text-format `GET /health/metrics`; instrumented missing `solver_infeasible_total` events in `production_optimizer.py`, `material_flow_optimizer.py`, and `shift_scheduling_service.py`.
- **Version Hygiene (`#156`)**: Synchronized `frontend/package.json` version with `VERSION` (`2.21.0`) and regenerated `docs/API_DOCUMENTATION.md`.

### Testing
- Added `backend/tests/test_third_audit_wave9_observability_and_hygiene.py` covering CI/release/compose hardening, Redis-fallback Prometheus metrics, admin gating on `/health/metrics`, and `frontend/package.json` version parity.

## [2.20.0] — 2026-12-24 (Third Deep Audit Wave 8: Auth Cookies, Atomic Rate Limiter, Raster Staging & Frontend Hardening)

### Fixed & Hardened
- **Cookie-Only Refresh & Expired-Access Logout (`SEC-05`, `#155`)**: Removed `refresh_token` from `/auth/token` and `/auth/token/refresh` JSON responses and removed the JSON-body refresh fallback; cleared the httpOnly cookie on refresh failures (via `JSONResponse` so `Set-Cookie` is preserved); enabled `/auth/logout` to revoke sessions and clear the cookie using either an access token or the refresh cookie (even when the access token is expired); skipped the 401→refresh retry loop on `/auth/logout` in `frontend/src/services/api.js`.
- **Atomic Multi-Worker Rate Limiter & Redis Retry Cooldown (`SEC-06`, `DEL-01`, `#155`)**: Added a 30 s retry cooldown in `_get_redis` instead of permanently caching connection failures; serialized DB fallback via `pg_advisory_xact_lock` on PostgreSQL and `BEGIN IMMEDIATE` on SQLite; added periodic global pruning of expired `auth_rate_limit_events`.
- **Staging-First Raster Validation & Unified Limits (`SEC-07`, `#155`)**: Enforced allowlisted extensions and unified `50,000,000` pixel / `16,384` px / `16`-band limits across raster uploads; staged and validated files with `rasterio` in a temporary directory before moving into site storage (guaranteeing cleanup on error). Verified PyPI Pillow `13.0.0` remains the latest release (`CVE-2026-137940` expiry-bounded allowlist retained until `2027-02-01`).
- **Frontend Security, Abort & Resilience (`UI-01`–`UI-04`, `#155`)**: Switched `Viewport3DPanel.jsx` aerial raster fallback from `localStorage.getItem('token')` to `getAccessToken()` + `credentials: 'include'`; namespaced saved camera views by `${userId}` in `workspaceStore.js` (purging legacy global key and clearing on logout); forwarded `AbortSignal` across all `budgetAPI` endpoints and `BudgetingPanel.jsx` actions.

### Testing
- Added `backend/tests/test_third_audit_wave8_auth_limiter_raster.py` (`SEC-05`, concurrent DB fallback `SEC-06`/`DEL-01`, staging cleanup `SEC-07`) and updated `test_milestone1_foundation.py` for cookie-only refresh.
- Added `frontend/src/__tests__/Wave8SecurityAndAbort.test.jsx` covering cross-user saved-view isolation (`UI-02`), `budgetAPI` `AbortSignal` forwarding (`UI-03`), and runtime `React.lazy`/`Suspense` + `ErrorBoundary` checks (`UI-04`).

## [2.19.0] — 2026-12-24 (Third Deep Audit Wave 7: Budget, Valuation, Reconciliation & Compliance)

### Fixed
- **Single-Calendar Elapsed-Time Discounting & Bankability (`FIN-01`, `FIN-02`, `FIN-06`, `FIN-10`, `#154`)**: Scoped `budget_service.py` strictly to one calendar (schedule tasks' calendar or site default via `get_default_calendar`) and discounted cashflows in both deterministic DCF and Monte Carlo using true elapsed years `(period.start_datetime - t0) / 365.25d`; required positive `ShiftAssignment` hours across **every** active production period for `labor_modeled` bankability; tracked unresolvable/unclassified task material separately as `unknown_material_tonnes` marking valuations non-bankable rather than defaulting to zero-revenue waste at 2.30 density; partitioned `compare_scenarios` into `bankable_scenarios` and `non_bankable_scenarios` so synthetic valuations never outrank bankable schedules.
- **Lognormal Monte Carlo, Breakeven Royalty & Shared Actuals Basis (`FIN-03`, `FIN-04`, `FIN-05`, `#154`)**: Switched Monte Carlo price/opex/CAPEX multipliers to positive mean-preserving lognormal factors with explicit `clip_counts` disclosure; added shared `is_comparable_mine_survey_record` helper in `reconciliation_service.py` excluding stockpile/rehandle nodes from mine survey actuals and comparing `plant_feed` actuals strictly against coal tonnes; fixed `breakeven_price` royalty double-counting (`non_royalty_cost_per_saleable_t / (1 - royalty_rate)`) and surfaced `all_in_lifecycle_cost_per_saleable_t`.
- **Compliance Strict Booleans, Provenance & QA/QC Split (`FIN-07`, `FIN-08`, `FIN-09`, `#154`)**: Switched `compliance_report_service.py` to shared `parse_strict_bool`; persisted per-factor `modifying_factors_source` (`default` vs `user_override`) in `seam_modeling_service.py` and flagged unoverridden defaults as `default_unverified`; split collar presence from assay QA/QC fields (`Partial` when collars exist without configured assay quality fields).

### Testing
- Added `backend/tests/test_third_audit_wave7_budget_and_compliance.py` covering `FIN-01`–`FIN-10`; aligned `test_wave4_reaudit_budget_and_compliance.py` oracles to exact elapsed-time discounting.

## [2.18.0] — 2026-12-24 (Third Deep Audit Wave 6: Material Flow, CHPP, Quality & Stockpile)

### Fixed
- **Canonical Quality Basis Safety & NaN Rejection (`FLOW-05`, `FLOW-06`, `FLOW-07`, `#153`)**: Hardened `canonical_quality.py` (`is_finite_number`, `resolve_quality_field_value`) to reject `NaN`/`Inf` and conflicting analytical bases (`ADB`/`ARB`/`DB`/`DAF`) without cross-pulling explicit basis requests; updated `quality_service.py` (`calculate_incremental_blend_with_coverage`, finite validation in blends and `evaluate_constraints` so `NaN` fails compliance); exposed `field_coverage` and `partial_fields` on `POST /quality/blend`.
- **Stockpile Zero Capacity & Staged Stockpile Coverage / Period-End (`FLOW-02`, `FLOW-08`, `FLOW-09`, `#153`)**: Replaced truthiness capacity checks with explicit `is not None` in `stockpile_service.py` and `staged_stockpile_service.py` so explicit `0.0` means zero capacity; propagated cumulative assay `field_coverage` into staged pile `quality_met` evaluation; fired `period_end` switching independently of target tonnage with an under-target warning.
- **CHPP Bypass Validation & Shared Feed-Quality Adjustment (`FLOW-04`, `FLOW-12`, `#153`)**: Validated finite in-range bypass ash/CV overrides and gated `is_physically_valid` on total ash/energy balance residuals in `chpp_circuit_service.py`; extracted shared `adjust_wash_for_feed_quality` helper used identically by both `chpp_circuit_service.py` and `material_flow_optimizer.py`.
- **Material Flow MILP Hardening (`FLOW-01`, `FLOW-03`, `FLOW-10`, `FLOW-11`, `S-5`, `#153`)**: Switched `material_flow_optimizer.py` to `parse_strict_bool` (`S-5`) and default calendar lookup via `get_default_calendar`; penalized unmeasured flow even when **all** incoming streams miss a soft quality field (`FLOW-01`); added explicit CHPP reject flow variables (`wp_rej_arc`) routed to reject/dump destinations (`FLOW-03`); excluded unmeasured streams on partial hard rules while preserving `VALIDATION_ERROR` on all-missing hard rules (`FLOW-06`); refused silent `BIG_M` plant capacity unless `allow_unlimited_plant_capacity=True` (`FLOW-10`); itemized and summed all MILP penalty terms (`quality`, `order_shortfall`, `unrouted`, `inventory_holding`) in `total_penalty`, `penalty_breakdown`, and `DecisionExplanation` (`FLOW-11`).

### Testing
- Added `backend/tests/test_third_audit_wave6_flow_chpp_quality.py` covering `FLOW-01`–`FLOW-12` and `S-5`.

## [2.17.0] — 2026-12-24 (Third Deep Audit Wave 5: Production Optimizer & Shift Scheduling)

### Fixed
- **Production Optimizer Valuation & Discounting (`PROD-01`, `PROD-02`, `PROD-06`, `#152`)**: Removed monetary priority bonus from waste slices so waste is never mined solely for priority points; applied period discount factors consistently to net cashflow `(revenue - cost) * discount`; replaced truthiness fallbacks (`or 100.0`) with explicit `is not None` checks for `chpp_yield_pct`, `target_total_tonnes`, and `min_completion_pct`.
- **Pinned Precedence, Target Excess & Strict Classification (`PROD-03`, `PROD-04`, `PROD-05`, `PROD-07`, `S-5`, `#152`)**: Added shared `backend/app/services/material_classification.py` (`parse_strict_bool`, `classify_task_is_coal`) so string `"false"` tags classify as waste rather than coal; enforced strict prior-period lags, vertical slice order over pre-pin snapshots, and pinned successor validation including fully-pinned predecessors; accounted for pinned excess/shortfall in both MILP and `PINNED_ONLY` target penalty reporting (`total_penalty` & `mass_conservation_verified`); defaulted `mass_conservation_verified` to `False` on early failure returns.
- **Schedule Calendar Selection Plumbing (`PROD-08`, `#152`)**: Added `calendar_id` selection through `ProductionScheduleConfig`, `schedule_engine.py`, `optimization_router.py`, and `schedule_router.py` to support flexible multi-granularity calendars end-to-end.
- **Shift Scheduling Fatigue, Reassignment, Tokens & Fixed Epoch (`SHIFT-01`–`SHIFT-05`, `#152`)**: Classified shift-scale periods individually so long roll-up periods never disable fatigue constraints; scoped contiguous shift burst rules to temporally contiguous runs (gap ≤ 24 h); routed manual `/assignments/{id}/reassign` through shared `validate_assignment_candidate` updating `crew_id` and `planned_productive_hours`; restricted roster patterns to `ALLOWED_SHIFT_TOKENS` fail-closed; added persisted `RosterTemplate.roster_epoch_date` (Alembic migration `f6a0d1e5b4c7`) with fixed `2026-01-01` default epoch preventing cycle phase drift across query windows.

### Testing
- Added `backend/tests/test_third_audit_wave5_prod_and_shift.py` covering `PROD-01`–`PROD-07` and `SHIFT-01`–`SHIFT-05`, and passed explicit `roster_epoch_date` in Milestone 4 4-panel rotation tests.

## [2.16.0] — 2026-12-24 (Wave 4: Flexible Multi-Granularity Schedule Calendar)

### Added
- **Multi-Granularity Calendar Schema & Migration (`#151`)**: Extended `Calendar` (`is_default`, `fiscal_year_start_month`, `week_start_day`, `timezone`, `calendar_config`) and `Period` (`group_quarter`, `group_year`, `period_granularity`) via linear Alembic migration `e5f9c0d4a3b6`.
- **Exact Calendar Arithmetic & Hybrid Engine (`calendar_service.py`, `#151`)**: Implemented true calendar math (`calendar.monthrange`) supporting `Shift`, `Day`, `Week`, `Fortnight`, `Month` (exact 28/29/30/31d leap-year aware), `Quarter` (fiscal year offset), `SemiAnnual`, `Year` (365/366d), `Custom` intervals or explicit periods, and contiguous `Hybrid` multi-resolution segments with zero gaps/overlaps.
- **Full Calendar CRUD, Default, Split & Merge API (`calendar_router.py`, `#151`)**: Added `GET /calendar/site/{site_id}/default`, `PUT /calendar/{calendar_id}`, `DELETE /calendar/{calendar_id}` (409 when referenced by tasks), `POST /calendar/{calendar_id}/periods`, `PUT`/`DELETE /calendar/periods/{period_id}`, `POST /calendar/{calendar_id}/periods/{period_id}/split`, and `POST /calendar/{calendar_id}/periods/merge`.
- **Flexible Calendar Builder UI (`ProjectSetupModal.jsx`, `workspaceStore.js`, `api.js`, `#151`)**: Added one-click presets (*14d Shifts*, *12M Monthly*, *5Y Quarterly*, *10Y LOM Hybrid*), fiscal year start month, week start day, working-day pills, interactive Hybrid segment builder, default star toggle, delete, and expandable Period Editor with inline Work/Maint toggles, Split, and Merge. Added `activeCalendarId` to `SITE_SCOPED_RESET_KEYS`.

### Testing
- Added `backend/tests/test_wave4_flexible_calendar.py` covering exact monthly/leap-year durations, fiscal quarters, semi-annual, yearly, fortnight, contiguous Hybrid multi-resolution, Split/Merge conservation, and atomic default switching.

## [2.15.0] — 2026-12-24 (Third Deep Audit Wave 3: Pit Optimizer, Block Model, Kriging & Linked CAD Holes)

### Fixed
- **Pit Optimizer Waste Duration, Schedule & Validation (`GEO-01`, `#150`)**: Replaced either/or coal/waste duration with shared total-material throughput (`coal_t + waste_bcm * 2.30`) in both best-case and worst-case NPV loops (`capacity_basis: "total_material_mtpa"`), replaced 65/35 interpolation with a feasible bench-lag pushback schedule bounded in `[worst_case_npv, best_case_npv]`, and rejected empty/non-finite/out-of-range `revenue_factors` upfront.
- **Block Model NaN Cutoff & Stale Primary Grade (`GEO-02`, `GEO-03`, `S-6`, `#150`)**: Cloned `quality_vector` before reassignment for reliable SQLAlchemy dirty tracking, refreshed `primary_value` on re-estimation and cleared it to `None` when unestimated/non-finite, and enforced strict finite evaluation on requested `cutoff_field` (no rescue by unrelated finite quality fields).
- **Gap-Flushing & 3D Trace Compositing (`GEO-04`, `#150`)**: Flushed compositing buckets on depth gaps and seam changes, and interpolated true 3D `(x, y, z)` sub-segment midpoints from `Borehole3DTrace` / collar `(azimuth, dip)`.
- **3D Rotated Anisotropy API (`GEO-05`, `#150`)**: Added typed `(sx, sy, sz)` anisotropy and compass `azimuth_deg` (plus `seam_domain` & `composite_length_m`) across `VariogramParams`, `EstimationConfig`, `EstimateGradesRequest`, and unified `_transform_aniso` across 3D/2D kriging and local neighborhood search.
- **Linked CAD Holes & Net Area (`GEO-06`, `#150`)**: Added `StringType.HOLE` and nullable `parent_string_id` self-FK on `CADString` (Alembic migration `d4e8b9c3f2a5`), linked boolean holes to their exterior parents, subtracted linked holes in `calculate_area()`, unified `area_ha == total_area_ha`, and returned full multi-component/hole payloads from `POST /strings/boolean`.
- **Triangulation Fallback Errors (`surface_tools_service.py`, `#150`)**: Logged CDT/Delaunay fallback exceptions instead of swallowing them silently and raised `ValueError` when no strategy conserves polygon area.

### Testing
- Added `backend/tests/test_third_audit_wave3_geology_pit_cad.py` covering `GEO-01`–`GEO-06`.

## [2.14.0] — 2026-12-24 (Third Deep Audit Wave 2: Bench-Above-Terrain Fix & Haul Ramp Overhaul)

### Fixed
- **Default Downward Pit Projection & Validation (`Sec 2`, `#149`)**: Changed default `direction` to `"down"` (excavate down from crest) across `pit_design_router.py`, `pit_design_service.py`, and `MineDesignPanel.jsx` (with `"Up from Toe (Pushback / Fill)"` second) and rejected invalid directions.
- **Per-Vertex Terrain Sampling & Monotonic Clamping (`Sec 2`, `#149`)**: Replaced scalar mean `base_z` with per-vertex `query_elevation()` draping; rewrote `_clamp_ring_to_terrain` to clamp both `"down"` and `"up"` modes strictly at/below local terrain without `+0.5 m` air offsets, terminating `"up"` projection cleanly upon reaching daylight; dropped out-of-coverage triangles so zero air triangles are emitted.
- **Pinch-Out Reporting & Berm-Ring Frustum Volume (`S-4`, `#149`)**: Stopped silently skipping collapsed berms and reported true `benches_projected`, `requested_benches`, `pinched_out`, and full `geometry_audit`; fixed frustum volume pairing to use `berm_{b-1}.area` with `face_b.area` for multi-bench pits.
- **Haul Ramp Clamping & Compliance Gate (`GEO-07`, `#149`)**: Removed artificial `+0.4/+0.5 m` air offsets, smoothly interpolated the spiral centerline between start and end rings (eliminating artificial berm kinks), clamped ramp vertices to local terrain in both directions, and gated `HAUL_ROAD` emission on grade, minimum turning radius, and terrain clearance compliance.

### Testing
- Added `backend/tests/test_third_audit_wave2_bench_and_ramp.py` covering flat/sloping/small-TIN terrain clipping, exact `537.0 BCM` pinch-out, exact 3-bench berm frustum oracle, and negative ramp rejection.

## [2.13.0] — 2026-12-24 (Third Deep Audit Wave 1: Model-Level Tenant Isolation & Security Core)

### Fixed & Hardened
- **Fail-Closed Model-Level Tenant Guard (`SEC-04`, `#148`)**: Added `backend/app/services/tenant_guard.py` with a startup-introspected Table-to-Site ownership graph across all ORM tables (preferring non-nullable FK chains), `verify_all_tables_mapped()` asserted in FastAPI lifespan, `Session.before_flush` write/update/delete ownership and dynamic **all-ForeignKey** same-site integrity checks (closing all 22 previously unmapped ORM FKs including `parent_horizon_id`, `activity_id`, `operating_resource_id`, `predecessor_activity_id`, `successor_activity_id`), and `Session.do_orm_execute` read-isolation loader criteria.
- **JSON Content-Type Suffix Bypass (`SEC-01`, `#148`)**: Replaced literal `"application/json"` substring matching in `enforce_site_scope` with `_is_json_media_type()` handling `application/json`, `application/*+json`, and `*/json` media types (case-insensitive, parameter-stripped) and failing closed with HTTP 400/422 on malformed JSON.
- **CAD String Alias Isolation (`SEC-02`, `#148`)**: Mapped `string_id_1`/`string_id_2` in `security.py` and enforced same-site ownership on `intersections`, `boolean`, `merge`, `create_string`, and `drape_string_to_surface`.
- **Annotation Entity Route Allowlist (`SEC-03`, `#148`)**: Added `ALLOWED_ANNOTATION_ENTITY_TYPES` allowlist and `resolve_annotation_entity_site()` covering `resource` and all site-owned entities, site-scoped `GET`/`DELETE /annotations/entity/{type}/{id}`, and validated `POST /annotations/batch/boreholes` (`S-3`).
- **Sibling Cross-Tenant Bypasses (`S-1`, `S-2`, `S-3`, `#148`)**: Enforced `<site_id>/...` path ownership across all 12 path-based endpoints (plus image preview and `output_path`) in `raster_router.py`, validated `from`/`to` layout node IDs and `allowed_material_types` in `flow_router.py`, validated `default_site_id` in `settings_router.py`, and site-scoped `GET /calendar/calendars`.

### Testing
- Added `backend/tests/test_third_audit_wave1_tenant_isolation.py` covering `SEC-01`–`SEC-04`, `S-1`–`S-3`, ownership graph completeness, and direct `before_flush` FK enforcement.

## [2.12.0] — 2026-12-23 (Wave 6 Re-Audit: Security, Hash-Locked Py3.12 Deps, Observability & Static Typing CI)

### Fixed & Hardened
- **Atomic Multi-Worker Auth Rate Limiting & Audit Redaction (`#48`, `#140`)**: Added `AuthRateLimitEvent` ORM table + Alembic migration `c3f7a8b2e1d4`, upgraded `AuthRateLimiter` with atomic `check_and_record()` supporting Redis Lua scripts, shared DB transactions, and single-lock in-memory fallback, layered per-IP / account+IP / account-wide login throttles, added `resolve_client_ip()` honoring `X-Forwarded-For` strictly from `TRUSTED_PROXY_IPS` when `TRUST_PROXY_HEADERS=true`, and sanitized `AuditLogger` details to redact secrets/tokens and hash raw `session_id` values (`sha256_ref:*`).
- **Reproducible Hash-Locked Python 3.12 Dependencies (`#49`, `#140`)**: Added `redis>=5.0.0`, generated a full transitive Linux x86_64 Python 3.12 `backend/requirements.lock` (71 packages, 2,059 SHA-256 hashes), upgraded `backend/Dockerfile` and `.github/workflows/ci.yml` to Python 3.12 with `--require-hashes -r requirements.lock`, and added a CI lockfile-freshness gate.
- **Pillow `CVE-2026-137940` Mitigation & Untrusted Image Validation (`#50`, `#140`)**: Enforced `PILImage.MAX_IMAGE_PIXELS = 50_000_000`, added magic-byte/dimension/mode verification in `validate_untrusted_image_bytes` prior to raster ingestion, verified `ImageMath` is unused across the codebase, and added a blocking `pip-audit` CI check with an expiring review date (`2027-02-01`) for `CVE-2026-137940`.
- **Release Workflow Tag Ref & Main-Ancestry Gate (`#51`, `#140`)**: Passed explicit `ref:` to `actions/checkout@v4` on `workflow_dispatch` in `.github/workflows/release.yml`, validated semver tag format, and enforced `git merge-base --is-ancestor` against `origin/main`.
- **Secret Entropy Enforcement & Deployment Posture (`#52`, `#140`)**: Added Shannon entropy & unique-character validation (`>= 32` chars, `>= 12` distinct chars, `>= 3.0` bits/char) in `auth_service.py` for production signing keys, removed the hardcoded fallback secret from `docker-compose.yml`, cleared placeholder credentials in `.env.example`, and expanded `SECURITY.md` with rotation, multi-worker, proxy, and cookie guidance.
- **`httpOnly` Refresh Cookies, In-Memory Access Tokens & CSP (`#53`, `#140`)**: Delivered refresh tokens via `HttpOnly; SameSite=Lax; Path=/auth` cookies (`Secure` in production), migrated the frontend Axios client and `AuthContext` to hold short-lived access tokens strictly in memory (purging legacy `localStorage` keys), updated `Viewport3DPanel` raster preview fetches to use `getAccessToken()` + `credentials: 'include'`, added `frame-src 'self'` to `frontend/nginx.conf` CSP, and installed a safe unhandled exception handler returning only `correlation_id` (no tracebacks).
- **Observability, Correlation IDs & Enriched Readiness (`#54`, `#140`)**: Added `backend/app/services/observability.py` (`X-Correlation-ID` middleware, structured JSON domain events, thread-safe metrics registry), enriched `/health/ready` to verify database, OR-Tools solver, and optional Redis connectivity, exposed metrics on `/health/detailed`, and instrumented cross-site denials, rate-limits, non-bankable valuations, incomplete compliance drafts, solver infeasibility/fallbacks, and mass-balance errors.
- **Scoped `mypy` Static Typing in CI (Section 5, `#140`)**: Fixed all 6 baseline typing errors across `budget_service.py`, `stockpile_service.py`, `compliance_report_service.py`, and `security.py`, and enabled a blocking scoped `mypy` check over critical security and solver services in `.github/workflows/ci.yml`.

### Testing
- Added `backend/tests/test_wave6_reaudit_security_deps_obs.py` covering `#48`–`#54` and CI/Dockerfile lockfile parity.
- Updated `frontend/src/__tests__/P1AFrontendHardening.test.jsx` to verify in-memory-only access tokens with zero `localStorage` token persistence.

## [2.11.0] — 2026-12-23 (Wave 5 Re-Audit: Frontend State Isolation, Exports, Print Modal & 3D Lazy Split)

### Fixed
- **Site, User & Role Switch Reset (`#40`, `#47`, `#139`)**: Replaced fake keys in `workspaceStore.resetSiteScopedState` with `createSiteScopedDefaults()` / `SITE_SCOPED_RESET_KEYS` covering every real site-scoped field (`customHeatmapData`, `activeContours`, `clippingBox`, `inspectedBoreholeId`, `cursorCoords`, `sectionLine`, `snapIndicator`, `measurePoints`, `layers`, `sceneCatalog`, `hiddenSurfaceIds`, etc.); updated `SiteContext` to reset store state and persisted site ID on logout, user switch, and role change; cleared all local 3D scene/texture/HUD state in `Viewport3DPanel` immediately on site or user/role change.
- **Gantt Quality Slice Lookup (`#41`, `#139`)**: Resolved task slice metadata in `ScheduleGanttPanel` via `kpi_tags.slice_index` (instead of top-level `t.slice_index` falling back to `slices[0]`), and marked unmatched multi-slice tasks as `Unknown` compliance rather than misreporting slice 0 grades.
- **Authenticated DXF/STR Exports (`#42`, `#139`)**: Replaced bare unauthenticated `<a href>` export links in `ImportExportModal` with Bearer-authenticated blob downloads via `cadStringAPI.downloadSiteExport`, honored layer filters and `Content-Disposition` filenames, and surfaced export errors across `ImportExportModal`, `WorkspaceRibbon`, and `CadDraftingPanel` instead of swallowing failures.
- **In-App Printable Report Modal (`#43`, `#139`)**: Added `ReportPrintModal` (sandboxed `<iframe srcDoc>` without `allow-scripts`, loading state, error + Retry, reliable `contentWindow.print()` and HTML download) and wired it into `BudgetingPanel` and `AdminPanel`, replacing unreliable `window.open(..., 'noopener,noreferrer')` blob popups.
- **Auth Network Outage Recovery UI (`#44`, `#139`)**: Updated `AuthContext.refreshUser` and exported `ProtectedRoute` in `App.jsx` to render an accessible outage/retry screen when a preserved token encounters a transient 5xx/network error instead of silently redirecting to `/login`.
- **Budget Request Race Guards (`#45`, `#139`)**: Added `AbortController` + per-site/per-request sequence tokens in `BudgetingPanel` (with `config.signal` forwarded in `budgetAPI`), guaranteed busy-flag clearing on empty/switched sites, and disabled cross-site submit actions until active site context loads.
- **Stationary Pointer HUD Invalidation (`#46`, `#139`)**: Exported `PointerCoordinateTracker` and added `invalidationKey` tracking over layers, hidden surfaces, clipping, section planes, snap state, exaggeration, and scene revisions so HUD coordinates refresh even when the pointer and camera are stationary.
- **3D & Studio Bundle Code-Splitting (`#47`, `#139`)**: Lazy-loaded `Viewport3DPanel` and secondary workbench panels via `React.lazy` + `Suspense` inside `WorkspaceDock.jsx` with context-keyed `ErrorBoundary` isolation, splitting Three.js/R3F out of the `WorkspacePage` entry chunk.

### Testing
- Updated `frontend/src/__tests__/P1AFrontendHardening.test.jsx` to verify every real `SITE_SCOPED_RESET_KEYS` field.
- Added `frontend/src/__tests__/Wave5FrontendHardening.test.jsx` covering all 8 findings (`#40`–`#47`), including stationary-pointer HUD invalidation, site/user/role reset, Gantt `kpi_tags.slice_index`, authenticated export errors, `ReportPrintModal`, outage recovery UI, budgeting race guards, and `ErrorBoundary` isolation.

## [2.10.0] — 2026-12-23 (Wave 4 Re-Audit: Budget Financial Rigor & Compliance Report Integrity)

### Fixed
- **Calendar-Aligned Budget Indexing & CAPEX Validation (`#1`, `#138`)**: Preserved all leading idle/pre-strip calendar periods (`0..last_active_idx`) with explicit `calendar_period_index` discounting in `BudgetService`, validated non-negative CAPEX period indices/amounts/useful lives, and explicitly flagged out-of-horizon CAPEX items (`OUT_OF_HORIZON_CAPEX` + `excluded_out_of_horizon_capex`) instead of silently dropping them.
- **Non-Bankable Levelized Timing & Unstaffed Labor Disclosures (`#2`, `#3`, `#138`)**: Tagged `ActivityArea`-levelized valuations as `is_bankable: false` (`illustrative_levelized_non_bankable`), flagged zero-shift-assignment budgets with `UNSTAFFED_LABOR_ASSUMPTION` and `labor_cost_modeled: false`, and surfaced valuation notices across JSON, CSV, HTML, and multi-scenario comparisons.
- **Strict Budget Parameter Validation (`#4`, `#138`)**: Removed silent `10%` CHPP yield flooring and clamped parameter overrides across `BudgetService` and `budget_router.py`; out-of-range rates (`chpp_yield_pct` outside `(0, 100]`, negative volatilities, invalid correlations/iterations) now fail closed with `ValueError` / HTTP `422`.
- **Depreciation Schedule, Tax-Loss Carry-Forward & Aligned Monte Carlo (`#5`, `#7`, `#138`)**: Replaced placeholder `0.25 * capex` tax deductions with straight-line CAPEX depreciation (configurable `useful_life_periods`, default `round(periods_per_year * 5)`) and cumulative tax-loss carry-forward pooling in both deterministic cashflow passes and vectorized Monte Carlo simulations; removed silent MC volatility floors and aligned physical yield bounds `[0.0, 1.0]` with unrounded period inputs so zero-volatility MC reproduces deterministic NPV identically.
- **Single-Basis Actuals Filtering, Strict Booleans & Consistent Density (`#6`, `#8`, `#138`)**: Scoped actuals aggregation strictly to a single `actuals_source_type` (`survey` default; `weighbridge`/`plant_feed` supported; `lab_assay` excluded from tonnage totals), parsed `is_coal` strictly so string `"false"` evaluates as waste (in both `BudgetService` and dashboard stats), and used actual material `waste_tonnes` rather than hardcoded `2.30` density for haulage and breakeven strip ratios.
- **Strict Compliance Schedule Scoping, Provenance & Illustrative Banners (`#13`–`#15`, `#138`)**: Rejected missing or cross-site explicit `schedule_version_id` requests with HTTP `404` (no silent fallback), added per-field `data_provenance` (`provided` / `derived` / `default` / `not_assessed`), removed hardcoded quality field lists and unverified affirmative Table 1 claims, required geological/modifying/RPEEE evidence for draft readiness, and embedded the prominent `"Illustrative only — not a Competent Person's Report / not JORC/SAMREC-compliant."` banner across JSON, CSV, and HTML/PDF exports.

### Testing
- Added `backend/tests/test_wave4_reaudit_budget_and_compliance.py` with independent financial/DCF/tax/MC and compliance provenance oracles covering `#1`–`#8` and `#13`–`#15`.

## [2.9.0] — 2026-12-23 (Wave 3 Re-Audit: Pit Optimizer, TIN/Boreholes, Kriging, Ramps & CAD)

### Fixed
- **Pit Optimizer Deep-Seam Conservation (`C-06`, `#137`)**: Replaced 5th-percentile floor truncation in `_build_3d_block_grid` with the true minimum valid seam floor (`np.min`), eliminating silent deep-seam coal loss, and added independent input-vs-represented coal tonnage conservation checks.
- **Full-Span 3D Slope Cone Precedence & Validation (`#31`, `#137`)**: Removed the 4-bench `max_dk` cap in both `build_slope_precedence_arcs` and `validate_pit_slope` so pits deeper than 4 benches strictly enforce and validate the full 3D slope cone.
- **Pit DCF Validation & Honest 0% Discount Rate (`#4`, `#37`, `#137`)**: Removed the `max(0.01, ...)` discount-rate clamp and silent annual capacity inflation, added finite/domain validation on all economic inputs, converted waste BCM with explicit density (`2.30 t/bcm`), verified nested-shell monotonicity, and disclosed `specified_case_npv` interpolation methodology.
- **Hole-Aware TIN Clipping & Difference (`#32`, `#137`)**: Replaced naive centroid/triangle fan triangulation in `SurfaceToolsService._clip_triangles_with_polygon` with Eberly hole bridging and ear clipping (with constrained Delaunay fallback), preserving exact interior-hole subtraction area and concave polygons.
- **Borehole 3D Trace Extension (`#33`, `#137`)**: Extended minimum-curvature 3D traces to `max(total_depth, max_interval_depth)` and extrapolated beyond the last survey so vertical/deep intervals never collapse to collar elevation.
- **Block Model Compositing, Seam Domain & NaN Exclusion (`#34`, `#35`, `#137`)**: Wired `seam_domain` (fixing `BoreholeInterval.seam` → `seam_name`) and `composite_length_m` through `EstimationConfig` and `estimate_grades` with true interval splitting and residual carryover; stopped persisting `NaN`/`Inf` grades and excluded non-finite values from `interrogate_reserves` and `BlockModelRun` stats.
- **Pit Design Ramp Arc-Length Parameterization (`#36`, `#137`)**: Allowed fractional spiral turns, parameterized elevation by cumulative horizontal arc length, reported actual measured overall/segment grades, and gated `HAUL_ROAD` CADString emission on compliance.
- **Kriging Anisotropy & Honest Fallback Counts (`#38`, `#137`)**: Wired `VariogramParams.anisotropy` Z scaling consistently across global/local kriging and neighborhood search, returned exact in-radius sample counts from IDW, and forwarded neighborhood parameters in `_kriging_simple` without labeling out-of-radius points as `idw_fallback`.
- **CAD Boolean Multi-Component & Hole Persistence (`#39`, `#137`)**: Persisted every disjoint exterior polygon component and every interior hole ring as `CADString` records in `boolean_strings`, reporting exact `persisted_area_ha`.

### Testing
- Added `backend/tests/test_wave3_reaudit_geology_pit_tin_cad.py` covering `C-06`, `#4`, and `#31`–`#39`.

## [2.8.0] — 2026-12-23 (Wave 2 Re-Audit: Production MILP, Material Flow, CHPP & Shift Roster)

### Fixed
- **Production Optimizer Valuation & Penalty Reconciliation (`C-03`, `#26`, `#136`)**: Eliminated positive waste revenue (`waste_val = 0.0` by default and from `MineBudgetScenario`, never turning half of `waste_mining_cost_per_bcm` into a reward), removed artificial `max(1.0, ...)` floor on net coal value, aligned `target_penalties` to configured penalty rates, and reconciled excess `HorizonTarget` penalties into `total_penalty` and `DecisionExplanation.penalty_breakdown`.
- **Production Optimizer Feasibility, Precedence & Pinning (`#24`, `#25`, `#27`, `#136`)**: Rejected zero-capacity slices under `enforce_full_extraction=True` with `INFEASIBLE_NO_CAPACITY`, verified mass conservation independently per slice, enforced `finish_start` lag and surfaced unsupported activity-only precedence rules, and rejected pins lacking valid `resource_id`, exceeding period capacity, or violating precedence rules (`INVALID_PIN`).
- **Material Flow Multi-Order Allocation & Due Dates (`C-04`, `#16`, `#136`)**: Added explicit per-order-per-sink-per-period allocation variables bounded by physical sink inflow so shared sinks can never double-count deliveries across multiple orders; enforced strict `period.end_datetime <= due_date` with no last-period fallback.
- **Unified Washed-Product Flow Graph & Mass Balance Gate (`C-05`, `#17`, `#21`, `#22`, `#136`)**: Tracked washed product streams end-to-end across stockpiles and pass-through nodes with feed-ash-dependent washability yield/quality adjustment, hard-enforced `mass_balance_error_tonnes <= 1e-2` (`MASS_BALANCE_ERROR` on mismatch), penalized unmeasured streams on soft quality specs, enforced `schedule_locked` routing, and respected maintenance/non-working calendar periods (`0.0` plant capacity).
- **Canonical Coal Quality & CHPP Circuit Validation (`#18`, `#19`, `#20`, `#23`, `#136`)**: Added shared `backend/app/services/canonical_quality.py` helper; aligned `chpp_circuit_service` to read canonical `Ash_ADB`/`CV_ARB` table keys, validate raw feed/stage bounds before calculation, and flag non-physical reject ash/CV results via `is_physically_valid` and `feasibility_warnings`; tracked and enforced `field_coverage` / `partial_fields` across `QualityService` and `QualitySimulator` so partially assayed coal cannot falsely pass compliance.
- **Shift Scheduling Fail-Closed Crews & Certificate Bounds (`#28`–`#30`, `#136`)**: Loaded all site crews including inactive ones and failed closed on missing/inactive crews, missing/inactive templates, and empty patterns; enforced qualification validity across the full shift window `[period.start_datetime, period.end_datetime]` with safe timezone alignment; surfaced exclusion warnings in `solve_roster`.

### Testing
- Added `backend/tests/test_wave2_reaudit_solvers_flow_shift.py` with independent oracle tests covering `C-03`, `C-04`, `C-05`, and `#16`–`#30`.

## [2.7.0] — 2026-12-23 (Wave 1 Re-Audit: Stockpile Correctness, Multi-Tenant Isolation & Fatal Lint CI)

### Fixed
- **Stockpile State & Capacity Crash (`C-01`, `#135`)**: Removed stray undefined `quantity_tonnes` check from `StockpileService.get_stockpile_state`, restoring `GET /stockpiles/{node_id}` and `/capacity` across empty, aggregate, parcel-tracked, and depleted stockpiles.
- **Stockpile Quantity Validation & Capacity Fallbacks (`#9`, `#135`)**: Enforced positive-quantity validation on `dump_material` and removed duplicate tuple return in `reclaim_material` (returning HTTP `422` via `ValueError`); added `node.capacity_tonnes` fallback when `StockpileConfig.max_capacity_tonnes` is unset and `build_spec.target_tonnes` fallback for staged piles.
- **Reclaim-Aware Closing Quality (`#10`, `#135`)**: Rewrote `StockpileService.calculate_period_balance` to model opening inventory plus chronological additions and apply period reclaim using `FIFO`, `LIFO`, or `BlendedProportional` instead of blending opening and additions without removing reclaimed lots.
- **Tracked-Parcel Reclaim Shortfall Integrity (`#11`, `#135`)**: Raised `ValueError` (HTTP `422`) in `_reclaim_parcel_tracked` whenever requested tonnage exceeds tracked parcel inventory for `FIFO`, `LIFO`, and `BlendedProportional`, leaving inventory untouched on shortfall.
- **Staged Stockpile Switching Rules (`#12`, `#135`)**: Enforced explicit `BuildSpec.switching_rule` gates (`manual`, `period_end`, `quality_met`, `tonnage_reached`/`target_tonnes`/`tonnage`; unsupported values remain open).
- **Multi-Tenant Isolation Hardening (`C-02.1`–`C-02.4`, `#30` tenant guard, `#135`)**:
  - Exported reusable `get_authorized_site_ids`, `assert_site_access`, and `scope_query_to_user_sites` helpers in `backend/app/services/security.py`.
  - Added recursive JSON `*_id` / `*_ids` extraction and `multipart/form-data` / form parsing via `request.form()` in `enforce_site_scope` without consuming `UploadFile` streams.
  - Rebuilt `_resolve_candidate_site_ids` to resolve every identifier pair (fixing `CustomerOrder.site_id` and `WashTable.site_id`, adding `SurfaceVersion`, `SurfaceComparison`, `ScheduleRunRequest`, `BlockModelRun`, `job_id`, `CADAnnotation`, `PlanningHorizon`, `HorizonTarget`, `DemandSchedule`, `PrecedenceRule`, `ArcQualityObjective`, `BuildSpec`, `ShiftAssignment`, `QualityField`, `entity_id`, and nested pit/surface/design aliases).
  - Scoped all 14 optional `site_id` list endpoints (`quality_router`, `resources_router` ×2, `config_router`, `schedule_router`, `stockpile_router`, `wash_table_router`, and all 7 list routes in `shift_scheduling_router`), added cross-site FK validation on `reassign_shift_assignment`, and added explicit route-level `assert_site_access` checks on all 4 multipart upload routes and both CHPP circuit simulation endpoints.
- **Bonus `NameError` Fixes (`#141`)**: Imported `read_upload_bounded` from `._upload_utils` in `file_format_router.py`, replaced undefined `ScheduledTask` with `Task` in `report_generator_service.py`, and added missing `Any` typing import in `stockpile_service.py`.

### CI & Testing
- Added `ruff` fatal-error static gate (`E9,F821,F822,F823,F601,F632,F701,F702,F704,F706`) to `.github/workflows/ci.yml`.
- Added `backend/tests/test_wave1_reaudit_stockpile_and_tenant_isolation.py` (47 tests covering `C-01`, `#9`–`#12`, two-site `C-02.1`–`C-02.4` matrix, multipart upload integrity, OpenAPI `*_id` coverage guard, and `#141`).

## [2.6.6] — 2026-12-23 (Inline Playable README Videos With Sound)

### Documentation & Media
- **Native Inline Playable Videos in `README.md` (`#133`)**: Embedded **11 byte-verified GitHub `user-attachments` MP4 videos** (720p H.264 + AAC sound, each `< 8.5 MB`) directly on bare lines so GitHub renders native HTML5 video players with sound inside the README — covering the **Product Launch Trailer (`02:04`)** plus all **10 Walkthrough chapters** (Part 03 split cleanly into `03a` DTM/borehole formats and `03b` CAD/imagery/live 3D XYZ HUD; Part 01 open by default).
- **YouTube & Offline HD Links**: Added direct YouTube links for the full 1080p Trailer (`youtu.be/XTvstfNampQ`), continuous 1080p Walkthrough (`youtu.be/Cyq-zHbvXVM`), and clickable `?t=<seconds>` chapter jump links alongside the Release `v2.6.4` offline MP4 downloads.

## [2.6.5] — 2026-12-23 (Expanded 14-Screenshot README Workspace Showcase)

### Documentation & Media
- **Expanded Workspace Showcase (`#131`)**: Replaced the 4 older `docs/screenshots/` images with **14 freshly captured, cursor-free `1920×1080` screenshots** of the populated `Mpumalanga North Colliery` (`EPSG:32735`) workspace in a 7×2 `README.md` grid covering synchronized `3D + Sec` & live XYZ Pointer HUD, Coal Quality Analytics, Max-Flow Pit Optimizer, Kuz-Ram Drill & Blast, OR-Tools Production Gantt, fixed `Quality & Blending` compliance tab, Material Flow & CHPP Network Canvas, Float-Sink Wash Plant cutpoints, 3D Haulage Rimpull & Fleet Sizing, LOM Cashflow & Margin Waterfall, Tornado + 1,000-Trial Monte Carlo NPV, CP-SAT Shift & Crew Roster, `F1`/`F2`/`F3` Reconciliation, and Dual SAMREC (2016) + JORC (2012) Drafting Memo.

## [2.6.4] — 2026-12-23 (Schedule Quality Tab Fix & Reworked Trailer/Walkthrough Media)

### Fixed
- **Schedule `Quality & Blending` Tab Rendering (`#129`)**: Scoped `Explanations & Constraints` in `frontend/src/components/workspace/panels/ScheduleGanttPanel.jsx` exclusively to `activeSubTab === 'explanations'` instead of the fallback branch of the `gantt` / `tasks` ternary, stopping it from rendering above the `Quality & Blending` chart and period compliance table. Added negative regression assertions in `frontend/src/__tests__/ScheduleGanttPanel.test.jsx`.

### Documentation & Media
- **Reworked Product Launch Trailer (`mineopt-pro-trailer.mp4` — `02:04`, `34.1 MB`)**: Completely rewritten upbeat, feature-focused narration paired with flat Swiss editorial motion graphics (`60/60` WCAG AA contrast checks) and real live 1080p MineOpt Pro footage across all 7 pipeline stages.
- **Reworked Beginner Setup & End-to-End Walkthrough (`mineopt-pro-setup-walkthrough.mp4` — `28:57`, `159.8 MB`)**: 9 embedded chapters / 68 atomic beats trimmed strictly to each narrated window with zero silent pre-roll or reload gaps, featuring on-screen flat Swiss data-format inspector plates covering every real sample file and supported alternative format (`DTM/TIN`, `4-table boreholes`, `DXF/STR`, `GeoTIFF/ECW`, `float-sink washability`, and `operational actuals`).
- **Flat Swiss 16:9 README Posters & Release Sync (`#129`)**: Regenerated `docs/media/trailer-poster.png` and `docs/media/walkthrough-poster.png` from real `v2.6.4` live 3D footage (showing the live `LAST` XYZ Pointer HUD) and updated `README.md` with new `v2.6.4` video links, exact durations, file sizes, and the verified 9-chapter timestamp index.

## [2.6.3] — 2026-12-23 (Live Panel Sync on Import via `sceneRevision`)

### Fixed
- **Immediate Workbench Asset Refresh (`#127`)**: Subscribed `GeologyToolsPanel`, `CadDraftingPanel`, and `MineDesignPanel` to `useWorkspaceStore.sceneRevision` so newly imported boreholes, DTMs, CAD strings, and surfaces appear immediately across open workbench panels without requiring a page reload or site switch (fixing stale `BOREHOLE COLLARS (0)` / `TIN SURFACES (0)` counts after import).
- **Regression Coverage**: Added a Jest test in `frontend/src/__tests__/GeologyToolsPanel.test.jsx` asserting automatic borehole and surface reload when `bumpSceneRevision()` fires.

## [2.6.2] — 2026-12-23 (Cross-Platform GDAL CI Fix & Issue/PR/Review Engineering Workflow)

### Fixed
- **Linux CI Compatibility (`#125`)**: Replaced the hardcoded Windows path (`Path(r"C:\Program Files\GDAL\gdal_translate.exe")`) in `backend/tests/test_wave1_production_geology_cad.py::test_uppercase_borehole_aliases_and_ecw_bridge_env` with a cross-platform `tmp_path` directory layout (`gdal_bin`, `gdalplugins`, `gdal-data`), asserting `PATH` precedence, `GDAL_DRIVER_PATH`, and `GDAL_DATA` on both Windows and Linux runners.

### Changed
- **Engineering Team Delivery Workflow (`#125`)**: Codified the mandatory **Issue → Feature Branch → PR → Code Review → Green CI → Squash Merge → Annotated Tag → Automated GitHub Release** lifecycle in `docs/RELEASE_POLICY.md`, `CONTRIBUTING.md`, and `.github/PULL_REQUEST_TEMPLATE.md`.

## [2.6.1] — 2026-12-23 (Strategic SemVer Policy, Automated GitHub Releases & README Refresh)

### Added
- **Strategic Versioning & Release Policy (`docs/RELEASE_POLICY.md`)**: Codified unbounded, effort- and impact-proportional Semantic Versioning (`PATCH` for small fixes/single UI tweaks/docs/CI, `MINOR` for multi-component features or hardening stages, `MAJOR` strictly for breaking architectural/API/DB overhauls) and a mandatory 7-step release checklist.
- **Release Notes Extractor (`backend/scripts/extract_release_notes.py`)**: Stdlib-only CLI parsing curated `CHANGELOG.md` sections into release titles, Markdown bodies, and GitHub compare links.
- **Automated GitHub Releases Workflow (`.github/workflows/release.yml`)**: Automatically creates or updates the GitHub Release whenever a `v*.*.*` tag is pushed (or dispatched manually), preserving any attached video/binary assets.

### Changed
- **Documentation & README Refresh (`README.md`, `CONTRIBUTING.md`)**: Updated `README.md` with the current release badge/links (`v2.6.1`), live 3D pointer XYZ coordinate HUD details, accurate verification counts (`375` backend + `2` root tests, `15` Jest suites / `38` tests, Alembic round-trip & OpenAPI drift checks), pinned lockfile & CI governance notes, and a dedicated **Versioning & Releases** section.
- **Historical Release Backfill (`v2.0.0`–`v2.6.0`)**: Added retroactive `v2.0.1` changelog/engineering log coverage for post-`v2.0.0` walkthrough media and solver/parser fixes, and published/updated structured notes across all GitHub Releases (preserving `v2.0.0` video assets).

## [2.6.0] — 2026-12-23 (Continuous 3D Model Space Pointer XYZ Coordinate HUD & Raycast Tracker)

### Added
- **Always-Visible 3D Pointer XYZ HUD (`ViewportCursorCoordsHud`)**: Permanently displays real-time Easting (`X`), Northing (`Y`), and Elevation RL (`Z`) in `m / mRL` inside the top-right 3D viewport stack, with live source badges (`SURFACE`, `BLOCK`, `BOREHOLE`, `STOCKPILE`, `STRING`, `FENCE`, `RASTER`, `DATUM`, `3D SPACE`, `SNAP · <KIND>`) and retained `LAST` coordinates when the pointer leaves the canvas.
- **Authoritative Pointer Coordinate Resolver (`frontend/src/cad/pointerTracker.js`)**: Pure Three.js ray/plane resolver with 3-tier fallback — (1) direct 3D geometry hit, (2) infinite horizontal working datum plane (works from both above and below in subsurface views), and (3) camera-facing target plane (guarantees finite live XYZ even when pointing at the horizon or sky) — with `verticalExaggeration` unscaling, floating-origin restoration, and active snap support.
- **Continuous Camera-Aware Raycast Tracker (`PointerCoordinateTracker`)**: Tracks both pointer movement and camera orbit/zoom with a stationary cursor at ~60Hz, accelerates `TinSurfaceMesh` picking with `three-mesh-bvh`, respects active section `clippingPlanes` and ancestor visibility, and updates isolated `cursorMeta` state so `<Canvas>` never re-renders on pointer motion.
- **Synchronized Status Bar Metadata (`CadStatusBar`)**: Displays live indicator dot, Easting/Northing/Elevation tooltips, and active source/snap badge synchronized with the 3D viewport HUD.
- **Pointer Coordinate Verification Suite**: Added `frontend/src/__tests__/PointerCoords3D.test.jsx` covering geometry unscaling, datum-plane above/below intersections, sky fallback, vertex/grid snap, HUD state transitions, and status bar sync.

## [2.5.0] — 2026-12-23 (Stage P2: Database Integrity, Migrations, CI/Test Isolation, Dependency Pinning & OpenAPI-Generated Docs)

### Added
- **Alembic Integrity & Index Migration (`D-08`)**: Added `b2e5c9a1d7f3_add_integrity_constraints_and_indexes.py` adding `uq_blocks_model_ijk`, `ix_blocks_model_id`, `uq_pers_qual_pair`, `uq_equip_site_unit_code`, `ck_leave_window_target_type`, `ix_shift_assign_site_period_unit`, and `ck_shift_assign_hours_nonneg` (verified full `upgrade head` → `downgrade -1` → `upgrade head` round-trip and ORM parity).
- **OpenAPI-Generated API Reference (`D-11`)**: Added `backend/scripts/generate_api_docs.py` (with `--check` drift gate) and regenerated `docs/API_DOCUMENTATION.md` directly from live `app.openapi()` (`0` phantom endpoints, `0` duplicate operationIds).
- **Pinned Backend Lockfile (`D-06`)**: Added `backend/requirements.lock` pinning exact runtime/test package versions for reproducible Python 3.12 builds.
- **P2 Verification Suite**: Added `backend/tests/test_p2_integrity_migrations_and_docs.py` covering `D-03`, `D-08`, `D-10`, `D-11`, and `D-12`.

### Fixed
- **Production DB Guard & Explicit Migrations (`D-01`, `D-10`)**: Added `validate_database_config()` refusing missing or SQLite `DATABASE_URL` when `ENVIRONMENT=production`; removed implicit `create_all` fallback in production and gated production startup migrations behind `RUN_MIGRATIONS_ON_STARTUP=true`.
- **Single-Source Root Version**: Wired `GET /` `root_check()` in `main.py` and `test_api_endpoints.py` to `APP_VERSION` (replacing hardcoded `"2.0.0-rc.1"`).
- **Config Deletion Conflict Handling (`D-03`)**: Updated `DELETE /config/sites/{id}`, `/material-types/{id}`, and `/quality-fields/{id}` to check dependent records and catch `IntegrityError`, returning HTTP `409 Conflict` with counts instead of unhandled `500`.
- **Test DB Isolation & Real Performance Verification (`D-04`, `D-09`)**: Added session-scoped autouse guard in `backend/tests/conftest.py` refusing non-SQLite or non-temporary ambient `DATABASE_URL`; replaced bare `try/except: pass` mock test in `test_performance.py` with a real in-memory OR-Tools `run_fast_pass` execution asserting `success`, `total_tonnes > 0`, `tasks_created > 0`, and `< 5s` latency, plus blend value bounds checks.
- **Honest Documentation & CI Gates (`D-05`, `D-11`, `D-12`)**: Updated `README.md` table counts (`72` ORM / `73` physical) and claims (`3D Max-Flow`, `Technical Drafting Memos`); replaced dead `verify_full_flow.py` references in `docs/DEVELOPER_GUIDE.md`; added scope note to `docs/requirements.md` distinguishing active vs archived/post-RC paths; added Alembic round-trip, OpenAPI unique-operationId, `generate_api_docs.py --check`, and frontend `npm audit --omit=dev --audit-level=moderate` gates to `.github/workflows/ci.yml`.

## [2.4.0] — 2026-12-23 (Stage P1C: Geology, Pit Optimizer, Spatial/CAD, Haulage & Ingestion Correctness)

### Fixed
- **3D Pit Optimizer Volume Conservation, Slope Cone & Cent-Exact Closure (`G-01`, `G-02`, `G-03`, `G-18`)**: Replaced stride subsampling in `_build_3d_block_grid` with mass/volume-conserving super-cell aggregation over fine sub-cells; added `build_slope_precedence_arcs` covering axial and diagonal/corner azimuths over `dk=1..4` without `1.15`/`1.05` fudge factors; added independent `validate_pit_slope` checker; added `solve_block_closure` using cent-exact (`$0.01`) integer scaling so `$49.99` blocks are never dropped; validated yield/royalty/slope/bench-height inputs; labeled `"Aggregated"` vs `"Exact"` honestly and exposed `is_aggregated`, `aggregation_info`, `slope_validation`, `npv_weighting`, and `capacity_assumption_mtpa`.
- **Block Model Caps, Real PyKrige Fix & Honest Resource Labeling (`G-04`, `G-05`, `G-17`)**: Added `MAX_BLOCK_MODEL_CELLS = 500_000` allocation guard; added optional domain filtering and length-weighted compositing to `_get_samples_from_boreholes`; fixed `UFuncTypeError` (`dtype=int64` target arrays in `ordinary_kriging`) that had silently triggered IDW fallback on integer coordinates; defaulted `allow_idw_fallback=False` with anisotropic Z search and `NaN`/`unestimated` output (never fabricating `0.0`); added `is_regulatory_reserve: False`, `regulatory_disclaimer`, and `unestimated_blocks_excluded` in `generate_reserve_summary`.
- **Seam Modeling Clamping & Extrapolation Guard (`G-06`, `G-07`)**: Fixed seam clamping to clamp thickness to available space without pushing `floor_g` downward through underlying seams; capped/flagged extrapolated cells beyond `max(indicated_radius_m * 1.5, 1500.0)` and labeled classification metadata as `"borehole_distance_proxy"` with `requires_cp_review: True`.
- **Surface Clipping, Partial-Edge Volume Integration & CAD Geometry (`G-08`, `G-09`, `G-10`, `G-16`)**: `SurfaceToolsService.clip_to_boundary` and `boolean_difference` now clip intersecting triangles against the boundary polygon with plane-interpolated Z and raise on `<3` vertices; `SurfaceService.calculate_volume_between_surfaces` integrates exact partial edge cells and validates positive spacing; `calculate_seam_tonnage` validates density/loss/yield and masks negative thicknesses; `CADStringService.fillet_string` implements true constant-radius circular tangent arcs; `merge_strings` adds `max_gap_m` validation, best-orientation reversal, and `preserve_originals`; `boolean_strings` rejects unknown operations and preserves interior holes, component counts, and IDW-interpolated Z; `PitDesignService.project_pit_benches` wraps helical haul ramps to target horizontal run length and emits `ramp_audit`.
- **Haulage, CRS, Raster, DXF, Borehole & ASCII Strict Validation (`G-11`–`G-15`, `G-17`)**: `HaulageService` rejects unknown truck models, invalid efficiency/rolling resistance, vertical segments, and grades `> ±35%` (HTTP `422`); `CRSService` fails closed when `pyproj` is unavailable (no synthetic UTM metadata/WKT/degree math); `RasterService` enforces `MAX_RASTER_PIXELS` (`250M`) & `MAX_RASTER_BANDS` (`16`) and warps/reprojects rotated or mismatched-CRS GeoTIFFs via `rasterio.warp`; `DXFService` uses UTF-8/`cp1252` decoding, expands `INSERT` blocks (depth `<= 5`), tessellates `LWPOLYLINE` bulges, includes `CIRCLE`/`ARC` radii in extents, and reports `skipped_entity_counts`; `BoreholeImportService` checks finite numbers, positive depths, dip/azimuth ranges, duplicate `HoleID` errors, sorted trace interpolation onto intervals, and scrubs raw DB exceptions; `ASCIIGridService` rejects non-positive dimensions/cellsize, non-numeric/non-finite tokens, and row-length mismatches.

### Added
- **P1C Oracle & Invariant Suite**: Added `backend/tests/test_p1c_geology_pit_cad_haulage.py` (6 tests covering hand-computable 3D pit min-cut/slope oracles, cent scaling, PyKrige integer-coord execution, exact slab volume integration, circular arc fillet radius constancy, boolean holes, haulage/CRS/DXF/borehole/ASCII strict validation, and GeoTIFF reprojection).

## [2.3.0] — 2026-12-23 (Stage P1B: Core Solvers, Budget, Stockpiles & Quality Correctness)

### Fixed
- **Production Optimizer Conservation, Valuation & Pinned Task Safety (`O-01`, `O-02`)**: Reports explicit `opening_tonnes`, `scheduled_tonnes`, `unmined_closing_tonnes`, `mass_conservation_verified`, `solver_objective_value`, and `valuation_source`; resolves economics from explicit config or latest `BudgetScenario` (labeling defaults); fixed `0.0 or 0.015` falsiness bug on `discount_rate_per_period`; added `enforce_full_extraction` option; normalized pinned task deletion filter to `func.lower(Task.status) != "pinned"`; rejected unresolvable periods, areas, and over-allocated pins (`INVALID_PIN`); forwarded `time_limit_seconds` and `objective_profile_id` from `optimization_router` / `ScheduleEngine` and recorded `ScheduleRunRequest` history for `/run-fast`.
- **Material Flow Strict Canonical Quality Lookup, CustomerOrder Scoping & CHPP Provenance (`O-03`, `O-04`, `O-05`, `O-06`)**: Removed bidirectional `startswith` matching in `_lookup_q` (exact canonical key lookup only); failed closed (`VALIDATION_ERROR`) when hard constraints reference missing quality fields; modeled `CustomerOrder` delivery/shortfall slack scoped by destination and `due_date` (replacing global `<= target * 2.0`); flagged wash plants without lab tables as `SyntheticFallback` and persisted actual blended `feed_quality_vector`; added `additions_quality_vector`, `reclaim_quality_vector`, and `stockpile_mixing_mode: "SegregatedStreamLP"` to inventory balances; aligned `total_penalty` and `solver_objective_value`.
- **Budget Fail-Closed Volumes, Timeline Preservation & Correlated Monte Carlo (`O-07`, `O-12`, duplicate routes)**: Removed fabricated `1,200,000 t` coal / `4,800,000 BCM` waste / `1,800` shift-hour baselines (`INSUFFICIENT_PLAN_DATA` → HTTP `422`); preserved intermediate zero-volume calendar periods so discounting aligns with real time and `capex_items.period_index`; refused silent fallback when an explicit `schedule_version_id` is missing; added Cholesky-correlated 4-factor Monte Carlo simulation with physical yield bounds clipping count, `seed`, `convergence_se_npv`, `assumptions`, `provenance`, and `model_disclaimer`; removed duplicate `/scenarios/{scenario_id}/monte-carlo` and `/site/{site_id}/compare` route definitions from `budget_router.py`.
- **Three-State Quality Compliance, ISO Basis Conversion & Canonical Simulator (`O-08`, `O-13`, `O-14`)**: `QualityService.evaluate_constraints` now treats missing fields as `unknown` (`is_compliant: False`, counted in denominator, fails hard constraints); aligned `calculate_incremental_blend` to complete-case weighting (no `0.0` substitution); enforced explicit moisture/ash inputs, finite `[0, 100)` bounds, valid bases (`ARB`/`ADB`/`DB`/`DAF`), and moisture-field non-scaling in `convert_basis` / `convert_quality_vector_basis` (HTTP `422` in `/quality/convert-basis`); preserved `std_dev=0.0` deterministically and handled canonical `Ash_ADB`/`CV_ARB`/`TM`/`IM` fields plus missing-spec failure in `QualitySimulator`.
- **Wash Plant Target Selection, Joint Ash/CV Optimization & Analyte Balance (`O-09`, `O-15`)**: Fixed `select_cutpoint_target_quality` `"Target"` comparison bug (compared before updating `best_deviation`), validated `target_type`, and surfaced `feasible: False` with `violations` and `INFEASIBLE:` rationale; updated `optimize_cutpoints_for_schedule` to enforce Ash and CV jointly; enforced exact feed = product + reject analyte conservation when `yield_adjustment != 1.0` in `evaluate_tromp_cutpoint` and in `simulate_chpp_circuit` (reporting `analyte_mass_balance` residuals and `is_synthetic_fallback` warnings).
- **Stockpile & Staged Stockpile Ledger Integrity (`O-11`)**: Rejected non-positive dump/reclaim and over-reclaim (`ValueError` → HTTP `422`); preserved depleted `Parcel` rows (`status="Depleted"`, `quantity_tonnes=0.0`) instead of hard-deleting; rejected negative closing balances; ordered `get_balance_history` and prior-period lookup chronologically by `Period.start_datetime`; computed historical `closing_quality` from prior balance + period additions; rejected staged-pile overflow and marked `BuildSpec.status = "Complete"` when target reached (enforcing `quality_met` switching rule).

### Added
- **P1B Oracle & Invariant Suite**: Added `backend/tests/test_p1b_solvers_budget_quality.py` (6 tests covering `O-01`–`O-09` and `O-11`–`O-15`, including zero-discount oracle and OpenAPI unique-route check).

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

## [2.0.1] — 2026-12-22 (Walkthrough Media & DTM/DXF/Block-Viz/Haulage/Shift Fixes)

### Added
- **Product Launch Trailer & Complete Setup Walkthrough**: Added narrated 1080p product trailer poster (`docs/media/trailer-poster.png`, commit `de6cf74c`) and beginner-friendly 28:43 setup & end-to-end walkthrough v2 poster and chapter index in `README.md` (`docs/media/walkthrough-poster.png`, commits `ae613eea`, `05791009`).

### Fixed
- **DTM, DXF & Block Visualization (`ae613eea`)**: Fixed surface/block-model router serialization, DXF parsing edge cases, and block visualization rendering (`surface_router.py`, `block_model_router.py`, `block_model_service.py`, `dxf_service.py`), plus `MaterialFlowPanel.jsx` workflow improvements.
- **Haulage & Shift Solvers (`05791009`)**: Fixed haulage cycle calculation and shift scheduling solver constraints (`haulage_service.py`, `shift_scheduling_service.py`).

## [2.0.0] — 2026-12-17 (Commercial Open-Cast Engineering Platform)

### Added
- **Unified CAD-First Dockable Workspace**: 7-stage pipeline ribbon, `15` dockable React/Dockview panels, Three.js / R3F `3D Model Space` with Float64 floating-origin precision, synchronized `3D + Sec` split cross-section view (`E–W`, `N–S`, `NW–SE`), and `Ctrl+K` / `⌘K` Command Palette.
- **Geology & Spatial Modeling**: Multi-seam stratigraphic surface gridding, `PyKrige` 2D & 3D Ordinary Kriging, borehole fence correlation diagrams, Grid Math & strip-ratio cut-off corridors, variography, and Coal Quality Analytics (`Ash % vs CV MJ/kg` OLS regression & directional swaths).
- **Ultimate Pit Optimization & Blasting**: Exact 3D Max-Flow / Min-Cut nested Revenue Factor optimizer (`0.40`–`1.20`) with Best/Specified/Worst NPV curves and 3D pit projection, nested pushback phasing, CAD polygon Boolean operations (`Union`/`Intersect`/`Subtract`), and Cunningham Kuz-Ram fragmentation + detonation timing / USBM PPV vibration analysis.
- **Scheduling, CHPP Wash Plant & Haulage**: Google OR-Tools MILP production scheduling with slice mass conservation, quality blending compliance, multi-period ROM stockpile & Tromp-partition (`Ep`) wash plant optimization, and 3D rimpull truck fleet sizing.
- **Financial Risk, Workforce & Technical Reporting**: LOM cashflow & NPV studio (dual-axis cashflow chart, unit-cost margin waterfall, 1,000-trial Monte Carlo NPV simulation, tornado sensitivity, multi-scenario comparison), OR-Tools CP-SAT shift rostering, `F1`/`F2`/`F3` survey reconciliation, and print-ready SAMREC (2016) / SANS 10320 & JORC (2012) Table 1, Executive Pack, Budget, and Schedule reports.
- **Hardened Auth & Schema**: `bcrypt` + `PyJWT` authentication, database-backed session revocation, RBAC permissions, audit logs, and a unified `69`-table Alembic PostgreSQL/SQLite schema.
