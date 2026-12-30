# MineOpt Pro — Engineering Change Log

Structured log of every versioned remediation and feature milestone, linking semantic versions, audit finding IDs, modified files, and verified test outcomes.

---

## v2.062.000 — 2026-12-30 — Wave 51: Pillar 1B — Generalized Processing Circuits, Dynamic Quality Analytics & Commodity-Aware Reporting

- **GitHub Issue:** `#247`
- **Key Changes:**
  - `backend/app/domain/models_processing.py`, `backend/app/domain/__init__.py`, `backend/migrations/versions/n0c4d5e6f7a8_wave51_processing_circuits.py`: `ProcessingCircuit` ORM + migration (`down_revision="m9b3c4d5e6f7"`).
  - `backend/app/services/processing_circuit_service.py`, `backend/app/routers/flow_router.py`: `gravity_dms_tromp` (`invert_partition`), `grade_recovery_curve`, `size_fraction_split`, `direct_shipping_blend` with exact mass/elemental balance + post-separation derived formula re-evaluation + `/flow/processing-circuits/*` CRUD/simulate with `assert_site_access`.
  - `backend/app/services/seam_modeling_service.py`, `backend/app/routers/geology_router.py`: dynamic X/Y/cutoff multi-quality analytics, derived interval formulas, correlation matrix, grade-tonnage curve, dynamic unit `field_means`, tenant `403`.
  - `backend/app/services/compliance_report_service.py`: commodity-aware titles, `code_ref`, Table 1, CSV & HTML (`SANS 10320` strictly for `coal`).
  - `frontend/src/services/api.js`, `GeologyToolsPanel.jsx`, `MaterialFlowPanel.jsx`: dynamic X/Y selectors, Grade-Tonnage table, unit summary columns, generalized Processing Circuit Simulator.
  - Tests: `test_wave51_processing_analytics_reporting.py` (5 tests; `25/25` backend + PG offline `--sql` passed) + `Wave51AnalyticsAndProcessing.test.jsx`.

---

## v2.061.000 — 2026-12-30 — Wave 50: Pillar 1A — Multi-Commodity Profiles, Living Glossary & Dynamic QualityField Core

- **GitHub Issue:** `#246`
- **Key Changes:**
  - `backend/migrations/versions/m9b3c4d5e6f7_wave50_commodity_profiles_and_quality_formulas.py`, `backend/app/domain/models_core.py`, `backend/app/domain/models_resource.py`: `Site.commodity_profile`/`terminology_overrides` and `QualityField.{field_type, formula_expression, is_key_grade, display_precision, display_order}`.
  - `backend/app/services/commodity_profiles.py`, `backend/app/services/formula_evaluator.py`, `backend/app/services/quality_service.py`: 8 presets + `custom_stratified` (`coal` preserves `Coal`/`Seam`/`CHPP`/`SANS 10320`), safe AST evaluator with cycle detection, linear-then-ratio post-blend derived evaluation with `min` operand coverage.
  - `backend/app/services/material_classification.py`, `backend/app/services/borehole_import_service.py`, `backend/app/services/reconciliation_service.py`: commodity-aware ore classification + unlimited dynamic multi-commodity CSV ingestion (skipping numeric ID metadata cols).
  - `backend/app/routers/config_router.py`, `backend/app/routers/quality_router.py`: commodity profile & terminology endpoints, `seed-profile`, `validate-formula`, `site_id`-aware `/blend` (with `assert_site_access` cross-tenant 403 guards), commodity-aware `MaterialType.reporting_group` default, fixed `quality_router.py` ORM column mapping.
  - `frontend/src/hooks/useCommodityTerminology.js`, `frontend/src/services/api.js`, `ProjectSetupModal.jsx`, `ScheduleGanttPanel.jsx`: live glossary preview, overrides, preset seeding, derived formula editor, dynamic ore labels.
  - Tests: `test_wave50_multi_commodity_and_dynamic_quality.py` (9 tests) + `Wave50CommodityTerminology.test.jsx` (3 tests); `48/48` backend pytest, Ruff clean, PG offline `--sql` exit `0`, Jest `28/28` (`83/83`), Vite build clean.

---

## v2.060.000 — 2026-12-30 — Wave 49: Deployment Hardening, Full Observability Loop & Portability (Phase I Complete)

- **GitHub Issue:** `#245`
- **Key Changes:**
  - `docker-compose.prod.yml`, `frontend/docker-entrypoint.d/15-mineopt-realip.sh`, `frontend/Dockerfile`, `frontend/nginx.conf`, `.env.example`: `DEP-9-01/02/07` hardcoded `TRUST_PROXY_HEADERS: "true"`, deterministic `frontend` IP `172.28.0.10` outside `ip_range: 172.28.0.128/25`, strict `set -f` CIDR validator rejecting `0.0.0.0/0`/`::/0`/globs, `node:22-alpine` & `nginxinc/nginx-unprivileged:1.28-alpine`.
  - `.gitignore`, `scripts/backup_and_verify.sh`, `docker-compose.ops.yml`, `deploy/systemd/mineopt-backup.{service,timer}`: `DEP-9-03/04/05/06/07` gitignored `/secrets/` & `/backups/`, `umask 077`, `chmod 700/600`, out-of-repo physical path check before `mkdir -p`, `alpine:3.21`, fail-closed `${COMPOSE_PROJECT_NAME}_raster_storage`, `tar -tzf` verification, `basename` `.sha256`, `WITH (FORCE)` cleanup, atomic textfile metrics preserving `backup_last_success_timestamp_seconds`, git mode `100755` LF on all `.sh` files, systemd timer.
  - `backend/app/main.py`, `docs/monitoring/{prometheus,alerts,alertmanager,blackbox}.yml`, `.github/workflows/ci.yml`, `.gitattributes`, `pytest.ini`: `DEP-9-06` & `PORT-9-01` non-double-counting live `http_5xx_total`, full Alertmanager/blackbox/node-exporter loop, CI guards (`TRUST_PROXY_HEADERS="false"` render test, `docker-compose.ops.yml`, `.sh` `100755`+LF, `node-version: "22"`), LF `.gitattributes`, root `pytest.ini`.
  - Tests & Docs: Added `backend/tests/test_ninth_audit_wave49_ops_ci_portability.py` (7 oracle tests); updated `test_eighth_audit_wave44_ops_docs_rc.py` (`\bsed\s+`) & `test_seventh_audit_wave38_deploy_migrations_properties.py`; updated `docs/OPERATIONS_RUNBOOK.md` & `docs/AUDIT_EVIDENCE_LEDGER.md` (Phase I complete — all Ninth Deep Audit items CLOSED). Verified `34/34` backend + `2/2` bare root `pytest` + `ruff check` clean.

---

## v2.059.000 — 2026-12-30 — Wave 48: Scale-Invariant XIRR, Canonical Exports & Async UI Race Guards

- **GitHub Issue:** `#244`
- **Key Changes:**
  - `backend/app/services/budget_service.py`: `FIN-9-01` removed absolute floors, added O(1) Rolle coefficient scaling & overflow-safe log-difference base case, relative residuals + `_unscaled_abs_npv` across periodic/dated branches, odd-multiplicity triple root convergence, `"unresolved"` precedence even with `>=2` roots, `_to_annual_pct` overflow guard.
  - `backend/app/services/playback_4d_service.py`, `backend/app/services/schedule_export_service.py`: `EXP-9-01/05` canonical cumulative progress & `[current_top_rl, prev_top_rl]` DXF Z-slices, `period_utc_bounds` DST duration parity across Playback4D/XLSX/CSV ZIP/MSP XML, `manifest.json` scope disclosure, waste-only XLSX `None` strip ratio, hoisted `_ensure_ccw` rejecting collinear degenerate polygons, GeoJSON progress properties, HTML deck `top_rl` painter's order + progress payload.
  - `frontend/src/hooks/useAsyncContextGuard.js`, `frontend/src/services/api.js`, `ScheduleGanttPanel.jsx`, `BudgetingPanel.jsx`, `ReconciliationPanel.jsx`, `ScheduleExportModal.jsx`, `ShiftRosterPanel.jsx`, `MaterialFlowPanel.jsx`, `GeologyToolsPanel.jsx`, `MineDesignPanel.jsx`, `HaulagePanel.jsx`: `EXP-9-02..04`, `EXP-9-06` pure/memoized context guard, `__ALL__` calendar filtering with global `activePeriodIndex` sync, MC abort/clear/draft-signature invalidation + `"Plan: Latest"` null save, `hydratedSiteId` cross-site guard + version selector in `ShiftRosterPanel`, close-mid-download `busyFmt` reset & captured period restore in `ScheduleExportModal`, busy/loading reset on context switch across 5 panels.
  - Tests: `backend/tests/test_ninth_audit_wave48_xirr_and_canonical_exports.py` (12 tests) + `frontend/src/__tests__/Wave48FrontendStateAndRaces.test.jsx` (7 tests); updated `test_exp8_02_04` (canonical 1000t/1.0) & `Wave30ExportSuite.test.jsx` (`signal` arg). `34/34` backend, `27/27` Jest (`80/80`), Vite build clean, 3 adversarial self-audit rounds converged to `0C/0H/0M/2L`.

---

## v2.058.000 — 2026-12-30 — Wave 47: Cross-Calendar Fatigue, Persisted-UTC DST Parity & Unified Precedence

- **GitHub Issue:** `#243`
- **Key Changes:**
  - `backend/app/services/shift_scheduling_service.py`, `backend/app/routers/shift_scheduling_router.py`: `SOL-9-01/02` unified `period_utc_interval` & `classify_shift_scale_period` across solver, validator, roll-up, and roster overview (preserving 25h DST fall-back days); injected cross-calendar fixed shifts into all 4 fatigue families with exact DP (`touches_var`), zero-length overlap guard, and integer-second rolling 7-day hour caps (`ceil`/`floor`).
  - `backend/app/routers/precedence_router.py`, `backend/app/domain/models_precedence.py`: `SOL-9-03/04/05/06` `finish_start` allowlist & `start_start` default `0.0%` (`RuleCreate` + ORM callable default); mixed indexed+period-less UTC sweep; DST/gap-safe `_resolve_lag_seconds`; `bench_sequence` parity via `_extract_slice_tonnes`; unified `min_pct=0.0` & `0t` dummy handling across `same_single_cal` and UTC branches.
  - `backend/app/services/production_optimizer.py`: `SOL-9-05/06` removed forced `lag=max(1, lag)` & `0.01` `min_frac` clamp; added monotonic `area_started_var` & continuous sub-period `tau_start`/`tau_end` for `lag=0` FS/SS rules with `unpin_act` lower bound, full pinned `qty` capture, monotonic `_var_seq` names, `done_key` 6dp keying, microsecond rounding + guarded `<=10ms` topological snap, and `kpi_tags["start_utc"]`/`["end_utc"]` DST fold preservation.
  - Tests: `backend/tests/test_ninth_audit_wave47_solvers_fatigue_precedence.py` (18 oracle/equivalence tests); `58/58` Wave 47 + regression tests passing, `ruff check` clean, 4 adversarial self-audit rounds converged to `Verdict: CLEAN` (`0C/0H/0M`).

---

## v2.057.000 — 2026-12-30 — Wave 46: Durable Jobs, Fenced Sync Runner & Version Immutability

- **GitHub Issue:** `#242`
- **Key Changes:**
  - `backend/migrations/versions/l8a2b3c4d5e6_wave46_job_lease_backfill.py`: `JOB-9-02` NULL-lease backfill with terminal epoch fallback (portable SQLite/PG online & `--sql` offline).
  - `backend/app/services/job_manager.py`, `backend/app/main.py`: `JOB-9-01/03` `QUEUED_JOB_TTL_SECONDS`, isolated-session `reap_stale_jobs`, `claim_job` rollback guard, `_active_interrupters` + lifespan `start()`/`shutdown()` with executor auto-recreate, `StaticPool` heartbeat guard, `lease_expires_at >= now` & PG `FOR UPDATE` completion fence, `run_fenced_sync` with `solved`/`status`/`solver_status` suffix failure detection, `cancelled` status, terminal `lease_expires_at=None` cleanup.
  - `backend/app/services/{production_optimizer,optimization_service,schedule_engine,material_flow_optimizer,shift_scheduling_service}.py`, `backend/app/routers/{optimization,schedule,flow,shift_scheduling}_router.py`: `FLOW-9-01` unified fencing across `/optimization/*`, `/schedule/run/*`, `/flow/optimize`, and version-scoped `/shift-scheduling/solve`; `ensure_no_active_job` & `Published`/`Archived` `409` immutability across all writers; fixed `DecisionExplanation(decision_type="Blend")` dedup.
  - Tests: `backend/tests/test_ninth_audit_wave46_jobs_locks_immutability.py` (16 tests); `ruff check` clean, PG `--sql` up/down exit `0`, 4 adversarial self-audit rounds converged to `Verdict: CLEAN` (`0C/0H/0M`).

---

## v2.056.000 — 2026-12-30 — Wave 45: Conformal Terrain Clipping, Prismoidal Volumes, EOP Manifolds & Spatial Bounds

- **GitHub Issue:** `#241`
- **Key Changes:**
  - `.github/workflows/release.yml`, `docs/RELEASE_POLICY.md`, `docs/AUDIT_EVIDENCE_LEDGER.md`, `backend/tests/test_p0_security_and_safety.py`: Adopted `X.YYY.ZZZ` triple-digit versioning, integer-tuple `PREV_TAG` sorting, and initialized the Ninth Audit + missed-gap Evidence Ledger.
  - `backend/app/services/spatial_validation.py`, `surface_service.py`, `surface_router.py`, `models_surface.py`, `block_model_service.py`, `borehole_import_service.py`, `cad_string_service.py`, `haulage_service.py`: `SEC-9-01` finite/bounds validation, `math.hypot`, pre-division grid/block/densify DoS guards, atomic `commit=False` + `SurfaceResponse` + `db.rollback()` across all 6 surface create/import routes, `ValueError -> 422` in `/volume-between` & `/seam-tonnage`.
  - `backend/app/services/pit_design_service.py`: `GEO-8-04` conformal 2D terrain clipping + non-tautological `expected_cap_area_m2` + MultiPolygon/hole `carve_pit_into_surface`, `GEO-9-03` exact triangle-pair prismoidal volume with `Δz=0` split & `unary_union` area deduplication, `GEO-9-02` MultiPolygon cut/fill edge-cell unpacking, `GEO-M3` top-capped prismoidal dump lifts, `GEO-M7` exact polygon containment block slicing.
  - `backend/app/services/playback_4d_service.py`: `GEO-9-01` post-`buffer(0)` split registration + vertical pillar two-pointer Z-chain zip (`0` T-junctions on staggered multi-RL blocks), `GEO-9-04` real `_audit_mesh_manifold` on both early returns.
  - `backend/app/services/pit_optimizer_service.py`, `backend/app/services/seam_modeling_service.py`: `GEO-M1/M2` barren perimeter depth & clipped crest lobes (`secondary_lobe_count`); `GEO-M5` `has_overlying_valid` preserving full overburden cover and zero phantom standoff on `bow_depth_m < 0.3`.
  - Tests: `backend/tests/test_ninth_audit_wave45_geometry_and_spatial_bounds.py` (16 tests) + Wave 14 `volume_basis` alignment; `122/122` passed, `ruff check` clean, 2 adversarial self-audit rounds converged to `Verdict: CLEAN` (`0C/0H/0M`).

---

## v2.55.0 — 2026-12-30 — Wave 44: Operational Controls, Docs Overhaul & RC Freeze

- **GitHub Issue:** `#234`
- **Key Changes:**
  - `docs/monitoring/alerts.yml`, `docs/monitoring/prometheus.yml`, `scripts/backup_and_verify.sh`, `docker-compose.ops.yml`: `DEP-8-06` deployable Prometheus alerting rules (verified against emitted counters in `backend/app`), pure Unix LF automated backup + ephemeral `pg_restore` verification script, optional `ops`/`backup` Compose overlay validated via `docker compose config -q`.
  - `docs/OPERATIONS_RUNBOOK.md`, `CONTRIBUTING.md`, `docs/DEVELOPER_GUIDE.md`, `README.md`: RPO/RTO targets, TLS 1.2/1.3 & `set_real_ip_from` proxy examples, DB/Redis password guidance, single `MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true` policy, Pillow `13.0.0` / `CVE-2026-137940` note, `Python 3.12+` / `Node.js 20+` alignment, removed stale `src/` Dash reference, updated `README.md` to `v2.55.0` with exact verified counts (`706` backend, `2` root, `26` suites / `73` frontend tests, `75` ORM / `76` physical tables, `36` mounted routers), zero PII/competitor names.
  - `backend/tests/test_eighth_audit_wave44_ops_docs_rc.py`: 4 RC freeze verification tests covering YAML/metric parity, Unix LF script guards, Compose mounts, lockfile/README version sync, runbook completeness, and competitor-name hygiene.

## v2.54.0 — 2026-12-30 — Wave 43: Export Accuracy, Phased 3D DXF, Version-Scoped Shifts & UI State Sync

- **GitHub Issue:** `#233`
- **Key Changes:**
  - `backend/migrations/versions/k7f1a2b3c4d5_wave43_shift_version_scope.py`, `backend/app/domain/models_shift_scheduling.py`: `EXP-8-04` Option A nullable `shift_assignments.schedule_version_id` FK (`ON DELETE CASCADE`), split partial unique indexes (`uq_shift_assign_ver_person_period`, `uq_shift_assign_legacy_person_period`), fail-closed `downgrade()` duplicate check, guarded SQLite FK drop.
  - `backend/app/routers/shift_scheduling_router.py`, `backend/app/services/shift_scheduling_service.py`, `backend/app/services/budget_service.py`: full `schedule_version_id` scoping across `solve_roster`, `recompute_resource_period_availability`, `validate_assignment_candidate`, `reassign_shift_assignment`, `GET /shift-scheduling/roster/{site_id}` (default `IS NULL`, empty-calendar guard, read-only version-scoped `capacity_rollup` incl. `0.0` unmanned pairs), and `budget_service._gather_period_volumes` (calendar-scoped legacy fallback + `shifts_scope` / `excluded_untagged_shift_count` provenance); shared `ResourcePeriodParameters` preserved on version-scoped writes.
  - `backend/app/routers/schedule_export_router.py`, `backend/app/services/schedule_export_service.py`: `EXP-8-01..06` blank `period_ids` 422, always-filtered bundle & recomputed cumulative KPIs/area states, `bench_rows` exact parity with `Playback4DService`, monotonic phased 3D DXF slices with degenerate-RL guards, GeoJSON `crs_wkt` fallback, batch-loaded DST-aware MSP XML `<Duration>`, `shifts.csv`/`manifest.json`/XLSX Sheet 7 `WORKBOOK_SCOPE` disclosures.
  - `frontend/src/components/workspace/panels/{ScheduleGanttPanel,ReconciliationPanel,BudgetingPanel}.jsx`, `frontend/src/components/workspace/modals/ScheduleExportModal.jsx`: `EXP-8-07/08` strict calendar filter, `rAF`-throttled `MutationObserver` viewport check, `reqSeqRef` cross-site race guard, `compareAbortRef`/`compareSeqRef`/`compareBusy` cleanup.
  - Tests: `backend/tests/test_eighth_audit_wave43_exports_dxf_shifts_ui.py` (7 tests) + `StaticPool` flake fix in `test_fourth_audit_wave12_prod_and_shift.py`; 12/12 Wave 43+12, 81/81 export+shift+budget, ruff clean, PG `--sql` exit 0, Jest 26/26 (73 tests), Vite build 5.20s; 5 adversarial self-audit rounds converged to `Verdict: CLEAN` (0C/0H/0M).

## v2.53.0 — 2026-12-30 — Wave 42: UTC-Instant DST Contract, Exact Rolle-Cascade XIRR, Precedence & Shift Parity

- **GitHub Issue:** `#232`
- **Key Changes:**
  - `backend/migrations/versions/j6e0f1a2b3c4_wave42_utc_instant_columns.py`, `backend/app/domain/models_reconciliation.py`, `backend/app/domain/models_calendar.py`, `backend/app/services/time_contract.py`, `backend/app/services/calendar_service.py`, `backend/app/routers/calendar_router.py`: `FIN-8-01..03` UTC instant columns + backfill, fold-safe `assert_no_overlap`/`recompute_calendar_periods`, `_snap_valid_local_boundary` across midnight DST transitions, `working_hours <= duration_hours` clamp, `ck_periods_valid_bounds` 422 guard.
  - `backend/app/services/reconciliation_service.py`, `backend/app/routers/reconciliation_router.py`, `backend/app/services/report_generator_service.py`, `backend/app/routers/reporting_router.py`, `backend/app/routers/schedule_router.py`: strict spring-forward CSV rejection (`422`), UTC-instant bucketing & coverage spans, `FIN-8-05` zero-survey weighbridge fallback, `FIN-8-06` other-calendar exclusion + chronological UTC sort, `_parse_strict_bool` for `is_coal`.
  - `backend/app/services/budget_service.py`: `FIN-8-04` / `FIN-7-07` exact Rolle-Cascade exponential-polynomial dated XIRR (log-sum-exp, positive doubling bracket expansion, `unresolved` guard on `>36` terms) + UTC-instant actual bucketing.
  - `backend/app/routers/precedence_router.py`, `backend/app/services/shift_scheduling_service.py`: `SOL-8-01` rule normalization, unknown rule violation, all-pred `start_start`, global cumulative `cum_before_qty + done_qty` partial completion, period-less lag; `SOL-8-02` `period_utc_bounds` / `elapsed_hours_between` parity, tight 24h-wall/25h-elapsed DST fall-back check, `status == "Assigned"` across `dup_q`/`existing_q`, 0-rest UTC overlap, cross-calendar overlap blocking in `solve_roster`.
  - Tests: `backend/tests/test_eighth_audit_wave42_utc_dst_xirr_precedence_shifts.py` (7 tests; 94/94 full suite PASS, ruff clean, PG `--sql` exit 0, live SQLite backfill round-trip PASS). 3 adversarial self-audit rounds resolved 1C/2H/6M to `Verdict: CLEAN` (0C/0H/0M/2L).

## v2.52.0 — 2026-12-29 — Wave 41: Durable Job Queue Leases, Fencing Tokens & Strict Finite Input Boundary

- **GitHub Issue:** `#231`
- **Key Changes:**
  - `backend/migrations/versions/i5d9e0f1a2b3_wave41_durable_job_leases_and_fencing.py`, `backend/app/domain/models_schedule_results.py`, `backend/app/services/job_manager.py`, `backend/app/services/production_optimizer.py`, `backend/app/routers/optimization_router.py`, `backend/app/main.py`: `JOB-8-01` Option A durable leases, `fencing_token`, PG `FOR UPDATE SKIP LOCKED` / SQLite atomic UPDATE, heartbeat + `InterruptSolve()`, stale-lease reaper (startup/submit/cancel/sync), admin `force-fail`, durable sync lock with background heartbeat (`sync_lock_heartbeat`) and `finally:` release, bounded `time_limit_seconds`, SQLite `downgrade()` preserving partial unique `WHERE` indexes.
  - `backend/app/routers/{block_model,borehole,cad_string,crs,flow,quality,raster,surface,surface_tools,wash_table}_router.py`, `backend/app/services/{ascii_grid_service,borehole_import_service,cad_string_service,report_branding,surface_service}.py`: `SEC-8-01/02` `allow_inf_nan=False` Query/Form params, `generate_contours` DoS guard, `wash_table` validate-before-delete + `bool` `mode="before"` validator + upper bounds, `quality/simulate` bounds + `quantiles` validator, atomic CAD import, CSV/XYZ/DXF/LandXML/GeoTIFF/ASC finite checks, borehole `TotalDepth=None`/`dip`/safe `float(qv)`/`site_id` scoping + 403/404 mapping, `flow_router` cross-tenant/network checks, `report_branding.py` `html.escape(meta_lines)`.
  - Tests: `backend/tests/test_eighth_audit_wave41_jobs_inputs_security.py` (7 tests; 13/13 Wave 41+33 PASS, ruff clean, PG `--sql` upgrade/downgrade clean, live SQLite partial-index round-trip verified). 4 adversarial self-audit rounds converged to `Verdict: CLEAN` (0C/0H/0M/3L).

## v2.51.0 — 2026-12-29 — Wave 40: Conformal PSLG Watertight EOP, Indexed TIN, Pit Carving & Geometry Hygiene

- **GitHub Issue:** `#230`
- **Key Changes:**
  - `backend/app/services/surface_service.py`, `backend/app/services/surface_history_service.py`: lazy `STRtree` spatial index (`invalidate_spatial_index()`), degenerate triangle guard, negative index check, Sloan breakline CDT (collinear split, incremental `edge_map`, crossing locked-edge pre-check), shared `_normalize_boundary` (`MultiPolygon`/`Feature`/`FeatureCollection`/malformed handling) & boundary-filtered `max_cut_m`/`max_fill_m`.
  - `backend/app/services/playback_4d_service.py`: `GEO-8-01/02` exact linear half-plane cut clipping, canonical 1 mm vertex registry, symmetric metric-margin edge subdivision, hoisted `src_v_z` ridge/valley Z preservation, quantized shared-edge floor lookup, datum-zero `is not None` wall guard, zero-area/sliver guards, `_audit_mesh_manifold`.
  - `backend/app/services/pit_design_service.py`: `GEO-8-04` `_largest_polygon` helper eliminating `.geoms`/`.exterior` crashes, conformal CDT `carve_pit_into_surface` with canonical snapping & post-snap winding check.
  - `backend/app/routers/surface_router.py`, `backend/app/services/raster_service.py`, `backend/app/routers/file_format_router.py`, `backend/app/services/seam_modeling_service.py`: `GEO-8-07` `.asc`/`.grd` half-pixel origin & west-up GeoTIFF flip, evenly spaced DEM centers, `SurpacPoint` attributes, fractional seam reserves with empty-polygon & NaN-thickness guards.
  - `backend/app/services/block_model_service.py`, `backend/app/routers/block_model_router.py`, `backend/app/services/kriging_service.py`: `GEO-7-06` `allow_idw_fallback` wiring, 0-block fail-fast, `NoEstimates` status, single variogram fit in `cross_validate`.
  - Tests: `backend/tests/test_eighth_audit_wave40_geometry_eop_tin.py` (10 tests; 30/30 suite PASS).

## v2.50.0 — 2026-12-29 — Wave 39: Container Integrity, Pool Safety, Nginx/CLI Hardening & Container Smoke CI

- **GitHub Issue:** `#229`
- **Key Changes:**
  - `backend/app/version.py`, `backend/app/routers/health_router.py`, `backend/Dockerfile`, `.dockerignore`, `backend/.dockerignore`, `frontend/.dockerignore`: `DEP-8-01/02` single-source fail-loud `VERSION` (`/app/VERSION` + `<repo>/VERSION`), root build context, clean reproducible Dockerignore rules.
  - `backend/docker-entrypoint.sh`, `docker-compose.yml`, `docker-compose.prod.yml`, `backend/app/database.py`: `DEP-8-03/05` discrete `POSTGRES_*` + URL-encoded `DATABASE_URL` in entrypoint, whitespace/case-insensitive DB URL validation, `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=10`, `DB_POOL_RECYCLE=1800`.
  - `backend/migrations/versions/a7b1c2d3e4f5`, `b8c2d3e4f5a6`, `e1f5a6b7c8d9`: `DEP-8-04` Option A single `MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true` opt-in; offline `--sql` `downgrade()` fix for Wave 23.
  - `backend/app/cli.py`, `frontend/nginx.conf`, `.github/workflows/release.yml`, `.github/workflows/ci.yml`: prod `create_all` guard + `AUTOCOMMIT` lock + `--password-stdin`, Nginx `server_tokens off`/maps/gzip/`no-cache`/no duplicate `/api/` headers, `release.yml` safe `if !` API retries + `VERSION` asset + `container-smoke` binding, real full-stack `container-smoke` CI job with special-char passwords & WeasyPrint check.
  - Tests: `backend/tests/test_eighth_audit_wave39_deploy_container_cli.py` (8 tests); Wave 39 Round-1 caught 1 Medium (`release.yml` `gh api` error JSON concatenation) — fixed + Round-2 `CLEAN`.

## v2.49.0 — 2026-12-28 — Wave 38: Production Deploy Hardening, Strict Migrations, Bound Provenance, Property Tests & Ops Runbook

- **GitHub Issue:** `#220`
- **Key Changes:**
  - `backend/docker-entrypoint.sh`, `backend/app/main.py`, `docker-compose.yml`, `docker-compose.prod.yml`, `frontend/Dockerfile`, `frontend/nginx.conf`: `DEP-7-01..04` LF entrypoint with URL-encoded `REDIS_PASSWORD` injection, single locked migration + `RUN_MIGRATIONS_ON_STARTUP=false`, `exec "$@"`, `RUN_MIGRATIONS_ON_STARTUP` honored in all envs, `ENVIRONMENT=development` default, `REDISCLI_AUTH` healthcheck, `127.0.0.1:3000:8080`, prod `ports: !reset []` + `COOKIE_SECURE=true` + required `CORS_ORIGINS`/`TRUSTED_PROXY_IPS`/`REDIS_PASSWORD`/`SECRET_KEY`, pinned non-root Nginx `1.27-alpine` on `:8080`, edge `X-Forwarded-For $remote_addr`, and CSP `frame-src 'self' blob:` re-emitted in child blocks.
  - `backend/migrations/versions/a7b1c2d3e4f5_wave16_demand_fks_and_nullable_run_horizons.py`, `backend/migrations/versions/b8c2d3e4f5a6_wave17_horizon_unique_and_shift_constraints.py`: `SIX-08` fail-closed non-destructive defaults across `upgrade()` and Wave 16 offline-safe `downgrade()`.
  - `.github/workflows/release.yml`, `.github/workflows/ci.yml`: `DEP-7-06` Option A `ci.yml` `run_id`/`attempt`/`event`/job-ID binding, paginated `check-runs` cross-check, opt-in `REQUIRE_SIGNED_TAGS`, `jq -n` `provenance.json`, Compose dev/prod/loopback CI gate, and strict Wave 17 CI check.
  - `backend/requirements.txt`, `backend/requirements.lock`, `backend/tests/test_seventh_audit_wave38_deploy_migrations_properties.py`, `backend/tests/test_sixth_audit_wave23_migrations_and_runtime.py`: added `hypothesis>=6.100.0`, recompiled 75-package hash-locked Linux Python 3.12 lockfile, 15 Wave 38 tests (5 Hypothesis property tests + 500-block 4D/EOP benchmark).
  - `docs/OPERATIONS_RUNBOOK.md`, `SECURITY.md`, `README.md`: `DEP-7-05` ops runbook, cookie `Path=/`, `Python 3.12+`, exact verified test counts.
  - Self-audit rounds: Round 1 caught 4 Medium + Low items (all fixed); Round 2 returned `CLEAN` (0 Critical / 0 High / 0 Medium).

## v2.48.0 — 2026-12-28 — Wave 37: Frontend 4D/Gantt Sync, EOP Rendering, CAD Pagination & Export Modal A11y

- **GitHub Issue:** `#219`
- **Key Changes:**
  - `frontend/src/store/workspaceStore.js`, `frontend/src/cad/miningGeometry.js`: added `activePeriodId` to site-scoped defaults + `setActivePeriodId`/`setActivePeriodSelection`; exported strict `parseStrictBool` used across geometry normalization and style resolution.
  - `frontend/src/components/workspace/panels/ScheduleGanttPanel.jsx`: `playback-4d` unified period columns, global period indexing, `calSeqRef` + `userCalPickSeqRef` priority lattice (including empty-calendar `calSeqRef` bumps and horizon preservation on late `playback4D`), `useEffect` ref syncing, `visibleLastOptMeta`, `diagnosticsVersionId`, and per-version `runningVersionIds` / `activeJobsByVersion` / poll timer & sequence maps with `finishSeq` terminal guards, `activeVerRef` toast gating, and `poll().catch()` banner/timer cleanup.
  - `frontend/src/components/workspace/panels/Viewport3DPanel.jsx`: `eopSurface` revision/period/version gating, `surface_type: 'terrain'` with preserved draped/heatmap layers on EOP mesh, safe texture disposal ordering, `handleProjectPit` open-string rejection & `pit_toe -> 'up'`, expanded `PointerCoordinateTracker` `invalidationKey`, `data-mineopt-viewport="true"`, and clamped scrubber.
  - `frontend/src/components/workspace/panels/CadDraftingPanel.jsx`: 60-row paginated vertex editing with clamped page index, isolated `maxGradePct` effect, string editing with finite validation on save.
  - `frontend/src/components/workspace/modals/ScheduleExportModal.jsx`: `aria-labelledby`, focus trap + restore, `onCloseRef`, explicit `canvas[data-mineopt-viewport="true"]`, split `open`/option effects, `captureSessionRef` cancellation, disabled options during capture, and `MediaStream` track stop cleanup.
  - Tests: `frontend/src/__tests__/Wave37FrontendHardening.test.jsx` (`26/26` suites, `73/73` tests PASS; ESLint `0/0`; Vite build PASS).
  - Self-audit rounds: 7 adversarial rounds (Rounds 1–6 caught & resolved cross-version async deadlock, calendar race, late `playback4D` horizon wipe, `diagnostics` gating, `handleCancelJob` toast/overwrite race, and `poll().catch()` stuck banner; Round 7 `CLEAN`).

## v2.47.0 — 2026-12-28 — Wave 36: Reports, Reconciliation, Budget IRR, SANS 10320 Compliance & Multi-Format Exports

- **GitHub Issue:** `#218`
- **Key Changes:**
  - `backend/app/services/report_generator_service.py`: `FIN-7-02..05` site-scoped `Period.effective_working_hours` with DST fallback (no fabricated 12h/100%), multi-calendar `period_id=None` date-matching (preferring `task_pids` then `period_filter`), per-period survey/weighbridge source selection, `no_plan` status (`variance_percent=None`), `{columns, rows}` print-HTML/PDF fix & clean summary formatting, `period_ids` filtering in `stockpile_balance` & `quality_compliance`.
  - `backend/app/services/reconciliation_service.py`: `FIN-7-06` decoupled `STALE_*_COVERAGE` (positive lag only) vs `PARTIAL_*_SPAN`, `weighbridge` vs `plant_feed` staleness check, strict CSV hardening (`MALFORMED_CSV_ROW`, `INVALID_SOURCE_TYPE`, `INVALID_TONNES`, `INVALID_ASSAY_VALUE`, `INVALID_RECORD_DATE`, ownership-before-TZ, full `try/except rollback`).
  - `backend/app/services/budget_service.py`: `FIN-7-07` exact polynomial `np.roots` (periodic) + derivative extremum bracketing (dated XIRR), net-by-timestamp aggregation anchored at earliest non-zero cashflow, floating-point zero cancellation threshold, post-netting `degenerate_dates`, overflow/underflow safety on long horizons, site-scoped `WashPlantConfig`, exact `breakeven_strip_ratio` waste haulage & `mining_cost_mult`.
  - `backend/app/services/compliance_report_service.py`: `FIN-7-08` `(1 - geo_loss_frac)` applied to Proved/Probable Reserves, defaults aligned (`4.0`/`0.5`), all 12 modifying factors + provenance badges rendered in HTML.
  - `backend/app/services/schedule_export_service.py`, `backend/app/routers/schedule_export_router.py`: `EXP-7-08` `/export/formats` 404, `FLOW-7-05` strict `period_ids` validation & filtering across every family & output format, `EXP-7-02` string `freeze_panes` fixing blank row 2 + exact chart ranges, `EXP-7-03` GeoJSON `crs_epsg`/`crs_wkt` WGS84 reprojection + `allow_nan=False` + lifetime weighted quality, `EXP-7-04` true 3D per-period `3DFACE` solids preserving original `period_index` and CCW outward normals (no idle `"partial"` phantoms), `SOL-7-05` exact task `Start`/`Finish`/`Duration` (`PT{h}H{m}M0S`), `EXP-7-05` `0.0` utilization preserved + `chpp.csv`/`shifts.csv`.
  - Tests: `backend/tests/test_seventh_audit_wave36_reports_budget_compliance_exports.py` + 40/40 regressions PASS.
  - Self-audit rounds: Round 1 (2 High, 7 Medium fixed), Round 2 (1 High, 3 Medium fixed), Round 3 (4 Medium fixed), Round 4 (2 Medium fixed, verified clean).

## v2.46.0 — 2026-12-28 — Wave 35: True 4D Playback, Clipped CDT EOP TIN & Watertight Pit/Cut-Fill Geometry

- **GitHub Issue:** `#217`
- **Key Changes:**
  - `backend/app/services/playback_4d_service.py`: Option A unified multi-calendar timeline with `calendar_id`/`calendar_name`, `SOL-7-03` horizon intersection + `site_id` check + null bounds, `PLAY-7-04` strict bool + `MaterialType`, `PLAY-7-01` actual-fraction state, `PLAY-7-03` `STRtree` + clipped CDT + inward-facing vertical bench walls with per-sub-segment staggered-block seam splitting.
  - `backend/app/services/pit_design_service.py`, `backend/app/services/surface_service.py`: `GEO-7-01` CDT floor/base cap + `1e-2m` snap + watertight 1-to-3 terrain refinement, `GEO-7-02` `_tri_is_cap` tagging + outward `-Z` upward-dump base cap + `cap_normals_consistent_ok`/`cap_coverage_basis`, `GEO-7-03` Shapely clipped-cell cut/fill with `prep()` + empty-boundary guard, `cell_size_y` validation.
  - `backend/app/routers/surface_router.py`: GeoTIFF no double-flip, rotated transform `422`, `transform.e > 0` flip, half-pixel `dx`/`dy`, `source_type`/`source_reference` returned (`GEO-7-05`).
  - `backend/app/services/cad_string_service.py`, `backend/app/routers/cad_string_router.py`: Shapely `_net_polygon_areas`, `delete_string` sibling promotion protecting from `ON DELETE CASCADE`, `/strings/{id}/area` hole & multi-part fixes (`GEO-7-04`).
  - `backend/app/services/kriging_service.py`, `backend/app/services/block_model_service.py`: pre-filtered finite samples + forwarded params & `allow_idw_fallback` in `cross_validate` (`GEO-7-06`).
  - Tests: `backend/tests/test_seventh_audit_wave35_playback_and_geometry.py` (4/4 PASS), `test_wave29_4d_playback_and_eop_surface.py` updated to elevation queries (PASS), full geometry regressions 97/97 + 9/9 Round-2 PASS.
  - Self-audit rounds: Round 1 (2 Critical, 5 High, 4 Medium fixed), Round 2 (2 Medium fixed), Round 3 (0 Critical/High/Medium findings — CLEAN).

## v2.45.0 — 2026-12-28 — Wave 34: Precedence Overhaul, Haulage Parity & Canonical Time/TZ Contract

- **GitHub Issue:** `#216`
- **Key Changes:**
  - `backend/app/services/time_contract.py`, `backend/app/services/reconciliation_service.py`, `backend/app/services/budget_service.py`, `backend/app/routers/calendar_router.py`, `backend/app/services/shift_scheduling_service.py`: canonical site-local wall-clock TZ contract (`FIN-7-01`), cross-site `period_id`/`calendar_id` checks, DST spring-forward check, `Africa/Johannesburg` Q1/Q2 boundary fix, CSV date/ownership validation, `calendar_router` `Site.time_zone` defaults & blank `PUT` 400, `_align_dt` offset conversion, all 6 `tz_name`/`solve_tz` call sites, and cross-calendar UTC rest/fatigue comparisons.
  - `backend/app/routers/precedence_router.py`: AND endpoint matching, cross-area validation, per-calendar `period_idx_by_cal`, `start_start`/lag/`min_completion_pct`/missing-predecessor/same-period missing-datetime checks, `schedule_version_id` param, `Site`/`Activity`/`ActivityArea` ownership checks, template/auto-generate cycle guards, and sentinel-based one-way wildcard cycle detection (`C-2r`, `M-2r`).
  - `backend/app/services/haulage_service.py`, `backend/app/routers/haulage_router.py`: `FleetSizingRequest.calendar_id`, deterministic `CADString` order, `_parse_finite` reused with non-negative fixed times, strict site/calendar checks, `MIXED_CALENDAR_SCHEDULE`, `excluded_other_calendar_tonnes`/`unassigned_period_tonnes`, zero capacity & zero `haul_cost` on off/maintenance/zero-hour periods (`unmet_haul_cost`, `peak_trucks_required=None` when all active infeasible).
  - Tests: `backend/tests/test_seventh_audit_wave34_precedence_haulage_time.py` (4/4 PASS); full related regressions 93/93 PASS.
  - Self-audit rounds: Round 1 (3 Critical, 4 High, 5 Medium fixed; M-6 deferred to Wave 36), Round 2 (1 Critical regression `C-2r` + `M-2r` fixed), Round 3 (0 Critical/High/Medium findings — CLEAN).

## v2.44.0 — 2026-12-28 — Wave 33: Material Flow Coverage, CHPP Hardening & DB-Backed Jobs

- **GitHub Issue:** `#215`
- **Key Changes:**
  - `backend/app/domain/models_schedule_results.py`, `backend/app/domain/__init__.py`, `backend/migrations/versions/h4c8d9e0f1a2_wave33_optimization_jobs_and_coverage_backfill.py`: added `OptimizationJob` (`optimization_jobs`) with partial unique indexes `uq_opt_jobs_active_version` and `uq_opt_jobs_idempotency`, plus SQL backfill of NULL `current_quality_coverage` / `opening_quality_coverage` to `'{}'`.
  - `backend/app/services/job_manager.py`, `backend/app/services/production_optimizer.py`, `backend/app/routers/optimization_router.py`, `backend/app/services/security.py`: DB-backed multi-worker job manager with idempotency, active-version `409`, single-transaction completion claim in `work_db`, race-safe conditional `cancel_job`, `require_active=True` terminal guards, selective `IntegrityError` handling, `Literal["fast", "full"]`, bounded `time_limit_seconds`, resolved calendar/horizon reporting, and tenant/write RBAC on `/optimization/jobs*`.
  - `backend/app/services/quality_service.py`, `backend/app/services/staged_stockpile_service.py`, `backend/app/services/material_flow_optimizer.py`: strict `0.0` default coverage, `_clamp_cov` & fail-closed `_resolve_stream_cov`, `_WashedMeta.rej_cov`, coverage-weighted MILP constraints, `_weighted_reject_quality`, `FlowResult`, `WashPlantOperatingPoint`, and `InventoryBalance`.
  - `backend/app/services/chpp_circuit_service.py`, `backend/app/services/wash_plant_service.py`, `backend/app/routers/wash_table_router.py`: strict bool/overflow/finite/pre-clamp yield checks, `and` -> `or` completeness fix, safe Tromp band parsing & per-field mass tracking, `find-cutpoint-target` feasibility reporting, and `import-csv` physical bounds (`422`).
  - Tests: `backend/tests/test_seventh_audit_wave33_flow_chpp_and_jobs.py` (6/6 PASS); regression batch 33/33 PASS; SQLite Alembic `upgrade head -> downgrade g3b7c8d9e0f1 -> upgrade head` PASS.
  - Self-audit rounds: Round 1 (12 findings), Round 2 (9 findings + 3 low cleanups), Round 3 (0 Critical/High/Medium findings — CLEAN).

## v2.43.0 — 2026-12-28 — Wave 32: Tenant Guard Hardening & Global Finite-Number Schema Boundary

- **GitHub Issue:** `#214`
- **Key Changes:**
  - `backend/app/services/tenant_guard.py`: 3-round adversarial hardening closing all Core/ORM/bulk/subquery/ON-CONFLICT/raw-SQL/bindparam bypasses (`_rewritten` post-order recursion, `db_only=True` + `no_autoflush`, `INSERT ... SELECT` real-table + secondary FK + bindparam checks, cloned `ON CONFLICT` clause + `update_whereclause`, `TextClause`/`TextAsFrom`/`TableClause`/`literal_column` guards, `Alias(Join)` fail-closed, `bulk_update_mappings`/`bulk_save_objects` guards, `GLOBAL_TABLES` DML subquery filtering, `multi_values`/executemany checks).
  - `backend/app/schemas/base.py`, `backend/app/main.py`, 29 numeric routers + `settings_router.py` + `reporting_router.py` + 3 schema files: `FiniteBaseModel` + non-finite-safe `RequestValidationError` handler.
  - `backend/app/services/stockpile_service.py`, `backend/app/routers/stockpile_router.py`, `backend/app/services/staged_stockpile_service.py`, `backend/app/routers/staged_stockpile_router.py`: pre-query/pre-mutation finite checks, `OverflowError` -> `422`, `capacity` query bounds, `create_balance_record` overflow/type checks.
  - Tests: `backend/tests/test_seventh_audit_wave32_tenant_guard_and_finite_schemas.py` (7/7 PASS).
  - Self-audit rounds: Round 1 (17 findings), Round 2 (15 findings), Round 3 (8 findings) — all resolved.

## v2.42.0 — 2026-12-28 — Wave 31: Artifact Security, Viewer Purity & Per-Site RBAC

- **GitHub Issue:** `#213`
- **Key Changes:**
  - `backend/app/services/schedule_export_service.py`, `frontend/src/components/workspace/modals/ScheduleExportModal.jsx`: HTML deck CSP + `<`/`\u2028`/`\u2029` escaping + DOM-safe SVG; 7-sheet XLSX `_safe_append` (`data_type='s'`, `quotePrefix=True`); DXF control-char stripping; MSP XML control-char stripping; revoked `blob:` preview URL with `previewReqIdRef`/`openRef` cancellation and `busyFmt` reset.
  - `backend/app/services/dxf_service.py`, `backend/app/routers/cad_string_router.py`, `backend/app/services/surpac_parser.py`, `backend/app/services/tabular_parser.py`, `backend/app/routers/crs_router.py`: DXF layer & text sanitization (capturing `safe_layer` across all exporters), Surpac `.str` field sanitization, formula-safe CSV exports (positional indexing + `is_string_dtype`).
  - `backend/app/routers/surface_router.py`, `backend/app/routers/file_format_router.py`, `backend/app/routers/reporting_router.py`, `backend/app/routers/budget_router.py`, `backend/app/services/report_generator_service.py`, `backend/app/services/compliance_report_service.py`: quoted/sanitized `Content-Disposition` headers, raw CSS `content` escaping, removed double-escaping in budget footer and compliance `doc_ref`.
  - `backend/app/services/security.py`, `backend/app/services/budget_service.py`, `backend/app/routers/reconciliation_router.py`: `user_can_write_site()` per-site RBAC intersection, 53 AST-verified read-only POST allowlist entries, zero-mutation `persist=False`/`auto_seed=False` paths on budget read/viewer operations, `403` on read-only `save_snapshot=true`, new `POST /reconciliation/site/{site_id}/snapshots`.
  - Tests: `backend/tests/test_seventh_audit_wave31_security_exports_rbac.py` (9/9 PASS).
  - Self-audit rounds: Round 1 found 7 issues (auto-seeding `compare_scenarios`, discarded `safe_layer`, `.str` injection, preview race, CSS entities, unquoted `Content-Disposition`, `crs_router` CSV) — all fixed. Round 2 found 3 regressions (`busyFmt` stuck on close, unmount cleanup, `safe_df` duplicate-column collision + `StringDtype`) + trailing dot after `[:31]` — all fixed.

## v2.41.0 — 2026-12-28 — Wave 30: Multi-Format Stakeholder Schedule Export Suite & Export Bugfixes

- **GitHub Issue:** `#204`
- **Key Changes:**
  - `backend/app/routers/csv_export_router.py`: fixed `DecisionExplanation` columns, added `/csv/export/tasks/{version_id}`, strict `_safe_slug` sanitization for filenames and ZIP members.
  - `backend/app/services/report_generator_service.py`: real `ActualProductionRecord` in `planned_vs_actual`, real `Period` hours in `equipment_utilisation`, support both `list[dict]` and `{'columns', 'rows'}` table shapes in CSV/HTML exporters.
  - `backend/app/routers/reporting_router.py`: 1:1 `/reporting/tables` ↔ `/reporting/query` parity (including `flow_nodes`), `executive-pack` cross-site guard & explicit `0.0` formatting.
  - `backend/app/services/security.py`: allow `viewer` role on read-only POST report/export/evaluation endpoints while blocking mutating POSTs.
  - `backend/app/services/schedule_export_service.py`, `backend/app/routers/schedule_export_router.py`, `backend/app/main.py`: 7-format export suite (`html_deck`, `pdf`, `xlsx`, `dxf`, `geojson`, `msp_xml`, `csv_zip`).
  - `backend/requirements.txt`, `backend/requirements.lock`: added `openpyxl>=3.1.2,<4.0` and recompiled lockfile cleanly.
  - `frontend/src/components/workspace/modals/ScheduleExportModal.jsx`, `ScheduleGanttPanel.jsx`, `Viewport3DPanel.jsx`, `ImportExportModal.jsx`, `api.js`: Schedule Export Studio + authenticated blob downloads + `/csv/templates` URL fix.
  - Tests: `backend/tests/test_wave30_stakeholder_exports_and_bugfixes.py` and `frontend/src/__tests__/Wave30ExportSuite.test.jsx`.

## v2.40.0 — 2026-12-28 — Wave 29: Next-Gen 4D Excavation Visualization

- **GitHub Issue:** `#203`
- **Key Changes:**
  - `backend/app/services/playback_4d_service.py`, `backend/app/routers/schedule_router.py`: added `GET /schedule/versions/{version_id}/playback-4d` and `GET /schedule/versions/{version_id}/eop-surface/{period_id}`.
  - `frontend/src/cad/miningGeometry.js`, `frontend/src/store/workspaceStore.js`: added canonical `ActivityArea` normalizer, 5-state visual resolver (`active_coal`, `active_waste`, `partial`, `mined` with `eop_void`/`ghost`/`sequence_wave`, `future`), 6 themes (`progress` default), `isolateActiveBench`, `showEopSurface`, and dynamic seam extractor.
  - `frontend/src/components/workspace/panels/Viewport3DPanel.jsx`, `frontend/src/components/workspace/cad/ViewportHudOverlay.jsx`: fixed missing `periods` scrubber bug, integrated `playback-4d` & EOP surface meshes, added Live 4D Period Telemetry Banner, speed selector, dynamic stockpile scaling, site-aware seam legend, and `preserveDrawingBuffer: true`.
  - Tests: `backend/tests/test_wave29_4d_playback_and_eop_surface.py` and `frontend/src/__tests__/Wave29Visualization4D.test.jsx`.

## v2.39.0 — 2026-12-28 — Wave 28: Reconciliation, Budgeting, Compliance & Frontend Async Stability

- **GitHub Issue:** `#202`
- **Audit Scope:** `SIX-13`, `SIX-14`, `SIX-15`, `SIX-17`, `SIX-26`, plus Y/Z swap, CSV TZ, date-matched actuals, multi-root IRR, `0.0%` IRR HTML, compliance per-factor provenance, Axios abort retry/refresh lock, `lazyWithRetry`, and `ShiftRosterPanel` XSS.
- **Key Changes:**
  - `backend/app/services/reconciliation_service.py`, `backend/app/routers/reconciliation_router.py`: window validation/proration, `source_coverage_dates` + `STALE_SURVEY_COVERAGE`, strict mutual exclusivity for `area_id`/`node_id`, UTC TZ conversion, and Y/Z axis fix.
  - `backend/app/services/budget_service.py`, `backend/app/services/compliance_report_service.py`: `is_bankable` gates excluded actuals/shifts/unassigned actuals, date-matching for `period_id=None` actuals, multi-root IRR detection, `0.0%` IRR HTML fix, and per-factor HTML provenance badges.
  - `frontend/src/components/workspace/panels/BudgetingPanel.jsx`, `frontend/src/services/api.js`, `frontend/src/utils/lazyWithRetry.js`, `frontend/src/components/workspace/panels/ShiftRosterPanel.jsx`: token-Set busy tracking + non-sticking print abort, no retry on canceled GETs + shared refresh lock, previous-epoch cleanup in `lazyWithRetry`, and HTML escaping on handover sheet export.
  - Tests: `backend/tests/test_sixth_audit_wave28_reconciliation_budget_compliance.py` and `frontend/src/__tests__/Wave28Stability.test.jsx`.

---

## v2.38.0 — 2026-12-28 — Wave 27: Pit Safety, Terrain Conformance, Surface & Kriging Parity

- **GitHub Issue:** `#201`
- **Audit Scope:** `SIX-05`, `SIX-06`, `SIX-23`, plus Pit/Surface/Cut-Fill/Blast PPV/Block Model gaps.
- **Key Changes:**
  - `backend/app/services/pit_design_service.py`: added `_tessellate_floor_terrain_conforming()`, interior triangle clearance audit oracle, structured zero-bench pinched-out return, full-grid blast PPV timing computation (`>900` holes), and exact edge-strip cut/fill integration.
  - `backend/app/services/pit_optimizer_service.py`, `frontend/src/components/workspace/panels/MineDesignPanel.jsx`: excluded `pit_carved` from auto terrain selection, validated `num_benches` vs `base_rl`, returned `effective_base_rl`, and sent explicit `top_surface_id` from UI.
  - `backend/app/services/kriging_service.py`, `backend/app/routers/surface_router.py`, `backend/app/services/block_model_service.py`: unified `allow_idw_fallback` parity, added `source_type`/`source_reference` + falsy-zero extent fix on `SurfaceResponse`, and sanitized non-finite `cv_rmse`.
  - Tests: `backend/tests/test_sixth_audit_wave27_pit_safety_and_geology.py`.

---

## v2.37.0 — 2026-12-28 — Wave 26: Material Flow, CHPP & Stockpile Fidelity

- **GitHub Issue:** `#200`
- **Audit Scope:** `SIX-03`, `SIX-04`, `SIX-19`, `SIX-20`, `SIX-21`, `SIX-22`, plus `canonical_quality` Flow Low items.
- **Key Changes:**
  - `backend/migrations/versions/g3b7c8d9e0f1_wave26_opening_quality_coverage.py`, `backend/app/domain/models_schedule_results.py`, `backend/app/services/material_flow_optimizer.py`: persisted/restored `opening_quality_coverage` (never synthesizing `1.0`) and wired synthetic fallback CHPP plants to `evaluate_default_chpp_fallback()`.
  - `backend/app/services/chpp_circuit_service.py`: added `evaluate_default_chpp_fallback()` and hardened `adjust_wash_for_feed_quality_checked()` (`yield in (0, 1]`, bounds, missing feed rejection, ash/CV balance checks at `ref_feed_ash`).
  - `backend/app/services/stockpile_service.py`, `backend/app/services/staged_stockpile_service.py`: added `_recompute_parcel_coverage()` for `ParcelTracked` deposit/reclaim and validate-first atomicity in staged accept/reclaim.
  - `backend/app/services/canonical_quality.py`, `backend/app/services/quality_service.py`: added `resolve_coverage_field_value()`, rejected equal-value duplicate normalized keys, and fixed `required_basis` cross-basis fallback.
  - Tests: `backend/tests/test_sixth_audit_wave26_flow_chpp_stockpiles.py`.

---

## v2.36.0 — 2026-12-28 — Wave 25: Schedule, Calendar, Shift & Haulage Parity

- **GitHub Issue:** `#199`
- **Audit Scope:** `SIX-02`, `SIX-07`, `SIX-11`, `SIX-12`, `SIX-16`, `SIX-18`, plus Schedule/Calendar/Shift/Haulage parity gaps.
- **Key Changes:**
  - `backend/migrations/versions/f2a6b7c8d9e0_wave25_period_working_hours.py`, `backend/app/domain/models_calendar.py`, `backend/app/services/calendar_service.py`, `backend/app/routers/calendar_router.py`: added `periods.working_hours` and `effective_working_hours`, `_compute_interval_capacity()`, TZ-normalized query params with `422` handling, and `working_hours` maintenance across generate/split/merge/recompute/CRUD.
  - `backend/app/routers/optimization_router.py`, `backend/app/services/job_manager.py`, `backend/app/routers/schedule_router.py`, `backend/app/services/schedule_engine.py`, `backend/app/routers/precedence_router.py`, `backend/app/routers/planning_horizon_router.py`: async param propagation + preflight + tenant context + cancel rollback + `effective_params`; legacy `/schedule` `calendar_id` & `422` mapping; `start_start` & validation rules.
  - `backend/app/services/production_optimizer.py`, `backend/app/services/shift_scheduling_service.py`, `backend/app/routers/shift_scheduling_router.py`, `backend/app/services/haulage_service.py`: `effective_working_hours`, preserved explicit `discount_rate_per_period`, elapsed-time discounting, shared `recompute_resource_period_availability()` with `db.flush()`, unified off-period-bridged fatigue span rules, finite/non-zero haulage checks, and single-calendar truck sizing.
  - `frontend/src/components/workspace/panels/ScheduleGanttPanel.jsx`, `frontend/src/components/workspace/panels/BudgetingPanel.jsx`, `frontend/src/services/api.js`: Calendar + Horizon Start/End selectors and Calendar + Schedule Version selectors.
  - Tests: `backend/tests/test_sixth_audit_wave25_schedule_calendar_shifts.py`, `frontend/src/__tests__/Wave25Selectors.test.jsx`, and non-empty assertions in `test_fifth_audit_wave17_prod_and_shifts.py`.

---

## v2.35.0 — 2026-12-27 — Wave 24: Tenant Guard Expansion, Auth Hardening, Observability Idempotency, OIDC Provenance & Dev Audit

- **GitHub Issue:** `#198`
- **Audit Scope:** `SIX-09`, `SIX-10`, `SIX-24`, `SIX-25`, `NEW-01`–`NEW-04`, Auth/Docs/Test-DB Low items.
- **Key Changes:**
  - `backend/app/services/tenant_guard.py`: bulk `UPDATE SET` ownership protection, Core `insert()` / `bulk_insert_mappings()` / `insert().from_select()` guards, top-level Core `select(Table)` filter, nested subquery filter inside `UPDATE`/`DELETE`, and `Alias` FROM unwrapping.
  - `backend/app/routers/auth_router.py`: origin-before-ratelimit/cookie on refresh & logout, no `Set-Cookie` on cookie-less calls, no logout IP lockout, and removal of cross-IP global username lockout.
  - `backend/app/services/observability.py`: idempotent Lua path for `increment_metric`, flush-return check in `get_metrics_snapshot()`, and locked marker cleanup in `reset_metrics()`.
  - `.github/workflows/release.yml`: `jq -rs` slurped pagination, `ci.yml` + `postgres-migrations` workflow binding, advisory GPG signature check, and SHA-pinned `actions/attest-build-provenance@v2.4.0`.
  - `backend/scripts/generate_api_docs.py`, `docs/API_DOCUMENTATION.md`, `backend/tests/conftest.py`: fixed `/health/` and auth scope docs, disposed engine before temp DB unlink.
  - `frontend/package*.json`, `.github/workflows/ci.yml`: remediated dev-toolchain npm audit advisories and added full-tree `npm audit --audit-level=high` gate.

---

## v2.34.0 — 2026-12-27 — Wave 23: PostgreSQL Migration Parity, PG 16 CI Gate & Production Runtime Hardening

- **GitHub Issue:** `#197`
- **Audit Scope:** `SIX-01` (Critical), `SIX-08`, `NEW-05`–`NEW-10`, `NEW-16`–`NEW-20`.
- **Key Changes:**
  - `backend/migrations/versions/b8c2d3e4f5a6_*.py`, `a7b1c2d3e4f5_*.py`, `b2e5c9a1d7f3_*.py`, `d0e4f5a6b7c8_*.py`: eliminated SQLite-only `rowid`, added deterministic portable deduplication, actionable preflight checks, `pg_extension` check for `btree_gist`, and safe Wave 16 `downgrade()`.
  - `backend/migrations/versions/e1f5a6b7c8d9_wave23_period_bounds_tz_and_fk_indexes.py`, `backend/app/domain/models_calendar.py`, `backend/app/domain/models_core.py`: added `ck_periods_valid_bounds`, `TIMESTAMPTZ` on `auth_rate_limit_events.created_at`, and 10 high-cardinality FK indexes.
  - `backend/app/main.py`, `backend/app/routers/auth_router.py`, `backend/app/routers/health_router.py`, `backend/app/services/security.py`, `backend/app/cli.py`, `backend/docker-entrypoint.sh`, `backend/Dockerfile`, `docker-compose.yml`, `.env.example`: fail-fast `SECRET_KEY` check, single-set `correlation_id_var`, Redis client close, CIDR `TRUSTED_PROXY_IPS`, advisory-locked `migrate --with-lock`, `exec uvicorn`, explicit `COOKIE_SECURE` flag, and optional `REDIS_PASSWORD`.
  - `.github/workflows/ci.yml`: added real `postgres-migrations` job (PostGIS 16) covering fresh round-trip, pre-Wave-17 duplicate upgrade, zero-duration/overlap exclusion probes, and CLI advisory-locked migrate; upgraded SQLite Alembic gate to `downgrade base` + column parity.
  - `backend/requirements.lock`: recompiled cleanly with `--no-header` and SHA-256 hashes (no local user paths).

---

## v2.12.0 — 2026-12-23 — Wave 6 Re-Audit: Security, Hash-Locked Py3.12 Deps, Observability & Static Typing CI

- **GitHub Issue:** `#140`
- **Git Tag:** `v2.12.0`
- **Previous Revision:** `b2576d18` (`v2.11.0`)
- **Bump Rationale:** `MINOR` — final Wave 6 remediation completing all 60 findings from the 2026-12-23 deep re-audit (`#48`–`#54` plus Section 5 static typing in CI).
- **Key Changes:**
  - `backend/app/services/observability.py`, `backend/app/main.py`, `backend/app/routers/health_router.py`: `X-Correlation-ID` middleware, safe 500 handler, redaction helper, metrics counters, enriched `/health/ready` (`database`, `solver`, `redis`), and event hooks across security, budget, compliance, and optimizer services (`#54`).
  - `backend/app/domain/models_core.py`, `backend/migrations/versions/c3f7a8b2e1d4_add_auth_rate_limit_events.py`, `backend/app/services/security.py`, `backend/app/routers/auth_router.py`: atomic Redis/DB multi-worker rate limiting, layered login throttles, trusted proxy IP resolution, audit redaction, and `HttpOnly; SameSite=Lax; Path=/auth` refresh cookie lifecycle (`#48`, `#53`).
  - `backend/app/services/auth_service.py`, `docker-compose.yml`, `.env.example`, `SECURITY.md`: Shannon entropy secret validation, placeholder removal, and hardened deployment docs (`#52`).
  - `backend/app/services/raster_service.py`: `MAX_IMAGE_PIXELS = 50_000_000` and magic-byte/dimension/mode verification (`#50`).
  - `frontend/src/services/api.js`, `AuthContext.jsx`, `Viewport3DPanel.jsx`, `nginx.conf`: in-memory access token + silent cookie refresh + `frame-src 'self'` CSP (`#53`).
  - `backend/requirements.txt`, `backend/requirements.lock`, `backend/Dockerfile`, `.github/workflows/ci.yml`, `.github/workflows/release.yml`: hash-locked Python 3.12 lockfile (71 pkgs, 2,059 SHA-256 hashes), `mypy` static typing CI gate, `pip-audit` with expiring `CVE-2026-137940` review (`2027-02-01`), and `release.yml` explicit tag ref + `origin/main` ancestry check (`#49`, `#50`, `#51`, Section 5).
  - `backend/tests/test_wave6_reaudit_security_deps_obs.py` & updated `frontend/src/__tests__/P1AFrontendHardening.test.jsx`.
- **Verification:**
  - Ruff fatal check, scoped `mypy` (0 errors), Alembic round-trip + parity, full backend pytest, root resolution test, frontend ESLint/Jest/Vite build, `docs/API_DOCUMENTATION.md` regen, `extract_release_notes.py --version 2.12.0`, `pip-audit` (only expiring allowlisted `CVE-2026-137940`), PII=0, BRAND=0, and `MineOpt Pro CI` verified prior to squash-merge.

---

## v2.11.0 — 2026-12-23 — Wave 5 Re-Audit: Frontend State Isolation, Exports, Print Modal & 3D Lazy Split

- **GitHub Issue:** `#139`
- **Git Tag:** `v2.11.0`
- **Previous Revision:** `599c4b9f` (`v2.10.0`)
- **Bump Rationale:** `MINOR` — multi-component Wave 5 frontend remediation covering cross-site/user/role state isolation, Gantt slice resolution, authenticated exports, in-app printable preview modal, auth outage recovery, budget race guards, stationary HUD invalidation, and `React.lazy` 3D bundle splitting (8 audit findings: `#40`–`#47`).
- **Key Changes:**
  - `frontend/src/store/workspaceStore.js`, `frontend/src/context/SiteContext.jsx`, `frontend/src/components/workspace/panels/Viewport3DPanel.jsx`: real `SITE_SCOPED_RESET_KEYS` reset on site/logout/user/role changes, immediate local 3D viewport state clearing, exported `PointerCoordinateTracker` with `invalidationKey` (`#40`, `#46`, `#47`).
  - `frontend/src/components/workspace/panels/ScheduleGanttPanel.jsx`: resolved `kpi_tags.slice_index` with `Unknown` status for unmatched multi-slice tasks (`#41`).
  - `frontend/src/services/api.js`, `ImportExportModal.jsx`, `WorkspaceRibbon.jsx`, `CadDraftingPanel.jsx`: Bearer-authenticated DXF/STR exports with layer filters and error surfacing (`#42`).
  - `frontend/src/components/common/ReportPrintModal.jsx`, `BudgetingPanel.jsx`, `AdminPanel.jsx`: sandboxed in-app printable report preview modal with loading/error/retry replacing `window.open` popups (`#43`).
  - `frontend/src/context/AuthContext.jsx`, `frontend/src/App.jsx`: explicit outage recovery screen with Retry and Sign Out when backend is unreachable (`#44`).
  - `frontend/src/components/workspace/panels/BudgetingPanel.jsx`: `AbortController` + sequence-token race guards and context-ready button gating (`#45`).
  - `frontend/src/components/workspace/WorkspaceDock.jsx`: `React.lazy` + `Suspense` splitting for `Viewport3DPanel` and studio panels plus context-keyed `ErrorBoundary` (`#47`).
  - `frontend/src/__tests__/P1AFrontendHardening.test.jsx` & `frontend/src/__tests__/Wave5FrontendHardening.test.jsx`: lifecycle and regression coverage for `#40`–`#47`.
- **Verification:**
  - Frontend ESLint, Jest, and Vite production build (confirming split Three.js/viewport chunks), backend fatal ruff check, full backend pytest, root module resolution test, `docs/API_DOCUMENTATION.md` regen, `extract_release_notes.py --version 2.11.0`, PII=0, BRAND=0, and `MineOpt Pro CI` verified prior to squash-merge.

---

## v2.10.0 — 2026-12-23 — Wave 4 Re-Audit: Budget Financial Rigor & Compliance Report Integrity

- **GitHub Issue:** `#138`
- **Git Tag:** `v2.10.0`
- **Previous Revision:** `02680273` (`v2.9.0`)
- **Bump Rationale:** `MINOR` — multi-component Wave 4 financial modeling, straight-line depreciation & tax-loss carry-forward, Monte Carlo alignment, and compliance report provenance/disclosure remediation (11 audit findings: `#1`–`#8`, `#13`–`#15`).
- **Key Changes:**
  - `backend/app/services/budget_service.py` & `backend/app/routers/budget_router.py`: preserved leading idle calendar periods with `calendar_period_index` discounting and out-of-horizon CAPEX flagging (`#1`), added `is_bankable` / non-bankable disclosures for levelized `ActivityArea` volumes & unstaffed labor (`#2`, `#3`), replaced silent clamps with strict parameter validation (`#4`), implemented straight-line CAPEX depreciation & cumulative tax-loss carry-forward shared identically with vectorized Monte Carlo (`#5`, `#7`), enforced single-basis `actuals_source_type` filtering excluding `lab_assay` (`#6`), and added strict boolean parsing with consistent material `waste_tonnes` haulage (`#8`).
  - `backend/app/services/compliance_report_service.py` & `backend/app/routers/reporting_router.py`: strict site-scoped lookup for explicit `schedule_version_id` (`#13`), per-field `data_provenance` and honest unassessed Table 1 reporting (`#14`), prominent non-bankable illustrative disclaimer banner across JSON/CSV/HTML (`#15`), and strict `is_coal` parsing in dashboard stats.
  - `backend/tests/test_wave4_reaudit_budget_and_compliance.py`: independent financial/tax/MC and compliance provenance oracle suite covering `#1`–`#8` and `#13`–`#15`.
- **Verification:**
  - `ruff check --select E9,F821,F822,F823,F601,F632,F701,F702,F704,F706 app` passed (0 errors).
  - Full backend pytest suite, root `tests/test_root_app_module_resolution.py`, frontend lint/tests, `docs/API_DOCUMENTATION.md` regen, `extract_release_notes.py --version 2.10.0`, PII=0, BRAND=0, and `MineOpt Pro CI` verified prior to squash-merge.

---

## v2.9.0 — 2026-12-23 — Wave 3 Re-Audit: Pit Optimizer, TIN/Boreholes, Kriging, Ramps & CAD

- **GitHub Issue:** `#137`
- **Git Tag:** `v2.9.0`
- **Previous Revision:** `705ea935` (`v2.8.0`)
- **Bump Rationale:** `MINOR` — multi-component Wave 3 remediation across pit optimization, hole-aware TIN clipping, borehole 3D tracing, block model compositing/NaN exclusion, kriging anisotropy, pit ramp geometry, and CAD boolean persistence (11 audit findings).
- **Key Changes:**
  - `backend/app/services/pit_optimizer_service.py`: true min valid seam floor + conservation verification (`C-06`), full-span slope cone builder & validator (`#31`), exact 0% discount rate, honest stated capacity, strict input validation & nested-shell verification (`#4`, `#37`).
  - `backend/app/services/surface_tools_service.py`: Eberly hole-bridging + ear-clipping + constrained Delaunay fallback in `_clip_triangles_with_polygon` (`#32`).
  - `backend/app/services/borehole_import_service.py`: trace extension to `total_depth` / `max_interval_depth` & linear final-segment extrapolation (`#33`).
  - `backend/app/services/block_model_service.py`: wired `seam_domain` (`seam_name`) & `composite_length_m` with true interval splitting (`#34`); finite-only persistence and reserve exclusion (`#35`).
  - `backend/app/services/pit_design_service.py`: fractional-turn arc-length ramp parameterization, honest measured grades & `HAUL_ROAD` compliance gate (`#36`).
  - `backend/app/services/kriging_service.py`: consistent `anisotropy` Z scaling, exact IDW in-radius count & `_kriging_simple` radius forwarding (`#38`).
  - `backend/app/services/cad_string_service.py`: multi-component exterior + interior hole `CADString` persistence (`#39`).
  - `backend/tests/test_wave3_reaudit_geology_pit_tin_cad.py`: independent oracle suite for `C-06`, `#4`, and `#31`–`#39`.
- **Verification:**
  - `ruff check --select E9,F821,F822,F823,F601,F632,F701,F702,F704,F706 app` passed (0 errors).
  - Full backend pytest suite, root `tests/test_root_app_module_resolution.py`, frontend lint/tests, `docs/API_DOCUMENTATION.md` regen, `extract_release_notes.py --version 2.9.0`, PII=0, BRAND=0, and `MineOpt Pro CI` verified prior to squash-merge.

---

## v2.8.0 — 2026-12-23 — Wave 2 Re-Audit: Production MILP, Material Flow, CHPP & Shift Roster

- **GitHub Issue:** `#136`
- **Git Tag:** `v2.8.0`
- **Previous Revision:** `d5aeae68` (`v2.7.0`)
- **Bump Rationale:** `MINOR` — multi-component Wave 2 solver correctness remediation across production MILP, unified material flow & CHPP circuit simulation, canonical quality/assay coverage, and fail-closed shift rostering (18 audit findings).
- **Key Changes:**
  - `backend/app/services/production_optimizer.py`: zero waste revenue default & from `MineBudgetScenario` (`C-03`), excess target penalty reconciliation (`#26`), zero-capacity full-extraction rejection & per-slice mass conservation (`#24`), `finish_start` lag & pinned-task resource/capacity/precedence validation (`#25`, `#27`).
  - `backend/app/services/material_flow_optimizer.py`: non-overlapping per-order-per-sink-per-period allocation (`C-04`), strict `end_datetime <= due_date` (`#16`), unified washed-product streams through stockpiles & enforced mass-balance gate (`C-05`), feed-ash-dependent washability (`#17`), unmeasured soft-quality penalties & hard `schedule_locked` (`#21`), maintenance/non-working plant hours (`#22`).
  - `backend/app/services/canonical_quality.py` & `backend/app/services/chpp_circuit_service.py`: shared canonical key lookup (`#18`, `#23`), raw input bounds validation & `is_physically_valid` / `feasibility_warnings` flags (`#19`).
  - `backend/app/services/quality_service.py` & `backend/app/services/quality_simulator.py`: `field_coverage` / `partial_fields` tracking blocking false compliance on partially assayed coal (`#20`).
  - `backend/app/services/shift_scheduling_service.py`: fail-closed crew/template evaluation (`#28`), full-shift `[start, end]` qualification validity (`#29`), exclusion warnings & month-end checks (`#30`).
  - `backend/tests/test_wave2_reaudit_solvers_flow_shift.py`: independent oracle suite for `C-03`–`C-05` and `#16`–`#30`.
- **Verification:**
  - `ruff check --select E9,F821,F822,F823,F601,F632,F701,F702,F704,F706 app` passed (0 errors).
  - Full backend pytest suite, root `tests/test_root_app_module_resolution.py`, frontend lint/tests, `docs/API_DOCUMENTATION.md` regen, `extract_release_notes.py --version 2.8.0`, PII=0, BRAND=0, and `MineOpt Pro CI` verified prior to squash-merge.

---

## v2.7.0 — 2026-12-23 — Wave 1 Re-Audit: Stockpile Correctness, Multi-Tenant Isolation & Fatal Lint CI

- **GitHub Issues:** `#135`, `#141`
- **Git Tag:** `v2.7.0`
- **Previous Revision:** `b9b5817e` (`v2.6.6`)
- **Bump Rationale:** `MINOR` — multi-component Wave 1 P0 correctness and security remediation across stockpiles, central tenant isolation, 14 list endpoints, 4 multipart upload routes, CHPP circuit endpoints, static CI linting, and 2 discovered `NameError` fixes.
- **Key Changes:**
  - `backend/app/services/stockpile_service.py`: removed stray `quantity_tonnes` (`C-01`), added positive dump validation & `node.capacity_tonnes` fallback (`#9`), implemented FIFO/LIFO/BlendedProportional closing-quality accounting (`#10`), enforced tracked-parcel reclaim shortfall errors (`#11`), and imported `Any`.
  - `backend/app/services/staged_stockpile_service.py`: added `target_tonnes` capacity fallback (`#9`) and enforced `switching_rule` gates including default `tonnage_reached` (`#12`).
  - `backend/app/services/security.py`: exported `get_authorized_site_ids`, `assert_site_access`, `scope_query_to_user_sites`; added recursive JSON `*_id`/`*_ids` extraction, `request.form()` multipart checks, `_SUPPORTED_TENANT_ID_KEYS`, and full `_resolve_candidate_site_ids` coverage across all 31 routers (`C-02.1`–`C-02.3`).
  - `backend/app/routers/{quality,resources,config,schedule,stockpile,wash_table,shift_scheduling}_router.py`: scoped all 14 optional `site_id` list endpoints (`C-02.4`) and blocked cross-site operator reassignment (`#30` tenant guard).
  - `backend/app/routers/{borehole,cad_string,raster,surface,flow}_router.py`: added explicit route-level `assert_site_access` defense-in-depth on multipart imports and CHPP wash-table simulations.
  - `backend/app/routers/file_format_router.py` & `backend/app/services/report_generator_service.py`: fixed 7 `F821` undefined-name bugs (`#141`).
  - `.github/workflows/ci.yml`: added `ruff check --select E9,F821,F822,F823,F601,F632,F701,F702,F704,F706 app`.
  - `backend/tests/test_wave1_reaudit_stockpile_and_tenant_isolation.py`: 47 tests covering stockpile oracles, two-site isolation matrix, upload integrity, OpenAPI `*_id` coverage guard, and `#141`.
- **Verification:**
  - `ruff check --select E9,F821,F822,F823,F601,F632,F701,F702,F704,F706 app` passed (0 errors).
  - Full backend pytest suite (422 tests), root `tests/test_root_app_module_resolution.py`, frontend lint/tests, `docs/API_DOCUMENTATION.md` regen, `extract_release_notes.py --version 2.7.0`, PII=0, BRAND=0, and `MineOpt Pro CI` verified prior to squash-merge.

---

## v2.6.6 — 2026-12-23 — Inline Playable README Videos With Sound

- **GitHub Issue:** `#133`
- **Git Tag:** `v2.6.6`
- **Previous Revision:** `b41a8cfb` (`v2.6.5`)
- **Bump Rationale:** `PATCH` — README video player upgrade replacing static posters with 11 native inline GitHub HTML5 players with sound (zero runtime code/schema changes).
- **Key Changes:**
  - `README.md`: embedded bare `user-attachments` URLs for the Product Launch Trailer (`02:04`, `8.36 MB`) and all 10 Walkthrough chapters (`01`, `02`, `03a`, `03b`, `04`–`09`, each `6.92–8.43 MB`, Part 01 expanded by default) with sound, paired with full-1080p YouTube links, clickable `?t=` chapter timestamps, and offline Release `v2.6.4` MP4 downloads.
  - Synced `VERSION`, `frontend/package.json`, `CHANGELOG.md`, and `docs/API_DOCUMENTATION.md` to `2.6.6`.
- **Verification:**
  - Matched every uploaded `user-attachments` URL to its exact local MP4 via remote `ffprobe` byte size and duration (`11/11` exact matches).
  - Verified bare URL spacing in `README.md`, `extract_release_notes.py --version 2.6.6`, frontend lint, `PII=0`, `BRAND=0`, and green `MineOpt Pro CI` prior to squash-merge.

---

## v2.6.5 — 2026-12-23 — Expanded 14-Screenshot README Workspace Showcase

- **GitHub Issue:** `#131`
- **Git Tag:** `v2.6.5`
- **Previous Revision:** `10790b25` (`v2.6.4`)
- **Bump Rationale:** `PATCH` — documentation & media refresh expanding `README.md` Workspace Showcase from 4 to 14 live 1080p screenshots (zero runtime code/schema changes).
- **Key Changes:**
  - `docs/screenshots/01..14-*.png`: replaced 4 outdated Dec-17 images with 14 live, cursor-free `1920×1080` screenshots captured against the populated `Mpumalanga North Colliery` database.
  - `README.md`: expanded `## Workspace Showcase` to a 7×2 grid with concise engineering captions and bumped Latest Release link to `v2.6.5` (video links remain on `v2.6.4` where both MP4 release assets are hosted).
  - Synced `VERSION`, `frontend/package.json`, `CHANGELOG.md`, and `docs/API_DOCUMENTATION.md` to `2.6.5`.
- **Verification:**
  - Visually inspected all 14 captured PNGs via `read_file` before committing.
  - `extract_release_notes.py --version 2.6.5`, frontend lint/tests, PII/brand checks, and `MineOpt Pro CI` verified prior to squash-merge.

---

## v2.6.4 — 2026-12-23 — Schedule Quality Tab Fix & Reworked Trailer/Walkthrough Media

- **GitHub Issue:** `#129`
- **Git Tag:** `v2.6.4`
- **Previous Revision:** `31521053` (`v2.6.3`)
- **Bump Rationale:** `PATCH` — single React tab-rendering bug fix + regression test, plus completely reworked Trailer (`02:04`, `34.1 MB`), 9-chapter synced Walkthrough (`28:57`, `159.8 MB`), flat Swiss posters, and README refresh.
- **Key Changes:**
  - `frontend/src/components/workspace/panels/ScheduleGanttPanel.jsx`: scoped `Explanations & Constraints` exclusively to `activeSubTab === 'explanations'` so `Quality & Blending` renders at the top of the panel without being pushed below the fold.
  - `frontend/src/__tests__/ScheduleGanttPanel.test.jsx`: added negative assertions verifying `Explanations & Constraints` content does not render on the `Quality & Blending` tab.
  - `docs/media/trailer-poster.png`, `docs/media/walkthrough-poster.png`, `README.md`: updated to flat Swiss 16:9 posters featuring real live `v2.6.4` 3D viewport capture with `LAST` XYZ Pointer HUD, new `v2.6.4` video asset URLs, exact durations/sizes, and exact 9-chapter timestamp index.
  - Synced `VERSION`, `frontend/package.json`, `CHANGELOG.md`, and `docs/API_DOCUMENTATION.md` to `2.6.4`.
- **Verification:**
  - Midpoint frame sync audit across all 9 walkthrough chapters (68 atomic beats) verified `p06_04`, `p07_03`, `p09_01`, and `p09_03` live on screen.
  - HyperFrames `check` passed (`0` runtime/layout/motion/audio errors, `60/60` WCAG AA contrast checks); all 12 trailer snapshots visually inspected.
  - Frontend tests, lint, production build, release-notes extractor, and `MineOpt Pro CI` verified before squash-merge.

---

## v2.6.3 — 2026-12-23 — Live Panel Sync on Import via `sceneRevision`

- **GitHub Issue:** `#127`
- **Git Tag:** `v2.6.3`
- **Previous Revision:** `baab1cbb` (`v2.6.2`)
- **Bump Rationale:** `PATCH` — reactive reload bug fix across three frontend workbench panels + regression test.
- **Key Changes:**
  - `GeologyToolsPanel.jsx`, `CadDraftingPanel.jsx`, `MineDesignPanel.jsx`: added `sceneRevision` subscription and effect dependency so imports refresh panel lists immediately.
  - `frontend/src/__tests__/GeologyToolsPanel.test.jsx`: added regression test verifying reload after `bumpSceneRevision()`.
  - Synced `VERSION`, `frontend/package.json`, `README.md`, `CHANGELOG.md`, and `docs/API_DOCUMENTATION.md` to `2.6.3`.
- **Verification:**
  - Verified locally and via `MineOpt Pro CI` on PR before squash-merge.

---

## v2.6.2 — 2026-12-23 — Cross-Platform GDAL CI Fix & Issue/PR/Review Engineering Workflow

- **GitHub Issue:** `#125`
- **Git Tag:** `v2.6.2`
- **Previous Revision:** `d7067967` (`v2.6.1`)
- **Bump Rationale:** `PATCH` — single cross-platform test fix restoring green Linux CI plus PR/review workflow documentation.
- **Key Changes:**
  - `backend/tests/test_wave1_production_geology_cad.py`: switched `_gdal_env` test from Windows-only literal path to cross-platform `tmp_path` verifying `PATH`, `GDAL_DRIVER_PATH`, and `GDAL_DATA`.
  - `docs/RELEASE_POLICY.md`, `CONTRIBUTING.md`, `.github/PULL_REQUEST_TEMPLATE.md`: codified Issue → Branch → PR → Code Review → Green CI → Squash Merge → Tag → Release lifecycle.
  - `VERSION`, `frontend/package.json`, `README.md`, `CHANGELOG.md`, `docs/API_DOCUMENTATION.md`: synced to `2.6.2`.
- **Verification:**
  - Local checks verified before PR; `MineOpt Pro CI` green on PR before squash-merge.

---

## v2.6.1 — 2026-12-23 — Strategic SemVer Policy, Automated GitHub Releases & README Refresh

- **Git Tag:** `v2.6.1`
- **Previous Revision:** `7f524c2e` (`v2.6.0`)
- **Bump Rationale:** `PATCH` — release governance, automation, documentation, and historical GitHub Release backfill (zero runtime API/schema changes).
- **Key Changes:**
  - `docs/RELEASE_POLICY.md`: documented unbounded, effort- and impact-proportional SemVer rules and the 7-step release execution checklist.
  - `backend/scripts/extract_release_notes.py`: stdlib CLI extracting titles, notes, and compare links from `CHANGELOG.md`.
  - `.github/workflows/release.yml`: automated idempotent GitHub Release creation/update on `v*.*.*` tag pushes (preserving existing attached assets).
  - `README.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `VERSION`, `frontend/package.json`: updated release links, live 3D pointer XYZ HUD docs, exact test counts, and backfilled historical `v2.0.1` (`05791009`).
- **Verification:**
  - `extract_release_notes.py`: parsed all 9 release titles & notes (`2.0.0` through `2.6.1`) cleanly.
  - Backend: `generate_api_docs.py` regenerated `docs/API_DOCUMENTATION.md` (`627` lines, `version 2.6.1`); `pytest tests/test_api_endpoints.py tests/test_p2_integrity_migrations_and_docs.py -q`: **16 passed, 0 failed** (`7.54s`).
  - Frontend: `eslint .` clean; Jest `15/15` suites (`38/38` tests, zero warnings) passed (`3.61s`).
  - Hygiene: `PII_LINES=0`, `BRAND_LINES=0`.

---

## v2.6.0 — 2026-12-23 — Continuous 3D Model Space Pointer XYZ Coordinate HUD & Raycast Tracker

- **Git Tag:** `v2.6.0`
- **Previous Revision:** `e6d18541` (`v2.5.0`)
- **Key Changes:**
  - `frontend/src/cad/pointerTracker.js`: added pure Three.js `resolvePointerWorldPoint` & `SOURCE_LABELS` with 3-tier resolution (direct geometry hit → infinite horizontal datum plane from above/below → camera-facing fallback plane for horizon/sky), `verticalExaggeration` unscaling, floating-origin restoration, and snap integration.
  - `frontend/src/store/workspaceStore.js`: added sibling `cursorMeta` state/setter (`inViewport`, `source`, `snapped`, `snapKind`, `hasValue`), keeping `cursorCoords` `{ x, y, z }` shape untouched and resetting `cursorMeta` on site switch.
  - `frontend/src/components/workspace/cad/Borehole3DPack.jsx`, `Fence3DPlane.jsx`, `Viewport3DPanel.jsx`: tagged all pickable 3D model meshes (`surface`, `block`, `borehole`, `stockpile`, `string`, `fence`, `raster`), added BVH bounds-tree build/dispose on `TinSurfaceMesh`, replaced un-stopped fallback `onPointerMove` bubbling with `<PointerCoordinateTracker>` (raycasting on pointer move and camera orbit/zoom, filtering clipped hits and hidden ancestors), and aligned empty-space click plane to `workingPlaneY` with `DoubleSide`.
  - `frontend/src/components/workspace/cad/ViewportHudOverlay.jsx`, `CadStatusBar.jsx`: added isolated `<ViewportCursorCoordsHud />` anchored in the top-right 3D viewport stack (zero `<Canvas>` re-renders on hover) and synchronized live status dot + source/snap badge in `CadStatusBar`.
  - Added `frontend/src/__tests__/PointerCoords3D.test.jsx` (6 unit & component tests).
- **Verification:**
  - Frontend: `eslint .` clean; Jest `15/15` suites (`38/38` tests, including `6/6` in `PointerCoords3D.test.jsx` with zero warnings after `act(...)` cleanup); `vite build` clean (`7.98s`).
  - Backend: `generate_api_docs.py` regenerated `docs/API_DOCUMENTATION.md` (`627` lines, `version 2.6.0`); `pytest tests/test_api_endpoints.py tests/test_p2_integrity_migrations_and_docs.py -q`: **16 passed, 0 failed** (`7.32s`).

---

## v2.5.0 — 2026-12-23 — Stage P2: Database Integrity, Migrations, CI/Test Isolation, Dependency Pinning & OpenAPI-Generated Docs

- **Git Tag:** `v2.5.0`
- **Previous Revision:** `998c0a17` (`v2.4.0`)
- **Audit IDs Addressed:** `D-01`, `D-03`, `D-04`, `D-05`, `D-06`, `D-08`, `D-09`, `D-10`, `D-11`, `D-12` (completing full remediation roadmap across `v2.1.0`–`v2.5.0`)
- **Key Changes:**
  - `database.py`, `main.py`: added `validate_database_config()` refusing SQLite/missing `DATABASE_URL` in production, removed production `create_all` fallback, gated production startup migrations behind `RUN_MIGRATIONS_ON_STARTUP=true`, and wired `GET /` to `APP_VERSION`.
  - `config_router.py`: added dependent-row counts & `IntegrityError` handling returning HTTP `409 Conflict` on site/material-type/quality-field delete.
  - `models_block_model.py`, `models_shift_scheduling.py`, `migrations/versions/b2e5c9a1d7f3_add_integrity_constraints_and_indexes.py`: added composite unique/check constraints and lookup indexes with verified `upgrade head` → `downgrade -1` → `upgrade head` round-trip.
  - `tests/conftest.py`, `tests/test_performance.py`, `tests/test_api_endpoints.py`: added ambient non-temp `DATABASE_URL` isolation guard, replaced bare `try/except: pass` mock performance test with real in-memory OR-Tools solve assertions, and aligned `test_root_check` with `APP_VERSION`.
  - `scripts/generate_api_docs.py`, `docs/API_DOCUMENTATION.md`, `docs/DEVELOPER_GUIDE.md`, `docs/requirements.md`, `README.md`: generated API reference from live `app.openapi()` (`627` lines, `0` phantom endpoints), fixed dead `verify_full_flow.py` references, documented archived/post-RC paths in `requirements.md`, and updated `README.md` table counts and honest capability claims.
  - `requirements.lock`, `.github/workflows/ci.yml`: pinned 22 runtime/test packages and added Alembic round-trip, unique OpenAPI operationId, `generate_api_docs.py --check`, and `npm audit --omit=dev --audit-level=moderate` CI gates.
  - Added `backend/tests/test_p2_integrity_migrations_and_docs.py` (4 tests).
- **Verification:**
  - Backend `pytest -q`: **375 passed, 0 failed** (`374/375` before 1-line `APP_VERSION` assertion update in `test_api_endpoints.py`; `test_api_endpoints.py` and `test_root_app_module_resolution.py` verified green immediately after).
  - Frontend: `eslint .` clean; Jest `14/14` suites (`32/32` tests) passed; `vite build` clean (`6.93s`); `npm audit --omit=dev` -> `0 vulnerabilities`.
  - OpenAPI: `0` duplicate operationIds, `generate_api_docs.py --check` exit `0`.
  - Hygiene: `PII_LINES=0`, `BRAND_LINES=0`.
- **Roadmap Status:** All 5 planned SemVer audit-remediation milestones (`v2.1.0` → `v2.5.0`) are complete.

---

## v2.4.0 — 2026-12-23 — Stage P1C: Geology, Pit Optimizer, Spatial/CAD, Haulage & Ingestion Correctness

- **Git Tag:** `v2.4.0`
- **Previous Revision:** `b0cbda2c` (`v2.3.0`)
- **Audit IDs Addressed:** `G-01`, `G-02`, `G-03`, `G-04`, `G-05`, `G-06`, `G-07`, `G-08`, `G-09`, `G-10`, `G-11`, `G-12`, `G-13`, `G-14`, `G-15`, `G-16`, `G-17`, `G-18`
- **Key Changes:**
  - `pit_optimizer_service.py`: volume-conserving super-cell aggregation, exact axial + diagonal slope-cone precedence (`dk=1..4`), independent `validate_pit_slope`, cent-exact (`$0.01`) `solve_block_closure`, strict input validation, and honest aggregated vs exact labeling.
  - `block_model_service.py`, `kriging_service.py`, `seam_modeling_service.py`: `MAX_BLOCK_MODEL_CELLS = 500_000` cap, domain/composited borehole sampling, fixed PyKrige `float64` target-array `UFuncTypeError`, default `allow_idw_fallback=False` with `NaN`/`unestimated`, anisotropic Z search, `is_regulatory_reserve: False` disclaimer, space-clamping seam thickness (never pushing floor downward), and extrapolation cap/flag.
  - `surface_tools_service.py`, `surface_service.py`, `cad_string_service.py`, `pit_design_service.py`: plane-interpolated triangle clipping & difference, partial-edge surface volume integration, positive-thickness masking & parameter validation, true circular tangent arc fillets, gap-validated/non-destructive string merge, strict polygon booleans preserving holes/components/IDW Z, and helical ramp horizontal-run compliance with `ramp_audit`.
  - `haulage_service.py`, `haulage_router.py`, `crs_service.py`, `raster_service.py`, `dxf_service.py`, `borehole_import_service.py`, `ascii_grid_service.py`: strict truck/grade validation (`422`), fail-closed `pyproj` checks, raster pixel/band caps & `rasterio.warp` reprojection/de-rotation, DXF `INSERT` expansion + bulge tessellation + `CIRCLE`/`ARC` extents + `skipped_entity_counts`, strict finite/range/duplicate borehole checks + sorted trace midpoint interpolation + scrubbed DB errors, and strict ASCII grid header/token/dimension validation.
  - Added `backend/tests/test_p1c_geology_pit_cad_haulage.py` (6 deterministic oracle/invariant tests).
- **Verification:**
  - Backend `pytest -q`: **371 passed, 0 failed, 2 warnings** (26.33s), including `6/6` in `tests/test_p1c_geology_pit_cad_haulage.py` and `19/19` in `tests/test_kriging_service.py`.
  - Hygiene: `PII_LINES=0`, `BRAND_LINES=0`.
- **Next Milestone:** `v2.5.0` — Stage P2: Database Integrity, Migrations, CI/Test Isolation, Dependency Pinning & OpenAPI-Generated Docs (`D-01`, `D-03`–`D-06`, `D-08`–`D-12`).

---

## v2.3.0 — 2026-12-23 — Stage P1B: Core Solvers, Budget, Stockpiles & Quality Correctness

- **Git Tag:** `v2.3.0`
- **Previous Revision:** `9aba22c8` (`v2.2.0`)
- **Audit IDs Addressed:** `O-01`, `O-02`, `O-03`, `O-04`, `O-05`, `O-06`, `O-07`, `O-08`, `O-09`, `O-11`, `O-12`, `O-13`, `O-14`, `O-15`, plus `budget_router.py` duplicate routes (`D-12` partial)
- **Key Changes:**
  - `production_optimizer.py`, `schedule_engine.py`, `optimization_router.py`: mass-conservation reporting (`opening_tonnes`, `scheduled_tonnes`, `unmined_closing_tonnes`, `mass_conservation_verified`), explicit/BudgetScenario valuation consistency (fixed `0.0 or 0.015` discount-rate bug), `func.lower(Task.status) != "pinned"` deletion guard, strict pin validation (`INVALID_PIN`), and forwarded `time_limit_seconds`/`objective_profile_id` with `ScheduleRunRequest` history for `/run-fast`.
  - `material_flow_optimizer.py`: exact canonical `_lookup_q` (no substring matching), fail-closed missing hard-constraint fields (`VALIDATION_ERROR`), destination/due-date-scoped `CustomerOrder` fulfillment & shortfall slack, `SyntheticFallback` CHPP disclosure, actual blended `feed_quality_vector`, and `SegregatedStreamLP` balance quality vectors.
  - `budget_service.py`, `budget_router.py`: removed fabricated 1.2 Mt coal / 4.8 Mt waste / 1,800 h baselines (HTTP `422` `INSUFFICIENT_PLAN_DATA`), preserved intermediate zero-volume calendar periods, added Cholesky-correlated 4-factor Monte Carlo with `seed`/`convergence_se_npv`/`provenance`/`model_disclaimer`, and removed duplicate `/monte-carlo` and `/compare` routes.
  - `quality_service.py`, `quality_simulator.py`, `quality_router.py`: three-state `evaluate_constraints` (`pass`/`fail`/`unknown`), complete-case `calculate_incremental_blend`, strict ISO `convert_basis` with explicit moisture/ash & moisture non-scaling (HTTP `422`), canonical wash field families, deterministic `std_dev=0.0`, and missing-spec compliance failure.
  - `wash_plant_service.py`, `chpp_circuit_service.py`: fixed `"Target"` comparison order bug, added `feasible`/`violations` flags, enforced joint Ash+CV cumulative checks, exact analyte conservation on adjusted Tromp curves & CHPP circuits, and `is_synthetic_fallback` warnings.
  - `stockpile_service.py`, `staged_stockpile_service.py`, `stockpile_router.py`, `staged_stockpile_router.py`: over-reclaim & negative-balance rejection (`422`), preserved `Depleted` parcels, chronological `Period.start_datetime` ordering, historical additions quality blending, staged-pile overflow rejection, and `BuildSpec.status = "Complete"`.
  - Updated `test_budget_and_cad_engineering.py`, `test_commercial_engines.py`, and `test_report_branding.py` to seed real `ActivityArea` slice volumes instead of relying on fabricated budget baselines; added `tests/test_p1b_solvers_budget_quality.py` (6 deterministic oracle/invariant tests).
- **Verification:**
  - Backend `pytest -q`: **365 passed, 0 failed, 2 warnings** (26.15s), including `6/6` in `tests/test_p1b_solvers_budget_quality.py`.
  - FastAPI OpenAPI: zero duplicate Operation ID warnings on `/budget/*`.
  - Hygiene: `PII_LINES=0`, `BRAND_LINES=0`.
- **Next Milestone:** `v2.4.0` — Stage P1C: Geology, Pit Optimizer, Spatial/CAD, Haulage, CRS/Raster/DXF/Borehole/ASCII Correctness (`G-01`–`G-18`).

---

## v2.2.0 — 2026-12-22 — Stage P1A: Frontend Correctness, Site-Switch Isolation & Accessibility

- **Git Tag:** `v2.2.0`
- **Previous Revision:** `c383d588` (`v2.1.0`)
- **Audit IDs Addressed:** `F-01`, `F-02`, `F-03`, `F-04`, `F-05`, `F-07`, `F-08` (timeline bounds), `F-09` (dialogs/focus), `F-10` (API paths & dead undo)
- **Key Changes:**
  - `Viewport3DPanel.jsx`: fixed per-bench height calculation on 3D pit projection and replaced hardcoded `% 14` / `max 13` timeline scrubber with dynamic `activeSceneData.periods.length`.
  - `workspaceStore.js` & `SiteContext.jsx`: added `resetSiteScopedState()` and invoked it on site switches to prevent stale cross-site schedule/selection bleed.
  - `BudgetingPanel.jsx`: clears stale scenario/KPI/Monte Carlo state on site switch, ignores cancelled responses, surfaces evaluate errors.
  - `ScheduleGanttPanel.jsx`: removed fabricated `13.4` Ash / `23.5` CV defaults; displays explicit `NO DATA` (`unknown`) instead of `IN SPEC` when assay values are missing.
  - `api.js`, `WorkspaceRibbon.jsx`, `CadDraftingPanel.jsx`: switched CAD DXF exports to authenticated `Blob` download, removed dead `Undo CAD Sketch Step` ribbon item, and fixed `precedenceAPI`, `stockpileAPI`, `stagedStockpileAPI`, `washTableAPI`, and `demandAPI` paths against live OpenAPI routes.
  - `AuthContext.jsx`: preserves tokens on network/5xx outage (`authError`) and clears only on `401`/`403`.
  - `CommandPaletteModal.jsx`, `WorkflowGuideDrawer.jsx`, `LoginPage.jsx`: added `aria-modal`, Escape closing, `combobox`/`listbox`/`option` roles, and visible `focus-visible` rings.
- **Verification:**
  - Frontend: `eslint .` clean; Jest `14/14` suites (`32/32` tests) passed; `vite build` clean; `npm audit --omit=dev` -> `0 vulnerabilities`.
  - Backend: `pytest tests/test_p0_security_and_safety.py -q` -> `8 passed`.
- **Next Milestone:** `v2.3.0` — Stage P1B: Core Solvers, Budget & Quality Correctness (`O-01`–`O-09`, `O-11`–`O-15`).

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

---

## v2.0.1 — 2026-12-22 — Walkthrough Media & DTM/DXF/Block-Viz/Haulage/Shift Fixes (Historical Backfill)

- **Git Tag:** `v2.0.1` (retroactively tagged on `05791009`)
- **Previous Revision:** `8b47422c` (`v2.0.0`)
- **Included Commits:** `de6cf74c`, `ae613eea`, `05791009`
- **Key Changes:**
  - Added narrated product trailer poster (`docs/media/trailer-poster.png`) and 28:43 beginner setup walkthrough v2 poster/chapters (`docs/media/walkthrough-poster.png`) in `README.md`.
  - Fixed DTM/DXF/block visualization handling (`surface_router.py`, `block_model_router.py`, `block_model_service.py`, `dxf_service.py`) and enhanced `MaterialFlowPanel.jsx`.
  - Fixed haulage and shift scheduling solver issues (`haulage_service.py`, `shift_scheduling_service.py`).
