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
  <a href="docs/USER_GUIDE.md">User Guide</a> &middot;
  <a href="docs/API_DOCUMENTATION.md">API Reference</a> &middot;
  <a href="docs/DEVELOPER_GUIDE.md">Developer Guide</a> &middot;
  <a href="docs/requirements.md">Requirements</a> &middot;
  <a href="CONTRIBUTING.md">Contributing</a> &middot;
  <a href="SECURITY.md">Security</a>
</p>

---

**MineOpt Pro** is a CAD-first, 3D visual-centric open-cast mine planning platform uniting **Geological & Stratigraphic Modeling**, **Ultimate Pit Optimization**, **Kuz-Ram Drill & Blast Engineering**, **OR-Tools MILP Production Scheduling**, **Coupled Material Flow & CHPP Wash Plant Optimization**, **OR-Tools CP-SAT Shift Rostering**, **Life-of-Mine Budgeting & Monte Carlo NPV Risk**, and **SAMREC (2016) / SANS 10320 & JORC (2012) Compliance Reporting** inside a unified dockable engineering workspace.

---

## Product Trailer

<div align="center">
  <a href="https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases/download/v2.0.0/mineopt-pro-trailer.mp4">
    <img src="docs/media/trailer-poster.png" alt="Watch the MineOpt Pro 1080p Narrated Launch Trailer (2:13)" width="880" />
  </a>
  <p>
    <strong>Watch the full 1080p narrated launch trailer (2:13 · audio included):</strong>
    <a href="https://github.com/SIHLE-MTSHALI/MineOpt-pro/releases/download/v2.0.0/mineopt-pro-trailer.mp4"><code>mineopt-pro-trailer.mp4</code> (GitHub Release v2.0.0)</a>
  </p>
</div>

---

## Workspace Showcase

<table>
  <tr>
    <td width="50%">
      <strong>3D Carved Pit &amp; Max-Flow Ultimate Pit Optimizer (RF)</strong><br />
      <img src="docs/screenshots/01-pit-optimizer.png" alt="3D Carved Pit and Ultimate Pit Optimizer" width="100%" />
    </td>
    <td width="50%">
      <strong>Synchronized 3D + Cross-Section &amp; Quality Analytics</strong><br />
      <img src="docs/screenshots/02-split-section-geology.png" alt="Split 3D and 2D Cross-Section with Coal Quality Analytics" width="100%" />
    </td>
  </tr>
  <tr>
    <td width="50%">
      <strong>Cunningham Kuz-Ram Drill &amp; Blast + USBM PPV</strong><br />
      <img src="docs/screenshots/03-kuzram-drill-blast.png" alt="Kuz-Ram Fragmentation PSD and Detonation Timing Map" width="100%" />
    </td>
    <td width="50%">
      <strong>LOM Financial Studio &amp; 1,000-Trial Monte Carlo NPV</strong><br />
      <img src="docs/screenshots/04-budget-montecarlo.png" alt="Monte Carlo NPV Histogram S-Curve and Multi-Scenario Ranking" width="100%" />
    </td>
  </tr>
</table>

---

## 7-Stage Open-Cast Engineering Pipeline

Workspace navigation follows a progressive 7-stage engineering ribbon backed by 15 dockable Dockview panels and a keyboard-first `Ctrl+K` / `⌘K` Command Palette (`CommandPaletteModal`):

| Stage | Workbench & Engines | Key Capabilities |
| :--- | :--- | :--- |
| **1. Data & CAD** | `CadDraftingPanel`, `LayerTreePanel`, `PropertiesInspectorPanel`, `SectionViewerPanel` | Multi-format ingestion (4-table CSV boreholes, AutoCAD DXF, Esri ASCII grids, GeoTIFF/ECW orthophotos, Surfer/GeoJSON), Float64 floating-origin precision, 3D CAD string geometry (offset, fillet, smooth, densify, simplify, TIN drape, `Union` / `Intersect` / `Subtract` booleans, DXF export), `3D + Sec` synchronized split cross-sections (`E–W Pit`, `N–S Pit`, `NW–SE`). |
| **2. Geology** | `GeologyToolsPanel`, `Viewport3DPanel` | `PyKrige` 2D & true 3D Ordinary Kriging, multi-seam stratigraphic surface gridding, seam correlation matrix, borehole fence correlation diagrams, Grid Math & economic strip-ratio cut-off corridors, variography, directional swath validation, and **Coal Quality Analytics** (`Ash % vs CV MJ/kg` OLS regression `R²` & `E–W`/`N–S` swath profiles). |
| **3. Mine Design** | `MineDesignPanel` | **Exact 3D Max-Flow / Min-Cut Ultimate Pit Optimizer** (`PitOptimizerService` via OR-Tools `SimpleMaxFlow` across Revenue Factors `0.40`–`1.20` with Best/Worst/Specified NPV + 1-click 3D materialization), multi-sector pit shell & haul-ramp projection, nested pushback phasing, Geo-to-Mining-Model bench block slicing, dump cut/fill volumes, and **Cunningham Kuz-Ram Drill & Blast** (`X50`/`X80`, uniformity `n`, 14-point Rosin-Rammler PSD, `v_cut`/`echelon`/`row_by_row` timing, `8 ms` MIC, USBM PPV vibration). |
| **4. Schedule** | `ScheduleGanttPanel` | Unified **OR-Tools MILP (`SCIP`/`CBC`/`GLOP`)** LOM scheduler enforcing slice mass conservation, vertical bench & explicit `PrecedenceRule` lag sequencing, task pinning, Draft -> Fork -> Immutable Published versioning, Gantt-to-3D period playback, and **Schedule Quality & Blending** compliance tracking (`Ash %`, `CV MJ/kg`, strip ratio thresholds). |
| **5. Plant & Blend** | `MaterialFlowPanel`, `HaulagePanel` | Multi-period **OR-Tools MILP** coupling mining tonnes through ROM stockpiles (`StagedStockpile`), linear blending constraints, **Tromp Partition Curve (`Ep`)** multi-stage CHPP washability optimization (`@xyflow/react` network canvas), plus 3D rimpull haulage truck cycle simulation & fleet sizing. |
| **6. Budget** | `BudgetingPanel` | Full LOM economic valuation: dual-axis Period Revenue / OPEX+CAPEX / Cumulative FCF chart, Unit-Cost Margin Waterfall (`$/Saleable t`), Cost & Price Deck editor, `±15%` Tornado Sensitivity, **1,000-Trial Monte Carlo NPV Risk Engine** (`P10`/`P50`/`P90`, `VaR 5%`, `Prob(NPV > 0)`, histogram & S-curve), Multi-Scenario Ranking, and print-ready HTML/PDF + CSV exports. |
| **7. Ops & Reports** | `ShiftRosterPanel`, `ReconciliationPanel`, `DiagnosticsPanel`, `AdminPanel` | **OR-Tools CP-SAT** shift & crew rostering (`2D/2N/4O`, `7-on/7-off`, custom templates, certifications, fatigue rules) with printable Shift Supervisor Handover Sheets; survey auto-depletion & `F1`/`F2`/`F3` reconciliation; RBAC user & audit governance; **Executive Packs** and **SAMREC (2016) / SANS 10320 & JORC (2012) Table 1 Compliance Reports** (JSON / CSV / Print-to-PDF HTML / SHA-256). |

---

## Architecture & Tech Stack

- **Backend (`backend/`)**: FastAPI, SQLAlchemy 2, Alembic (`69`-table schema), PostgreSQL (primary production DB) / SQLite (portable dev/demo/unit tests), Google OR-Tools (`ortools`), NumPy, SciPy, PyKrige, Shapely, Rasterio, PyProj, ezdxf, WeasyPrint, `bcrypt` + `PyJWT` HS256 auth + DB-backed session revocation & audit logs (**35 mounted API routers**: `auth`, `health`, and 33 JWT-protected domain routers).
- **Frontend (`frontend/`)**: React 19, Vite 7, Tailwind CSS v4, Dockview (`dockview`), Three.js + React Three Fiber (`@react-three/fiber`, `@react-three/drei`, `three-mesh-bvh`), XYFlow (`@xyflow/react`), Zustand (`workspaceStore.js`), and Lucide icons.
- **Reporting & Exports**: SAMREC (2016) / SANS 10320 & JORC (2012) Table 1 Compliance Reports, Executive Mine Planning Packs, LOM Financial Budget Printouts, and Operational Schedule reports (JSON, CSV, HTML, Print-to-PDF).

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
# Backend unit, solver, compliance & report suites (350+ tests)
cd backend && pytest -q

# Root ASGI module resolution check
PYTHONPATH=. pytest tests -q

# Frontend ESLint, Jest (13 suites / 29 tests), and Vite production build
cd frontend && npm run lint && npm test -- --watchAll=false && npm run build
```

---

## Engineering & Regulatory Disclaimer

MineOpt Pro is open-source engineering software licensed under the [MIT License](LICENSE). All geological resource/reserve estimates, SAMREC/JORC compliance disclosures, slope stability geometries, Kuz-Ram blast fragmentation & vibration (PPV) predictions, and life-of-mine financial valuations generated by this software are engineering aids only and **must be independently reviewed, validated, and signed off by a qualified Competent Person / Registered Professional Engineer** prior to operational deployment, blasting execution, or public/statutory reporting.
