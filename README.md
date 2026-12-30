<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/mineopt-logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/brand/mineopt-logo-light.svg" />
    <img alt="MineOpt Pro" src="docs/brand/mineopt-logo-dark.svg" width="420" />
  </picture>
</p>

<p align="center">
  <strong>Open-Cast Mine Planning, Geology, Optimization, Scheduling &amp; Financial Valuation Suite</strong>
</p>

<p align="center">
  <a href="https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases/tag/v2.060.000"><strong>Latest Release: v2.060.000</strong></a> &middot;
  <a href="https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases">All Releases</a> &middot;
  <a href="CHANGELOG.md">Changelog</a> &middot;
  <a href="docs/RELEASE_POLICY.md">Release Policy</a>
</p>

<p align="center">
  <a href="docs/USER_GUIDE.md">User Guide</a> &middot;
  <a href="docs/API_DOCUMENTATION.md">API Reference</a> &middot;
  <a href="docs/DEVELOPER_GUIDE.md">Developer Guide</a> &middot;
  <a href="docs/requirements.md">Requirements</a> &middot;
  <a href="CONTRIBUTING.md">Contributing</a> &middot;
  <a href="SECURITY.md">Security</a>
</p>

---

**MineOpt Pro** is a CAD-first, 3D visual-centric open-cast mine planning platform uniting **Geological & Stratigraphic Modeling**, **3D Max-Flow Ultimate Pit Optimization**, **Kuz-Ram Drill & Blast Engineering**, **OR-Tools MILP Production Scheduling**, **Coupled Material Flow & CHPP Wash Plant Optimization**, **OR-Tools CP-SAT Shift Rostering**, **Life-of-Mine Budgeting & Correlated Monte Carlo NPV Risk**, and **SAMREC (2016) / SANS 10320 & JORC (2012) Technical Drafting Memos** inside a unified dockable engineering workspace.

---

## Product Trailer

Play the narrated **`v2.33.2` Product Launch Trailer (`01:53` · sound included)** directly below — no external site required:

https://github.com/user-attachments/assets/913fce7d-a643-4513-9a3a-14e446737642

<p align="center">
  <strong>Offline 1080p MP4 (30.1 MB):</strong> <a href="https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases/download/v2.33.2/mineopt-pro-trailer-v2.33.2.mp4">Release v2.33.2</a>
</p>

---

## Complete CSV-First Setup & End-to-End Walkthrough — v2.33.2 (29:06)

Every chapter below plays **inline with sound** right inside GitHub (`21` chapters at full `1920×1080` `CRF 17`; `3` high-motion chapters at high-bitrate `720p`, all `< 8.0 MB`). Part 01 is expanded by default; click any chapter header to watch it inline, or download the full continuous 1080p master:

- **Offline 1080p Master MP4 (`127.5 MB`):** [`mineopt-pro-setup-walkthrough-v2.33.2.mp4` (Release v2.33.2)](https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases/download/v2.33.2/mineopt-pro-setup-walkthrough-v2.33.2.mp4)
- *Dedicated reference plates break down every CSV column and supported alternative format (`.csv`/`.xyz`/`.txt`/`.asc`/`.dxf`/`.xml`/`.grd`/`.tif` DTMs, 4-table borehole CSV/TXT schemas, `.dxf`/`.str` strings, GeoTIFF/read-only ECW/World File aerial imagery, float-sink washability CSV, and operational actuals reconciliation CSV).*

<details open>
<summary><strong>Part 01 — Download &amp; Environment Configuration (.env) (01:23)</strong></summary>

Downloading the ZIP from GitHub, Release `v2.33.2` checksum manifests (`provenance.json`, `SHA256SUMS.txt`), and copying `.env.example` to `.env` (`POSTGRES_PASSWORD`, `SECRET_KEY`, `METRICS_SCRAPE_TOKEN`).

https://github.com/user-attachments/assets/f77c6987-5bf0-43a9-84f8-483d1f70c1c9

</details>

<details>
<summary><strong>Part 02 — Starting MineOpt Pro: Docker &amp; Local Launch (01:20)</strong></summary>

Option A (`docker compose up --build`) vs Option B (local Python/Node + `alembic upgrade head` + `create-admin`), and real `/health` verification log (`version: 2.33.2`).

https://github.com/user-attachments/assets/9abd0a59-c8de-4513-a5ca-79c263d1009f

</details>

<details>
<summary><strong>Part 03 — Signing In &amp; Workspace Tour (01:02)</strong></summary>

Signing in (`engineer`), 7-stage engineering ribbon, `File`/`Edit`/`View`/`Workflow` menus, layout switchers, Layer Control, 3D Model Space, Properties Inspector, and CAD Status Bar.

https://github.com/user-attachments/assets/1e197bc2-4244-4914-92a0-0d6b4fec20ef

</details>

<details>
<summary><strong>Part 04 — Project Setup Wizard: Site, CRS, Materials &amp; Quality (01:13)</strong></summary>

Creating `Mpumalanga North Colliery` (`EPSG:32735`, `Africa/Johannesburg`), rock densities (`Seam 4 Coal 1.45`, `Overburden Shale 2.35`), and explicit moisture-basis quality fields (`Ash % ADB Max`, `CV MJ/kg ADB Min`).

https://github.com/user-attachments/assets/4cca56fa-b1e1-41d4-9de5-a24ce30c783a

</details>

<details>
<summary><strong>Part 05 — Flexible Calendars &amp; Equipment Fleets (01:20)</strong></summary>

Generating `Year 1 Monthly Plan` (`2026-01-01`, `12` months), editing inline calendar settings (`Save Settings`), toggling Working/Maintenance flags, creating `Short-Term 14d Shifts` (`Shift`, `14 × 12h`), and adding three equipment fleets.

https://github.com/user-attachments/assets/a8c074b0-bfda-4f49-a813-e44ea4f0c80d

</details>

<details>
<summary><strong>Part 06 — Terrain DTM CSV Format, Esri ASCII &amp; 6 Surface Formats (01:47)</strong></summary>

Column-by-column inspection of `topography_dtm.csv` (`X, Y, Z`), three common CSV pitfalls, Esri ASCII `.asc` 6-line header, and all 6 supported surface import formats (plus DXF/LandXML export).

https://github.com/user-attachments/assets/555a81f2-e7a8-471b-b655-8b5be8637884

</details>

<details>
<summary><strong>Part 07 — Live Terrain DTM Import &amp; 3D Surface Inspection (00:43)</strong></summary>

Importing `topography_dtm.csv` live, inspecting vertices/triangles/area in Properties Inspector, checking Layer Control, and orbiting the 3D terrain mesh.

https://github.com/user-attachments/assets/ee569860-f57c-41b1-a01c-4ad98065a37f

</details>

<details>
<summary><strong>Part 08 — 4-Table Borehole CSV Formats &amp; Built-In Presets (01:17)</strong></summary>

Schema and QA/QC rules for `collars.csv` (required), `surveys.csv` (optional), `lithology.csv`, and `assays.csv`, explicit moisture-basis rules, `.csv`/`.txt` support (`25 MB` max), and 5 built-in presets.

https://github.com/user-attachments/assets/704edd89-2629-4d03-908a-b840ee0bd990

</details>

<details>
<summary><strong>Part 09 — Live 4-Table Borehole Import &amp; Collar QA/QC (00:47)</strong></summary>

Uploading all four borehole CSVs with DTM collar validation enabled (`1,000` collars, `2,000` surveys, `10,450` intervals, `0` warnings / `0` errors), toggling borehole labels, and orbiting in 3D.

https://github.com/user-attachments/assets/eb09c18f-e56f-40f5-a2f9-fe604f0dfe1d

</details>

<details>
<summary><strong>Part 10 — CAD String &amp; Aerial Imagery Formats (.dxf, .str, GeoTIFF, ECW) (01:02)</strong></summary>

Reference plates for AutoCAD `.dxf`, ASCII `.str` (`Y, X, Z`), CSV point-table exports, GeoTIFF (`.tif`/`.tiff`), read-only `.ecw` (GDAL bridge), `.png`/`.jpg` + 6-line World Files, and `.jp2`/`.asc` overlays.

https://github.com/user-attachments/assets/826349db-a8a0-4580-90cc-f07006759479

</details>

<details>
<summary><strong>Part 11 — Live DXF, GeoTIFF Drape, XYZ HUD &amp; Split Cross-Section (01:09)</strong></summary>

Importing `pit_boundary_and_haul_roads.dxf`, draping `aerial_orthophoto.tif`, live `X/Y/Z` pointer HUD &amp; Status Bar tracking, `Plan`/Coordinate Cage/`Isometric`/display lenses, and synchronized `3D + Sec` split cross-section.

https://github.com/user-attachments/assets/39423492-74a2-4c7a-9bcc-56b0b879e22c

</details>

<details>
<summary><strong>Part 12 — Interactive 3D CAD Drawing, Measurement, Drafting &amp; Clip Box (01:21)</strong></summary>

Drawing a new 3D CAD string live, measuring 3D distance &amp; slope, offsetting &amp; draping strings onto the DTM, saving &amp; recalling named viewpoints, and slicing with the interactive 3D Clip Box.

https://github.com/user-attachments/assets/eb6d0fcb-0faa-4cee-9e1d-a0f8ce81f776

</details>

<details>
<summary><strong>Part 13 — Stage 2a Geology: Strip Logs, Seam Correlation &amp; Fence Diagram (00:54)</strong></summary>

Inspecting downhole graphic strip logs, auditing the Seam Correlation table across `1,000` holes, and loading an interactive West→East 3D Fence Diagram.

https://github.com/user-attachments/assets/0fbed47b-8e1e-48fc-816f-bd5e814cb142

</details>

<details>
<summary><strong>Part 14 — Stage 2b Geology: Stratigraphy, Kriging, Grid Math &amp; Quality QA (01:12)</strong></summary>

Building multi-seam stratigraphy &amp; 3D contours, creating &amp; kriging the 3D block model, running **Grid Math** with **Overlay on 3D Terrain**, and inspecting Ash vs CV OLS regression + directional swath profiles.

https://github.com/user-attachments/assets/6aa96659-4cc5-4c6c-baa2-abee7d7744bd

</details>

<details>
<summary><strong>Part 15 — Stage 3a Mine Design: Max-Flow Pit, Slopes, Pushbacks &amp; Cut/Fill (01:21)</strong></summary>

Running OR-Tools Max-Flow ultimate pit optimization (`RF_40 ★`), materializing auto-carved excavation shells, projecting 4-sector slope domains &amp; haul ramps, generating nested pushbacks, and computing cut/fill volumes.

https://github.com/user-attachments/assets/39a09c23-a1b1-48f0-a2b5-ed27df66d66f

</details>

<details>
<summary><strong>Part 16 — Stage 3b Mine Design: Mining Model &amp; Kuz-Ram Drill &amp; Blast (01:12)</strong></summary>

Slicing the geological model into `266` schedulable mining blocks (`260` precedence rules) and generating a Kuz-Ram drill &amp; blast pattern with `X50`/`X80`, Rosin-Rammler PSD, timing contours, USBM PPV, and 3D preview.

https://github.com/user-attachments/assets/82827818-b000-4240-901e-6306c13cffeb

</details>

<details>
<summary><strong>Part 17 — Stage 4 Production Scheduling: MILP, 4 Tabs, 4D &amp; Compare (01:26)</strong></summary>

Creating a draft on `Year 1 Monthly Plan`, auto-precedence, OR-Tools MILP optimization (`61` tasks, `48.18 Mt`, `Mass Balanced`), 4D playback, `Task Table`, `Quality &amp; Blending`, `Explanations &amp; Constraints`, `Fork`, `Compare`, and immutable `Published` baseline.

https://github.com/user-attachments/assets/57469829-baed-44c7-b745-28840873e273

</details>

<details>
<summary><strong>Part 18 — Float-Sink Washability CSV Format (00:42)</strong></summary>

Inspecting `seam4_float_sink_washability.csv` (`rd_cutpoint`, decimal `0.0–1.0` `cumulative_yield`, `product_ash`, `product_cv`, `reject_ash`) and energy/moisture-basis conservation rules.

https://github.com/user-attachments/assets/a52d08da-869b-45aa-ba66-d60bf1a069fa

</details>

<details>
<summary><strong>Part 19 — Stage 5a Material Flow, CHPP Tromp Curves &amp; Stockpiles (01:28)</strong></summary>

Building the standard pit-to-loadout flowsheet, uploading `seam4_float_sink_washability.csv`, sliding live RD cutpoints (`1.40 → 1.50 → 1.60 → 1.50`), running `Simulate Circuit`, optimizing coupled flow &amp; CHPP, and checking stockpiles.

https://github.com/user-attachments/assets/3b46837c-e3fd-40b3-a816-9c876a9108d2

</details>

<details>
<summary><strong>Part 20 — Stage 5b 3D Haulage Rimpull &amp; Fleet Sizing (00:54)</strong></summary>

Evaluating rimpull cycle time across real 3D haul road grades and sizing peak and period-by-period truck fleet counts directly from scheduled tonnes.

https://github.com/user-attachments/assets/8432ca51-458d-49bc-9c5b-69b1975f2280

</details>

<details>
<summary><strong>Part 21 — Stage 6 Budgeting, Dated XIRR, Tornado &amp; Monte Carlo (01:07)</strong></summary>

Configuring `Cost &amp; Price Deck`, reviewing LOM Cashflow/NPV/dated XIRR &amp; Unit-Cost Margin Waterfall, `±15%` Tornado sensitivity, `1,000`-trial correlated Monte Carlo (`P10`/`P50`/`P90`, `VaR 5%`), and `Compare All Scenarios`.

https://github.com/user-attachments/assets/bec892b5-4b35-40bd-9289-79a133e3dd36

</details>

<details>
<summary><strong>Part 22 — Stage 7a CP-SAT Shift Rostering, Leave/PM &amp; Handover Sheet (01:38)</strong></summary>

Setting up rotating templates &amp; crews, registering operators &amp; units (with API-enforced dated certifications), blocking Leave &amp; PM windows, solving the `Short-Term 14d Shifts` CP-SAT roster (`15` manned / `13` unmanned), and previewing the printable **Shift Supervisor Handover Sheet**.

https://github.com/user-attachments/assets/0bab5332-9d78-4094-9955-35575b9f8b37

</details>

<details>
<summary><strong>Part 23 — Reconciliation Actuals CSV Format (01:09)</strong></summary>

Column breakdown of `operational_actuals_q1.csv` (`record_date`, `source_type`, `area_or_node`, `tonnes`, `ash`, `cv`, `notes`), `2026-01-01` horizon alignment, and strict single-source `F1`/`F2`/`F3` guardrails.

https://github.com/user-attachments/assets/60600af9-3634-4346-a57f-f185ff85debf

</details>

<details>
<summary><strong>Part 24 — Stage 7b Recon (F1/F2/F3), SAMREC/JORC, Diagnostics, Admin &amp; Ctrl+K (01:41)</strong></summary>

Uploading actuals for real `F1 2.9%` / `F2 98.2%` / `F3 2.8%` reconciliation, generating &amp; previewing the Dual SAMREC/JORC Technical Drafting Memo (`Print / Save PDF`), exporting from **Diagnostics**, viewing **Admin &amp; Compliance**, opening the **Workflow Guide**, and filtering `Ctrl+K`.

https://github.com/user-attachments/assets/7695f61b-b63b-41e7-9b04-71f510a2ab52

</details>

---

## Workspace Showcase

> All **14** screenshots below are live, cursor-free `1920×1080` captures of the **Mpumalanga North Colliery** (`EPSG:32735`, `1,000` boreholes, `18` modeled surfaces, `6,720` block-model cells, `266` mining areas) workspace.

<table>
  <tr>
    <td width="50%">
      <strong>1. Synchronized 3D + 2D Cross-Section &amp; Live XYZ Pointer HUD</strong><br />
      <img src="docs/screenshots/01-live-3d-xyz-hud-split-section.png" alt="Synchronized 3D Carved Pit and 2D Geological Cross-Section with Live XYZ Pointer HUD" width="100%" />
    </td>
    <td width="50%">
      <strong>2. Coal Quality Analytics (Ash % vs CV OLS &amp; Spatial Swath)</strong><br />
      <img src="docs/screenshots/02-geology-stratigraphy-quality-qa.png" alt="Coal Quality Analytics Scatter Fit and E-W Swath Profile" width="100%" />
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>3. 3D Max-Flow Ultimate Pit Optimizer (RF_40–RF_110)</strong><br />
      <img src="docs/screenshots/03-max-flow-pit-optimizer.png" alt="3D Carved Pit and Nested Revenue Factor Max-Flow Pit Optimizer" width="100%" />
    </td>
    <td width="50%">
      <strong>4. Cunningham Kuz-Ram Drill &amp; Blast + USBM PPV</strong><br />
      <img src="docs/screenshots/04-kuzram-drill-blast.png" alt="Kuz-Ram Fragmentation PSD and Detonation Timing Map" width="100%" />
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>5. OR-Tools MILP 12-Month Production Gantt</strong><br />
      <img src="docs/screenshots/05-ortools-production-gantt.png" alt="OR-Tools MILP 12-Month Production Gantt Timeline" width="100%" />
    </td>
    <td width="50%">
      <strong>6. Schedule ROM Quality &amp; Blending Compliance</strong><br />
      <img src="docs/screenshots/06-schedule-quality-blending.png" alt="Schedule ROM Quality Blending and Spec Compliance Chart" width="100%" />
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>7. Coupled Material Flow &amp; CHPP Network Canvas</strong><br />
      <img src="docs/screenshots/07-material-flow-network.png" alt="7-Node 7-Arc Material Flow and CHPP Network Canvas" width="100%" />
    </td>
    <td width="50%">
      <strong>8. Float-Sink Washability &amp; Multi-Stage RD Cutpoints</strong><br />
      <img src="docs/screenshots/08-wash-plant-tromp-cutpoints.png" alt="Float-Sink Washability Curve and Multi-Stage CHPP Circuit Simulation" width="100%" />
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>9. 3D Haulage Rimpull Cycle &amp; Truck Fleet Sizing</strong><br />
      <img src="docs/screenshots/09-3d-haulage-rimpull-fleet.png" alt="3D Haulage Rimpull Speed Profile and Period Truck Fleet Sizing" width="100%" />
    </td>
    <td width="50%">
      <strong>10. LOM Cashflow, NPV &amp; Unit-Cost Margin Waterfall</strong><br />
      <img src="docs/screenshots/10-budget-cashflow-waterfall.png" alt="Life-of-Mine Cashflow Chart and Unit-Cost Margin Waterfall" width="100%" />
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>11. Tornado Sensitivity &amp; 1,000-Trial Monte Carlo NPV Risk</strong><br />
      <img src="docs/screenshots/11-monte-carlo-npv-risk.png" alt="Tornado Sensitivity Bars and 1,000-Trial Monte Carlo NPV Histogram S-Curve" width="100%" />
    </td>
    <td width="50%">
      <strong>12. OR-Tools CP-SAT Shift &amp; Crew Roster Matrix</strong><br />
      <img src="docs/screenshots/12-shift-crew-roster.png" alt="OR-Tools CP-SAT Shift and Crew Roster Matrix with 100% Coverage" width="100%" />
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>13. Planned-vs-Actual Reconciliation (F1 / F2 / F3)</strong><br />
      <img src="docs/screenshots/13-reconciliation-f1-f2-f3.png" alt="Planned-vs-Actual Reconciliation F1 F2 F3 and Stockpile Survey Adjustment" width="100%" />
    </td>
    <td width="50%">
      <strong>14. Dual SAMREC (2016) + JORC (2012) Drafting Memo</strong><br />
      <img src="docs/screenshots/14-samrec-jorc-compliance.png" alt="Dual SAMREC 2016 and JORC 2012 Compliance Drafting Memo with SHA-256" width="100%" />
    </td>
  </tr>
</table>

---

## 7-Stage Open-Cast Engineering Pipeline

Workspace navigation follows a progressive 7-stage engineering ribbon backed by 15 dockable Dockview panels and a keyboard-first `Ctrl+K` / `⌘K` Command Palette (`CommandPaletteModal`):

| Stage | Workbench & Engines | Key Capabilities |
| :--- | :--- | :--- |
| **1. Data & CAD** | `CadDraftingPanel`, `LayerTreePanel`, `PropertiesInspectorPanel`, `SectionViewerPanel`, `ProjectSetupModal` | Multi-format ingestion (4-table CSV boreholes, AutoCAD DXF with `INSERT`/bulge/arc support, Esri ASCII grids, GeoTIFF/ECW orthophotos with CRS reprojection, Surfer/GeoJSON), **flexible multi-granularity & hybrid planning calendars** (`Shift`/`Day`/`Week`/`Fortnight`/`Month`/`Quarter`/`SemiAnnual`/`Year`/`Custom`/`Hybrid`, IANA timezone, week-start, FY start month, inline edit/recompute, strict split/merge, FK-safe delete & PostgreSQL `EXCLUDE USING gist` overlap guard), Float64 floating-origin precision, **always-visible live 3D pointer XYZ coordinate HUD** (`ViewportCursorCoordsHud` with 3-tier BVH/datum/sky raycasting & synced `CadStatusBar`), 3D CAD string geometry (offset, fillet, smooth, densify, simplify, TIN drape, hole-preserving `Union` / `Intersect` / `Subtract` booleans, aggregate multi-component area, authenticated DXF export), `3D + Sec` synchronized split cross-sections (`E–W Pit`, `N–S Pit`, `NW–SE`). |
| **2. Geology** | `GeologyToolsPanel`, `Viewport3DPanel` | `PyKrige` 2D & true 3D Ordinary Kriging with unified anisotropic transform across PyKrige and fallback paths, multi-seam stratigraphic surface gridding, canonical per-factor modifying-factor provenance (`dilution_ash`, `waste_density`, `bow_depth_m`), seam correlation matrix, borehole fence correlation diagrams, Grid Math & economic strip-ratio cut-off corridors, variography, directional swath validation, and **Coal Quality Analytics** (`Ash % vs CV MJ/kg` OLS regression `R²` & `E–W`/`N–S` swath profiles). |
| **3. Mine Design** | `MineDesignPanel` | **3D Max-Flow / Min-Cut Ultimate Pit Optimizer** (`PitOptimizerService` via OR-Tools `SimpleMaxFlow` across Revenue Factors `0.40`–`1.20` using native exact closure or volume-conserving super-cell aggregation, exact axial/diagonal slope-cone validation, unclamped robust NPV shell ranking & solved-depth materialization), **corner-preserving lidless downward pit shells** with ear-clipped concave floor triangulation, winding audit & **crest-ring terrain carving with automatic 3D viewport terrain swap**, exact mid-section prismoidal volumes, pre-clamp haul-ramp terrain clearance audit, nested pushback phasing, Geo-to-Mining-Model bench block slicing, dump cut/fill volumes, and **Cunningham Kuz-Ram Drill & Blast** (`X50`/`X80`, uniformity `n`, 14-point Rosin-Rammler PSD, `v_cut`/`echelon`/`row_by_row` timing, `8 ms` MIC, USBM PPV vibration). |
| **4. Schedule** | `ScheduleGanttPanel`, `Viewport3DPanel`, `ScheduleExportModal` | Unified **OR-Tools MILP (`SCIP`/`CBC`/`GLOP`)** LOM scheduler with preflight calendar/horizon validation (`422` before persisting), synced async `/optimization/jobs` parameter forwarding, slice mass conservation, original-order vertical bench precedence across fully and partially pinned slices, explicit `PrecedenceRule` lag sequencing, unique `(horizon_id, period_id)` targets, Draft -> Fork -> Immutable Published versioning, **Next-Gen 4D Excavation Visualization** (`playback-4d` & dynamic `eop-surface`, 5-state excavation language, `EOP Void`/`Ghost`/`Sequence Wave` mined-out styles, 6 color themes, `Isolate Active Bench`, dynamic stockpile scaling, Live 4D Period Telemetry Banner, site-aware seam legend), **Multi-Format Stakeholder Schedule Export Suite** (Interactive HTML Deck w/ live 2D SVG pit scrubber, Board-Pack PDF, 7-sheet `openpyxl` `.xlsx` w/ native charts, 3D DXF, GeoJSON, MS Project XML, CSV/ZIP, 1080p PNG Snapshot, Storyboard & WebM Timelapse), and **Schedule Quality & Blending** compliance tracking (`Ash %`, `CV MJ/kg`, strip ratio thresholds). |
| **5. Plant & Blend** | `MaterialFlowPanel`, `HaulagePanel` | Multi-period **OR-Tools MILP** coupling mining tonnes through ROM stockpiles (`StagedStockpile` with FIFO reclaim & delayed `BuildSpec` auto-assignment), **per-stream CHPP reject-arc quality constraints & persisted reject quality**, persisted & mandatory stockpile assay coverage, strict basis-aware canonical quality validation (rejecting cross-basis/key collisions & silent fallbacks), idempotent optimizer-to-stockpile sync, linear blending constraints, **Tromp Partition Curve (`Ep`)** multi-stage CHPP washability optimization (`@xyflow/react` network canvas), plus 3D rimpull haulage truck cycle simulation & fleet sizing. |
| **6. Budget** | `BudgetingPanel` | Full LOM economic valuation: dual-axis Period Revenue / OPEX+CAPEX / Cumulative FCF chart, Unit-Cost Margin Waterfall (`$/Saleable t`), Cost & Price Deck editor, `±15%` Tornado Sensitivity, **elapsed-year multi-bracket dated XIRR** (converging on deep-negative returns with explicit `irr_status`), **shared deterministic & 1,000-Trial Monte Carlo NPV Risk Engine** bankability gates (`P10`/`P50`/`P90`, `VaR 5%`, `Prob(NPV > 0)`, covariance eigenvalue checks), tri-state coal/waste/unknown classification, explicit `calendar_id` selection with exclusion provenance, depreciation horizon-tail disclosure, Multi-Scenario Ranking with stale-request abort safety, and print-ready HTML/PDF + CSV exports. |
| **7. Ops & Reports** | `ShiftRosterPanel`, `ReconciliationPanel`, `DiagnosticsPanel`, `AdminPanel` | **OR-Tools CP-SAT** non-destructive shift & crew rostering (`2D/2N/4O`, `7-on/7-off`, custom templates, persisted fatigue rule sets, calendar-day sliding-window consecutive caps, **fail-closed safety-dated personnel qualifications** rejecting undated or inverted-window certs) with printable Shift Supervisor Handover Sheets; **like-for-like horizon-scoped reconciliation** (`F1`/`F2`/`F3` with no fabricated ratios when counterpart actuals are absent & survey auto-depletion); RBAC user & audit governance; **Executive Packs** and **SAMREC (2016) / SANS 10320 & JORC (2012) Table 1 Technical Drafting Memos** (`DRAFT — Not for Statutory Sign-Off`, fail-closed missing inputs, per-factor provenance badges, full-payload SHA-256). |

---

## Key Engineering & Security Hardening (`v2.13.0` → `v2.059.000`)

- **Ninth Deep Audit Remediation — Waves 45–48 (`v2.056.000`–`v2.059.000`, in progress through `v3.000.000`):** Triple-digit `X.YYY.ZZZ` versioning policy, conformal 2D partial-terrain pit clipping, exact triangle-pair prismoidal cut/fill volumes with `Δz=0` splitting and `unary_union` area deduplication, watertight staggered-RL vertical pillar Z-chain zip EOP meshes, universal `MAX_COORD_ABS` / overflow / atomic rollback persistence & `GEO-M1..M7` fixes (`GEO-8-04`, `GEO-9-01..04`, `SEC-9-01`); durable job lease backfill (`l8a2b3c4d5e6`), queued TTL/NULL-lease reaping, lifespan executor restart safety, fenced sync runner with `FOR UPDATE` & `lease_expires_at >= now`, unified locking and `Published`/`Archived` immutability across schedule/flow/shift writers, and `DecisionExplanation` dedup (`JOB-9-01..03`, `FLOW-9-01`); cross-calendar CP-SAT fatigue parity across all 4 families, persisted-UTC DST sorting/bounds & 25h fall-back roll-up, mixed indexed+period-less UTC precedence with calendar-derived lag, unified `start_start` (`0.0%` default) and `lag=0` sub-period `finish_start` timing with `kpi_tags` UTC fold preservation (`SOL-9-01..06`); plus scale-invariant Rolle-Cascade XIRR with O(1) coefficient scaling and odd-multiplicity root handling, canonical cumulative DXF/GeoJSON/HTML-deck exports with shared DST durations & collinear polygon guards, and `useAsyncContextGuard` async race protection across 9 panels/modals (`FIN-9-01`, `EXP-9-01..06`).

- **Eighth Deep Audit Closure — Waves 39–44 (`v2.50.0`–`v2.55.0`):** Single-source fail-loud `VERSION` & container smoke CI (`DEP-8-01..05`); conformal PSLG watertight EOP clipping, lazy `STRtree`-indexed `TINSurface`, Sloan breakline CDT & pit carving (`GEO-8-01..07`); durable PostgreSQL `optimization_jobs` `FOR UPDATE SKIP LOCKED` leases, fencing tokens, heartbeat cancellation, strict `allow_inf_nan=False` boundaries & atomic spatial imports (`JOB-8-01`, `SEC-8-01/02`); UTC-instant DST contract (`j6e0f1a2b3c4`), exact Rolle-Cascade dated XIRR, precedence & shift fatigue parity (`FIN-8-01..06`, `SOL-8-01/02`); DST-aware MSP XML, always-filtered export bundles with `Playback4DService` parity, monotonic phased 3D DXF slices, version-scoped `shift_assignments` (`k7f1a2b3c4d5`, `ON DELETE CASCADE`), shared `ResourcePeriodParameters` protection & UI race guards (`EXP-8-01..08`); and deployable ops artifacts ([`docs/monitoring/alerts.yml`](docs/monitoring/alerts.yml), [`scripts/backup_and_verify.sh`](scripts/backup_and_verify.sh), [`docker-compose.ops.yml`](docker-compose.ops.yml)) with RPO/RTO runbook overhaul (`DEP-8-06`).

- **Seventh Deep Audit Closure — Waves 31–38 (`v2.42.0`–`v2.49.0`):** Hardened HTML stakeholder decks with strict CSP + DOM-safe SVG and neutralized XLSX/CSV/DXF/ASCII .str/XML injection; enforced per-site RBAC (`user_can_write_site`) and zero-mutation viewer paths; closed ORM/Core/bulk/ON-CONFLICT/raw-SQL tenant guard bypasses; rolled out `FiniteBaseModel` across 33 routers/schemas; migrated async solves to DB-backed `optimization_jobs` with strict `0.0` unknown quality coverage; unified canonical site-local timezone contract (`time_contract.py`), AND-semantic precedence validation, and zero-capacity haulage off-periods; shipped Option A multi-calendar chronological 4D timelines, clipped CDT EOP TIN surfaces, watertight concave pit caps, and clipped cut/fill volumes; replaced grid-only IRR with exact polynomial/extremum bracketing, decoupled reconciliation coverage warnings, and fixed multi-format schedule exports; synced 4D/Gantt/EOP/CAD pagination/export modal a11y with per-version async job isolation; and hardened production Compose (`!reset []`, `COOKIE_SECURE=true`, `REDIS_PASSWORD` injection, non-root pinned Nginx on `:8080`, edge `X-Forwarded-For $remote_addr`, static-asset CSP), fail-closed migrations (`SIX-08`), workflow-run-bound provenance + opt-in `REQUIRE_SIGNED_TAGS`, Hypothesis property tests, 500-block 4D/EOP benchmark, and [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md).

- **PostgreSQL-First Migrations & Sixth-Audit Closure (`v2.34.0`–`v2.39.0`):** Eliminated SQLite-only `rowid` migrations with portable preflights & live **PostGIS 16 `postgres-migrations` CI**, enforced `SECRET_KEY` fail-fast & CIDR proxy support, restored full async `/optimization/jobs` parameter parity & legacy `422` validation, unified `working_hours` & manual/solver roll-ups, persisted `opening_quality_coverage` & `ParcelTracked` coverage recomputation, fail-closed CHPP bounds & shared `evaluate_default_chpp_fallback()`, terrain-conforming Steiner Delaunay pit floor clearance oracle (zero interior penetrations on concave funnels), reconciliation window validation/proration/vintage lag warnings & survey exclusivity, and fail-closed budget bankability gates with token-Set UI busy tracking.
- **4D Excavation Visualization & Stakeholder Export Suite (`v2.40.0`–`v2.41.0`):** Added `GET /schedule/versions/{id}/playback-4d` & `/eop-surface/{period_id}`, 5-state excavation visual language (`Active Coal`, `Active Waste`, `Partial`, `Mined-Out`, `Future`), 3 mined-out styles, 6 themes, dynamic site-aware legends, `ScheduleExportModal` + 7 export formats (`html_deck`, `pdf`, `xlsx`, `dxf`, `geojson`, `msp_xml`, `csv_zip`), 3D snapshot/storyboard/WebM capture, sanitized CSV/ZIP exports, and `viewer` read-only POST RBAC alignment.

- **Flexible Multi-Granularity Calendars & Referential Integrity:** Full DST/offset wall-time normalization, anchored month-end/leap-year generation, independent split flag recomputation, inline UI editing of timezone/week-start/FY start (`PUT /calendar/{id}`), demand/horizon FK enforcement (`409` on conflict), and PostgreSQL `EXCLUDE USING gist` concurrent non-overlap constraint (`d0e4f5a6b7c8`).
- **Pit Geometry, Optimizer & Kriging Fidelity:** Lidless downward excavation shells with exact corner preservation, ear-clipped concave floor triangulation + winding audit, crest-ring terrain carving with automatic 3D terrain swap, exact prismoidal volumes, pre-clamp ramp clearance audit, unclamped robust NPV shell selection, solved-depth materialization, and shared anisotropic Kriging transform across PyKrige and fallback paths.
- **Production, Flow, Stockpiles & Shift Safety:** Original-order vertical precedence across fully/partially pinned slices, unique `(horizon_id, period_id)` targets, per-stream CHPP reject quality enforcement, persisted mandatory stockpile assay coverage, strict basis-aware canonical quality checks, idempotent stockpile sync, persisted fatigue rule sets, calendar-day consecutive-shift caps, and fail-closed safety-dated personnel qualifications.
- **Like-for-Like Reconciliation, Valuation & Statutory Drafting Memos:** Site-scoped and horizon-filtered reconciliation with zero fabricated `F2`/spatial ratios, per-factor modifying-factor provenance (`dilution_ash`, `waste_density`, `bow_depth_m`), elapsed-year multi-bracket dated XIRR, shared deterministic/Monte Carlo bankability gates, tri-state material classification, and depreciation horizon-tail disclosure.
- **Enterprise Security, Observability & Resilience:** ORM tenant isolation across `SELECT`, `count()`, subqueries/CTEs, bulk `UPDATE`/`DELETE`, and `sites` ownership; HttpOnly `SameSite=Lax` cookie refresh rotation with dual-path legacy cookie cleanup and login/refresh/logout CSRF origin checks; atomic DB-backed rate limiting; idempotent Redis Lua multi-worker metrics flush + Prometheus scrape-token wiring (`docs/monitoring/prometheus.yml`); real lazy-chunk `ErrorBoundary` recovery (`createReloadableLazy`); and SHA-pinned release workflow attaching `provenance.json` + `SHA256SUMS.txt`.

*Full wave-by-wave details, PRs, and migrations are documented in [`CHANGELOG.md`](CHANGELOG.md) and [GitHub Releases](https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases).*

---

## Architecture & Tech Stack

- **Backend (`backend/`)**: FastAPI, SQLAlchemy 2, Alembic (`75`-table ORM schema / `76` physical tables incl. `alembic_version`, PostgreSQL `EXCLUDE USING gist` overlap constraint & integrity indexes), PostgreSQL (primary production DB; enforced when `ENVIRONMENT=production`) / SQLite (portable dev/demo/unit tests), pinned `requirements.lock`, Google OR-Tools (`ortools`), NumPy, SciPy, PyKrige, Shapely, Rasterio, PyProj, ezdxf, openpyxl, WeasyPrint, `bcrypt` + `PyJWT` HS256 auth, HttpOnly `SameSite=Lax` cookie refresh rotation with login/refresh/logout CSRF origin checks, ORM tenant isolation (`SELECT`, `count()`, subqueries/CTEs, bulk `UPDATE`/`DELETE`, `sites` ownership), atomic DB rate limiting, idempotent Redis Lua multi-worker metrics + Prometheus scrape/alerting config ([`docs/monitoring/prometheus.yml`](docs/monitoring/prometheus.yml), [`docs/monitoring/alerts.yml`](docs/monitoring/alerts.yml)), and DB-backed session revocation & audit logs (**36 mounted API routers** incl. `Schedule Export Suite`).
- **Frontend (`frontend/`)**: React 19, Vite 7, Tailwind CSS v4, Dockview (`dockview`), Three.js + React Three Fiber (`@react-three/drei`, `@react-three/fiber`, `three-mesh-bvh`), XYFlow (`@xyflow/react`), Zustand (`workspaceStore.js`), and Lucide icons, with `0` full-tree `npm audit` vulnerabilities, live 3D pointer XYZ tracking (`pointerTracker.js`), 4D excavation playback, multi-format stakeholder exports, and real lazy-chunk `ErrorBoundary` recovery (`createReloadableLazy`).
- **Docs, CI & Reporting**: OpenAPI-generated [`docs/API_DOCUMENTATION.md`](docs/API_DOCUMENTATION.md) with CI drift/PostGIS-migration/full-tree-audit checks (`.github/workflows/ci.yml`), SHA-pinned GitHub Releases workflow (`.github/workflows/release.yml`) with **OIDC Build Provenance Attestations** (`provenance.json` + `SHA256SUMS.txt`), SAMREC (2016) / SANS 10320 & JORC (2012) Table 1 Technical Drafting Memos (requiring independent Competent Person review and sign-off), Executive Mine Planning Packs, LOM Financial Budget Printouts, and Multi-Format Stakeholder Schedule Exports.

---

## Quickstart

### Option A — Docker Compose (PostgreSQL + FastAPI + Nginx)

Copy `.env.example` to `.env`, set a strong `SECRET_KEY` and `POSTGRES_PASSWORD`, then launch:

```bash
cp .env.example .env
docker compose up --build
```

- **Web App:** `http://localhost:3000`
- **API & Swagger Docs:** `http://localhost:8000/docs`

*(Alembic migrations run automatically once via `backend/docker-entrypoint.sh` using a single advisory lock before `exec`ing Uvicorn.)*

For production deployments behind a TLS terminator, always use the hardened production overlay (see [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md) for required env vars, `pg_dump`/`pg_restore` backups, strict migrations, and monitoring):

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Optional monitoring (`prometheus` + `alerts.yml`) and backup verification (`scripts/backup_and_verify.sh`):

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.ops.yml --profile ops up -d prometheus
BACKUP_DIR=/var/backups/mineopt ./scripts/backup_and_verify.sh
```

### Option B — Local Development

**Backend (Python 3.12+):**
```bash
cd backend
pip install -r requirements.txt
alembic upgrade head
python -m app.cli create-admin --username admin --password "ChooseAStrongPassword!"
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

**Frontend (Node 20+):**
```bash
cd frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173/` and sign in with your created account.

### Optional: Seed a Self-Contained Demo Mine Site

`generate_real_world_colliery.py` requires no external files and builds a complete `2.4 km × 1.8 km` (`EPSG:32735`) synthetic colliery dataset (`1,000` boreholes, DTM, AutoCAD DXF, GeoTIFF orthophoto, float-sink washability, and Q1 actuals):

```bash
cd backend
export MINEOPT_DEMO_PASSWORD="ChooseALocalDemoPassword!"
python scripts/generate_real_world_colliery.py
```

For importing real public-domain **USGS Data Series 713** borehole tables placed under `sample_mine_data/usgs_prb_raw/`, see [sample_mine_data/README.md](sample_mine_data/README.md).

---

## Verification & Quality Gates

All core engineering engines and UI panels are covered by automated tests:

```bash
# Backend unit, security, solver oracle, property, migration & OpenAPI drift suites (706 tests)
cd backend && pytest -q

# Root ASGI module resolution check (2 tests)
PYTHONPATH=. pytest tests -q

# Alembic round-trip, Ruff fatal checks & scoped mypy
cd backend && alembic upgrade head && ruff check app tests --select E9,F821,F822,F823,F601,F632,F701,F702,F704,F706

# OpenAPI reference freshness check
python backend/scripts/generate_api_docs.py --check

# Frontend ESLint, Jest (26 suites / 73 tests), and Vite production build
cd frontend && npm run lint && npm test -- --watchAll=false && npm run build
```

---

## Versioning & Releases

MineOpt Pro tracks a single source of truth in [`VERSION`](VERSION) (loaded by `backend/app/version.py` and mirrored in `frontend/package.json`) using **effort- and impact-proportional Semantic Versioning (`MAJOR.MINOR.PATCH`)** with unbounded numeric segments:

- **`PATCH` (`x.y.Z`)** — Bug fixes, single focused UI/UX enhancements, docs, CI, or release automation updates.
- **`MINOR` (`x.Y.0`)** — Backwards-compatible multi-component features, new workbenches, or multi-subsystem hardening stages.
- **`MAJOR` (`X.0.0`)** — Deliberate breaking architectural, API, or database-contract overhauls.

Full release history and downloadable assets are published on [GitHub Releases](https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases) (automated by [`.github/workflows/release.yml`](.github/workflows/release.yml)), with detailed notes in [`CHANGELOG.md`](CHANGELOG.md), [`docs/ENGINEERING_LOG.md`](docs/ENGINEERING_LOG.md), and governance rules in [`docs/RELEASE_POLICY.md`](docs/RELEASE_POLICY.md).

---

## Engineering & Regulatory Disclaimer

MineOpt Pro is open-source engineering software licensed under the [MIT License](LICENSE). All geological resource/reserve estimates, SAMREC/JORC compliance disclosures, slope stability geometries, Kuz-Ram blast fragmentation & vibration (PPV) predictions, and life-of-mine financial valuations generated by this software are engineering aids only and **must be independently reviewed, validated, and signed off by a qualified Competent Person / Registered Professional Engineer** prior to operational deployment, blasting execution, or public/statutory reporting.
