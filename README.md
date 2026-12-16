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
  <a href="docs/brand/BRAND_GUIDELINES.md">Brand Guidelines</a> &middot;
  <a href="docs/USER_GUIDE.md">User Guide</a> &middot;
  <a href="docs/API_DOCUMENTATION.md">API Reference</a> &middot;
  <a href="docs/DEVELOPER_GUIDE.md">Developer Guide</a> &middot;
  <a href="docs/requirements.md">Requirements</a>
</p>

---

**MineOpt Pro** is a CAD-first, 3D visual-centric open-cast mine planning platform uniting **Geological & Stratigraphic Modeling**, **Ultimate Pit Optimization**, **Kuz-Ram Drill & Blast Engineering**, **OR-Tools MILP Production Scheduling**, **Coupled Material Flow & CHPP Wash Plant Optimization**, **OR-Tools CP-SAT Shift Rostering**, **Life-of-Mine Budgeting & Monte Carlo NPV Risk**, and **SAMREC (2016) / SANS 10320 & JORC (2012) Compliance Reporting** inside a unified dockable engineering workspace.

---

## Brand Identity System

MineOpt Pro uses a flat Swiss geometric identity built on a **64×64 integer coordinate grid** (*Terraced M*: monolithic `M` typography + symmetric open-cast pit benches in upper negative space + Geodetic Amber `45°` mineral datum wedge). All primary marks, app icons, favicons, documentation, and HTML/PDF engineering reports share the exact vector geometry and monochrome-first discipline.

<p align="center">
  <img src="docs/brand/brand-sheet.png" alt="MineOpt Pro Brand Identity System" width="820" />
</p>

See [Brand Identity Guidelines](docs/brand/BRAND_GUIDELINES.md) for clear-space rules, color tokens (`#0F172A`, `#F8FAFC`, `#F59E0B`, `#D97706`), typography, and standalone SVG/PNG asset usage.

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
| **6. Budget** | `BudgetingPanel` | Full LOM economic valuation: dual-axis Period Revenue / OPEX+CAPEX / Cumulative FCF chart, Unit-Cost Margin Waterfall (`$/Saleable t`), Cost & Price Deck editor, `±15%` Tornado Sensitivity, **1,000-Trial Monte Carlo NPV Risk Engine** (`P10`/`P50`/`P90`, `VaR 5%`, `Prob(NPV > 0)`, histogram & S-curve), Multi-Scenario Ranking, and branded Print/PDF + CSV exports. |
| **7. Ops & Reports** | `ShiftRosterPanel`, `ReconciliationPanel`, `DiagnosticsPanel`, `AdminPanel` | **OR-Tools CP-SAT** shift & crew rostering (`2D/2N/4O`, `7-on/7-off`, custom templates, certifications, fatigue rules) with branded printable Shift Handover Sheets; survey auto-depletion & `F1`/`F2`/`F3` reconciliation; RBAC user & audit governance; **Branded Executive Packs** and **SAMREC (2016) / SANS 10320 & JORC (2012) Table 1 Compliance Reports** (JSON / CSV / Print-to-PDF HTML / SHA-256). |

---

## Architecture & Tech Stack

- **Backend (`backend/`)**: FastAPI, SQLAlchemy 2, Alembic (`69`-table schema), PostgreSQL (primary production DB) / SQLite (portable dev/demo/unit tests), Google OR-Tools (`ortools`), NumPy, SciPy, PyKrige, Shapely, Rasterio, PyProj, ezdxf, WeasyPrint, `bcrypt` + `PyJWT` HS256 auth + DB-backed session revocation & audit logs. **35 mounted API routers** (`auth`, `health`, + 33 JWT-protected engineering/domain routers) and shared vector report letterhead engine (`report_branding.py`).
- **Frontend (`frontend/`)**: React 19, Vite 7, Tailwind CSS v4, Dockview (`dockview`), Three.js + React Three Fiber (`@react-three/fiber`, `@react-three/drei`, `three-mesh-bvh`), XYFlow (`@xyflow/react`), Zustand (`workspaceStore.js`), and Lucide icons.
- **Branded Reporting Layer**:
  - `backend/app/services/report_branding.py` (`ComplianceReportService`, `BudgetService`, `ReportGeneratorService`, `reporting_router.py` Executive Pack)
  - `frontend/src/components/common/BrandLogo.jsx` (`BrandMark`, `BrandLogo`, `renderBrandedPrintDocument` for Shift Handover sheets and UI report previews)

---

## Real-World Demo & Synthetic Datasets

Two seeded dataset builders live in `backend/scripts/`:

1. **USGS Powder River Basin — Decker Opencast Mine (`build_usgs_prb_mine.py`)**:
   Populates `391` real boreholes, multi-seam stratigraphy (`ANDERSON`, `DIETZ 2`, `DIETZ 3`, `CANYON`), natural topography TIN (`28k+` triangles), `63` 3D mining blocks, active haulage fleet, CHPP circuit, LOM budget scenario, and RBAC demo users (`admin` / `StrongPassword!999`).
   ```bash
   cd backend
   python scripts/build_usgs_prb_mine.py
   ```
2. **Highveld Colliery Generator (`generate_real_world_colliery.py`)**:
   Generates a `2.4 km × 1.8 km` (`EPSG:32735`) synthetic colliery (`1,000` boreholes, `~9,000` intervals, Esri ASCII/CSV DTM, AutoCAD DXF pit crest & haul roads, georeferenced RGB GeoTIFF orthophoto, float-sink washability CSV, Q1 actuals). See [sample_mine_data/README.md](sample_mine_data/README.md).

---

## Quickstart

### Option A — Docker Compose (PostgreSQL + FastAPI + Nginx)

```bash
docker compose up --build
```

- **Web App:** `http://localhost:80`
- **API & Swagger Docs:** `http://localhost:8000/docs`

### Option B — Local Development

**Backend (Python 3.12 via `uv` or `venv`):**
```bash
cd backend
pip install -r requirements.txt
alembic upgrade head
python -m app.cli create-admin --username admin --password "StrongPassword!999"
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

**Frontend (Node 20+):**
```bash
cd frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173/` and sign in with your created or seeded credentials.

---

## Verification & Quality Gates

All core engineering engines and UI panels are covered by automated tests:

```bash
# Backend full unit, solver, compliance & report-branding suite (350+ tests)
cd backend && pytest -q

# Root ASGI module resolution check
PYTHONPATH=. pytest tests -q

# Frontend ESLint, Jest (13 suites / 29 tests), and Vite production build
cd frontend && npm run lint && npm test -- --watchAll=false && npm run build
```

> **Legacy Prototype Archive:** The pre-rebuild prototype (`v0.9`) is preserved at git tag `archive/v0.9-prototype`.
