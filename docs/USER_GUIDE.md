<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/mineopt-logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="brand/mineopt-logo-light.svg" />
    <img alt="MineOpt Pro" src="brand/mineopt-logo-dark.svg" width="360" />
  </picture>
</p>

# MineOpt Pro — User Guide

This guide walks through operating **MineOpt Pro** across its 7-stage open-cast engineering workspace (`/workspace`). For installation instructions see [`README.md`](../README.md); for interactive OpenAPI schemas open `http://127.0.0.1:8000/docs` while the backend runs.

---

## 1. Authentication & Site Selection

1. Open `http://127.0.0.1:5173` (redirects to `/login` when unauthenticated).
2. Create an account on the **Create Account** tab, bootstrap an admin via `python -m app.cli create-admin`, or sign in with your seeded operator credentials.
3. Once authenticated inside `/workspace`, choose your active mine site from the **Active Mine Site** selector in the top ribbon (or launch **File -> New Mine Project Setup…** to configure a blank site from scratch).

---

## 2. The 7-Stage Pipeline Workspace

Press `Ctrl+K` / `⌘K` (or click **Tools ⌘K**) at any time to jump directly to any module, lens, or layout preset:

1. **1. Data & CAD** (`CadDraftingPanel`, `LayerTreePanel`, `SectionViewerPanel`, `Viewport3DPanel`):
   - Import 4-table borehole CSVs (collars, survey, lithology, assays), AutoCAD DXF strings, Esri ASCII grids, GeoTIFF surfaces, or aerial orthophoto overlays.
   - Measure 3D distance, azimuth, and slope grade directly in the 3D viewport; edit CAD vertices; run offset, fillet, smooth, densify, simplify, TIN drape, and 2D polygon Booleans (`Union`, `Intersect`, `Subtract`); toggle **`3D + Sec`** in the ribbon to inspect side-by-side cross-sections (`E–W Pit`, `N–S Pit`, `NW–SE`).
2. **2. Geology** (`GeologyToolsPanel`):
   - Inspect borehole QA/QC diagnostics and graphic strip logs.
   - Run **Stratigraphic Modeling** to generate multi-seam Roof/Floor TIN grids, compute **3D Ordinary Kriging**, build **Fence Correlation Diagrams**, evaluate **Grid Math** economic strip-ratio cut-offs, review **Variography & Reserves**, and inspect **Quality Analytics** (`Ash % vs CV` regression `R²` & `E–W`/`N–S` directional swaths).
3. **3. Mine Design** (`MineDesignPanel`):
   - Solve **Pit Optimizer (RF)** via 3D Max-Flow / Min-Cut across Revenue Factors `0.40`–`1.20` (`Best`, `Specified`, and `Worst` NPV curves) and materialize the selected shell directly into `3D Model Space`.
   - Project multi-sector pit slopes & haul ramps, generate nested pushback phases, slice geological grids into mining blocks (`Geo -> Mining Model`), compute cut/fill volumes, and engineer **Kuz-Ram Drill & Blast** patterns (`X50`/`X80`, Rosin-Rammler PSD, `v_cut`/`echelon`/`row_by_row` timing, `8 ms` MIC, USBM PPV vibration compliance).
4. **4. Schedule** (`ScheduleGanttPanel`):
   - Manage `Draft` -> `Fork` -> immutable `Published` schedule versions, auto-generate bench precedence rules, pin critical tasks, run **OR-Tools MILP** Fast/Full optimization, scrub Gantt timelines in 3D, and verify period **Quality & Blending** compliance.
5. **5. Plant & Blend** (`MaterialFlowPanel`, `HaulagePanel`):
   - Edit interactive `@xyflow/react` ROM-stockpile-to-CHPP-to-product flow networks, solve coupled material flow + multi-stage **Tromp (`Ep`)** wash plant cutpoints via OR-Tools MILP, and size haul truck fleets from 3D road grades and rimpull curves.
6. **6. Budget** (`BudgetingPanel`):
   - Configure cost & price decks and CAPEX milestones; inspect dual-axis period cashflow & unit-cost margin waterfall charts; run **1,000-Trial Monte Carlo NPV** simulations (`P10`/`P50`/`P90`, `VaR 5%`, S-curve), `±15%` Tornado sensitivity, and multi-scenario comparisons; export CSV or print-ready HTML/PDF reports.
7. **7. Ops & Reports** (`ShiftRosterPanel`, `ReconciliationPanel`, `DiagnosticsPanel`, `AdminPanel`):
   - Solve customizable shift rosters via **OR-Tools CP-SAT** and print Shift Supervisor Handover Sheets.
   - Reconcile surveyed pit depletion and stockpiles (`F1` / `F2` / `F3`), inspect MILP decision explanations, manage RBAC users & audit logs, and export **Executive Packs** or **SAMREC (2016) / SANS 10320 & JORC (2012) Table 1 Compliance Reports**.
