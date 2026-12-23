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
  <a href="https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases/tag/v2.11.0"><strong>Latest Release: v2.11.0</strong></a> &middot;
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

Play the narrated **Product Launch Trailer (`02:04` · sound included)** directly below — no external site required:

https://github.com/user-attachments/assets/f2502aca-66f9-4468-aa46-ade0f64204bf

<p align="center">
  <strong>Full 1080p on YouTube:</strong> <a href="https://youtu.be/XTvstfNampQ"><code>youtu.be/XTvstfNampQ</code></a> &middot;
  <strong>Offline 1080p MP4 (34.1 MB):</strong> <a href="https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases/download/v2.6.4/mineopt-pro-trailer.mp4">Release v2.6.4</a>
</p>

---

## Complete Beginner Setup & End-to-End Walkthrough (28:57)

Every chapter below plays **inline with sound** right inside GitHub — zero coding background required. Part 01 is expanded by default; click any chapter header to watch it inline, or watch the full continuous 1080p version on YouTube:

- **Full 1080p on YouTube (`28:57`):** [`https://youtu.be/Cyq-zHbvXVM`](https://youtu.be/Cyq-zHbvXVM)
- **Offline 1080p MP4 (`159.8 MB`):** [`mineopt-pro-setup-walkthrough.mp4` (Release v2.6.4)](https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases/download/v2.6.4/mineopt-pro-setup-walkthrough.mp4)
- *Includes dedicated on-screen data-format inspector plates explaining every expected file structure and supported alternative format (`.asc`/`.dxf`/`.xml`/`.grd`/`.tif`/`.csv`/`.xyz` DTMs, 4-table borehole CSV/TXT schemas, CAD strings, GeoTIFF/ECW aerial imagery, float-sink washability CSV, and operational actuals reconciliation CSV).*

<details open>
<summary><strong>Part 01 — Getting, Configuring &amp; Starting MineOpt Pro (03:13)</strong></summary>

Downloading the ZIP from GitHub, copying `.env.example` to `.env`, Docker Desktop vs manual Python/Node launch, real Alembic/admin startup log &amp; `/health` check. ([Jump on YouTube at `00:00`](https://youtu.be/Cyq-zHbvXVM?t=0))

https://github.com/user-attachments/assets/ed7b3ab0-d7f0-4090-aa2c-30f33e74ac6c

</details>

<details>
<summary><strong>Part 02 — Signing In &amp; Setting Up a New Mine (03:16)</strong></summary>

Signing in, touring the 7-stage workspace, creating `Mpumalanga North Colliery` (`EPSG:32735`), rock densities, Ash/CV quality specs, 12-month planning calendar &amp; fleets. ([Jump on YouTube at `03:13`](https://youtu.be/Cyq-zHbvXVM?t=193))

https://github.com/user-attachments/assets/43057bc2-3da6-4edb-a95e-5f5f411dfdfa

</details>

<details>
<summary><strong>Part 03a — Stage 1: DTM &amp; 4-Table Borehole Data Formats (04:57)</strong></summary>

On-screen data-format guides explaining every column and supported alternative format for Terrain DTMs (`.asc`, `.dxf`, `.xml`, `.grd`, `.tif`, `.csv`, `.xyz`) and 4-table boreholes (`collars`, `surveys`, `lithology`, `assays`). ([Jump on YouTube at `06:29`](https://youtu.be/Cyq-zHbvXVM?t=390))

https://github.com/user-attachments/assets/64cd4829-5efb-4ee6-9091-c692c4bba181

</details>

<details>
<summary><strong>Part 03b — Stage 1: CAD Strings, Aerial Imagery &amp; Live 3D XYZ HUD (03:38)</strong></summary>

Importing `1,000` boreholes (`0` warnings / `0` errors), DXF/STR string formats, GeoTIFF/ECW read-only aerial imagery draping, live 3D Pointer XYZ HUD sweep &amp; `3D + Sec` split cross-section view. ([Jump on YouTube at `11:27`](https://youtu.be/Cyq-zHbvXVM?t=687))

https://github.com/user-attachments/assets/da9bf17e-e20e-4770-bd9f-436dbf65469c

</details>

<details>
<summary><strong>Part 04 — Stage 2: Building the Geological Model (02:21)</strong></summary>

Seam correlation matrix, E–W fence diagram, multi-seam stratigraphy (`18` surface layers), 3D elevation contours, block model (`6,720` blocks) &amp; Ash vs CV quality analytics (`10,450` pairs, `R² 0.469`). ([Jump on YouTube at `15:05`](https://youtu.be/Cyq-zHbvXVM?t=905))

https://github.com/user-attachments/assets/d9001aa3-7fe3-45e3-8d16-c67de1d4314c

</details>

<details>
<summary><strong>Part 05 — Stage 3: Pit Design, Mining Blocks &amp; Blasting (02:42)</strong></summary>

Max-Flow Ultimate Pit Optimizer (`RF_40 ★`), nested pushbacks, 5-bench pit shell &amp; spiral haul ramp, `266` mining areas &amp; Kuz-Ram drill/blast (`71,111` holes, `X50/X80 318.3/549.9 mm`). ([Jump on YouTube at `17:26`](https://youtu.be/Cyq-zHbvXVM?t=1046))

https://github.com/user-attachments/assets/3be36e5a-96e3-43df-ae51-03fa38f6aa94

</details>

<details>
<summary><strong>Part 06 — Stage 4: 12-Month Production Scheduling (01:48)</strong></summary>

Draft version, auto-precedence, OR-Tools SCIP/MILP solve (`47.52 Mt`: `28.98 Mt` coal + `18.54 Mt` waste across `59` tasks), **Quality &amp; Blending** compliance chart, 4D playback, fork &amp; immutable publish. ([Jump on YouTube at `20:07`](https://youtu.be/Cyq-zHbvXVM?t=1208))

https://github.com/user-attachments/assets/249b6922-cbb8-4285-8214-78b4a4025924

</details>

<details>
<summary><strong>Part 07 — Stage 5: Wash Plant, Blending &amp; 3D Haulage (02:29)</strong></summary>

7-node/7-arc CHPP flowsheet, on-screen float-sink washability CSV format guide, live RD `1.50` cut-density simulation (`79.29%` yield), balanced mass flow &amp; rimpull fleet sizing (`14` CAT 785D trucks peak, `$28.75M` total haul cost). ([Jump on YouTube at `21:55`](https://youtu.be/Cyq-zHbvXVM?t=1316))

https://github.com/user-attachments/assets/c95ef421-a5b8-498d-afac-4d6aeafd5d6d

</details>

<details>
<summary><strong>Part 08 — Stage 6: Budget, Cashflow &amp; Financial Risk (02:06)</strong></summary>

Cost/price deck, LOM cashflow &amp; Unit-Cost Margin Waterfall (`$75.9` realized down to `$42.4/t` free margin), `±15%` tornado chart, 1,000-trial Monte Carlo (`P50 $905.51M`, `100%` Prob &gt; 0) &amp; scenario comparison. ([Jump on YouTube at `24:25`](https://youtu.be/Cyq-zHbvXVM?t=1465))

https://github.com/user-attachments/assets/7bc517a7-c4a9-4fb2-9c73-5e18e6acf5fd

</details>

<details>
<summary><strong>Part 09 — Stage 7: Crews, Actuals &amp; Technical Drafting Memos (02:26)</strong></summary>

Rotating crews &amp; personnel (`100%` coverage, `24` manned / `0` unmanned), on-screen Q1 actuals CSV format guide, `F1`/`F2`/`F3` reconciliation, Dual SAMREC (2016) + JORC (2012) drafting memo (`GTIS 261.67 Mt`, SHA-256 fingerprint) &amp; `Ctrl+K` quick-jump. ([Jump on YouTube at `26:31`](https://youtu.be/Cyq-zHbvXVM?t=1591))

https://github.com/user-attachments/assets/a4966217-ff1a-490b-8081-241d026c22f6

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
| **1. Data & CAD** | `CadDraftingPanel`, `LayerTreePanel`, `PropertiesInspectorPanel`, `SectionViewerPanel` | Multi-format ingestion (4-table CSV boreholes, AutoCAD DXF with `INSERT`/bulge/arc support, Esri ASCII grids, GeoTIFF/ECW orthophotos with CRS reprojection, Surfer/GeoJSON), Float64 floating-origin precision, **always-visible live 3D pointer XYZ coordinate HUD** (`ViewportCursorCoordsHud` with 3-tier BVH/datum/sky raycasting & synced `CadStatusBar`), 3D CAD string geometry (offset, fillet, smooth, densify, simplify, TIN drape, hole-preserving `Union` / `Intersect` / `Subtract` booleans, authenticated DXF export), `3D + Sec` synchronized split cross-sections (`E–W Pit`, `N–S Pit`, `NW–SE`). |
| **2. Geology** | `GeologyToolsPanel`, `Viewport3DPanel` | `PyKrige` 2D & true 3D Ordinary Kriging, multi-seam stratigraphic surface gridding, seam correlation matrix, borehole fence correlation diagrams, Grid Math & economic strip-ratio cut-off corridors, variography, directional swath validation, and **Coal Quality Analytics** (`Ash % vs CV MJ/kg` OLS regression `R²` & `E–W`/`N–S` swath profiles). |
| **3. Mine Design** | `MineDesignPanel` | **3D Max-Flow / Min-Cut Ultimate Pit Optimizer** (`PitOptimizerService` via OR-Tools `SimpleMaxFlow` across Revenue Factors `0.40`–`1.20` using native exact closure or volume-conserving super-cell aggregation, exact axial/diagonal slope-cone validation, Best/Worst/Specified NPV + 1-click 3D materialization), multi-sector pit shell & haul-ramp projection, nested pushback phasing, Geo-to-Mining-Model bench block slicing, dump cut/fill volumes, and **Cunningham Kuz-Ram Drill & Blast** (`X50`/`X80`, uniformity `n`, 14-point Rosin-Rammler PSD, `v_cut`/`echelon`/`row_by_row` timing, `8 ms` MIC, USBM PPV vibration). |
| **4. Schedule** | `ScheduleGanttPanel` | Unified **OR-Tools MILP (`SCIP`/`CBC`/`GLOP`)** LOM scheduler enforcing slice mass conservation, vertical bench & explicit `PrecedenceRule` lag sequencing, task pinning, Draft -> Fork -> Immutable Published versioning, Gantt-to-3D period playback, and **Schedule Quality & Blending** compliance tracking (`Ash %`, `CV MJ/kg`, strip ratio thresholds). |
| **5. Plant & Blend** | `MaterialFlowPanel`, `HaulagePanel` | Multi-period **OR-Tools MILP** coupling mining tonnes through ROM stockpiles (`StagedStockpile`), linear blending constraints, **Tromp Partition Curve (`Ep`)** multi-stage CHPP washability optimization (`@xyflow/react` network canvas), plus 3D rimpull haulage truck cycle simulation & fleet sizing. |
| **6. Budget** | `BudgetingPanel` | Full LOM economic valuation: dual-axis Period Revenue / OPEX+CAPEX / Cumulative FCF chart, Unit-Cost Margin Waterfall (`$/Saleable t`), Cost & Price Deck editor, `±15%` Tornado Sensitivity, **1,000-Trial Monte Carlo NPV Risk Engine** (`P10`/`P50`/`P90`, `VaR 5%`, `Prob(NPV > 0)`, histogram & S-curve), Multi-Scenario Ranking, and print-ready HTML/PDF + CSV exports. |
| **7. Ops & Reports** | `ShiftRosterPanel`, `ReconciliationPanel`, `DiagnosticsPanel`, `AdminPanel` | **OR-Tools CP-SAT** non-destructive shift & crew rostering (`2D/2N/4O`, `7-on/7-off`, custom templates, certifications, fatigue rules) with printable Shift Supervisor Handover Sheets; survey auto-depletion & `F1`/`F2`/`F3` reconciliation; RBAC user & audit governance; **Executive Packs** and **SAMREC (2016) / SANS 10320 & JORC (2012) Table 1 Technical Drafting Memos** (`DRAFT — Not for Statutory Sign-Off`, fail-closed missing inputs, full-payload SHA-256). |

---

## Architecture & Tech Stack

- **Backend (`backend/`)**: FastAPI, SQLAlchemy 2, Alembic (`72`-table ORM schema / `73` physical tables with Alembic version and integrity constraints/indexes), PostgreSQL (primary production DB; enforced when `ENVIRONMENT=production`) / SQLite (portable dev/demo/unit tests), pinned `requirements.lock`, Google OR-Tools (`ortools`), NumPy, SciPy, PyKrige, Shapely, Rasterio, PyProj, ezdxf, WeasyPrint, `bcrypt` + `PyJWT` HS256 auth + DB-backed session revocation & audit logs (**35 mounted API routers**: `auth`, `health`, `admin`, and 32 JWT/site-scope-protected domain routers).
- **Frontend (`frontend/`)**: React 19, Vite 7, Tailwind CSS v4, Dockview (`dockview`), Three.js + React Three Fiber (`@react-three/fiber`, `@react-three/drei`, `three-mesh-bvh`), XYFlow (`@xyflow/react`), Zustand (`workspaceStore.js`), and Lucide icons, with `0` production `npm audit` vulnerabilities and live 3D pointer XYZ tracking (`pointerTracker.js`).
- **Docs, CI & Reporting**: OpenAPI-generated [`docs/API_DOCUMENTATION.md`](docs/API_DOCUMENTATION.md) with CI drift/migration/audit checks (`.github/workflows/ci.yml`), automated GitHub Releases (`.github/workflows/release.yml`), SAMREC (2016) / SANS 10320 & JORC (2012) Table 1 Technical Drafting Memos (requiring independent Competent Person review and sign-off), Executive Mine Planning Packs, LOM Financial Budget Printouts, and Operational Schedule reports (JSON, formula-sanitized CSV, escaped HTML, Print-to-PDF).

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

*(Alembic migrations run automatically on backend container startup.)*

### Option B — Local Development

**Backend (Python 3.11 / 3.12):**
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
# Backend unit, security, solver oracle, migration & OpenAPI drift suites (375 tests)
cd backend && pytest -q

# Root ASGI module resolution check (2 tests)
PYTHONPATH=. pytest tests -q

# OpenAPI reference freshness check
python backend/scripts/generate_api_docs.py --check

# Frontend ESLint, Jest (15 suites / 38 tests), and Vite production build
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
