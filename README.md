<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/mineopt-logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/brand/mineopt-logo-light.svg" />
    <img alt="MineOpt Pro" src="docs/brand/mineopt-logo-dark.svg" width="400" />
  </picture>
</p>

> Flat Swiss geometric identity &amp; usage specification: [Brand Identity Guidelines](docs/brand/BRAND_GUIDELINES.md) · [Visual Brand Sheet](docs/brand/brand-sheet.png)

# MineOpt Pro — Open-Cast Coal Mine Planning & Optimization (v2 RC)

A visual-centric, CAD-first mine planning platform uniting **3D Geological Block Modeling**, **OR-Tools Production Scheduling**, **Coupled Material Flow & CHPP Wash Plant Optimization**, and **OR-Tools CP-SAT Shift Rostering** inside a precision dockable engineering workspace.

> **Legacy Prototype Archive:** The full pre-rebuild prototype (v0.9) is preserved at git tag `archive/v0.9-prototype`. This Release Candidate focuses strictly on the 4 core operational pillars.

---

## Core Architecture (4 Pillars)

| Pillar | Engine & Capabilities |
| :--- | :--- |
| **1. Geology & 3D Spatial Modeling** | `PyKrige` 2D & true 3D Ordinary Kriging, block-model-to-bench extraction (`ActivityArea`), `rasterio` GeoTIFF DEM elevation queries, `ezdxf` / CSV / ASCII grid imports, TIN surface volume cut/fill (`SurfaceHistoryService`), interactive R3F + `three-mesh-bvh` 3D Model Space, section planes, and 3D measurement. |
| **2. Production Scheduling & Optimization** | Unified **Google OR-Tools MILP (`SCIP`/`CBC`/`GLOP`)** scheduler with exact multi-period slice mass conservation, vertical bench & explicit `PrecedenceRule` lag sequencing, chronological `Period` horizon slicing, soft `HorizonTarget` alignment, Draft -> Fork -> Immutable Published version lifecycle, interactive Gantt timeline & 3D bench playback. |
| **3. Material Flow, Blending & Wash Plant** | Multi-period **Google OR-Tools MILP** coupling scheduled mining tonnes through ROM stockpile carryover balances, linear multi-source destination blending constraints, and **Tromp Partition Curve (`Ep`)** CHPP cutpoint selection (`< 1e-4 t` mass balance error), paired with an interactive `@xyflow/react` network canvas. |
| **4. Customizable Shift Scheduling** | **Google OR-Tools CP-SAT** workforce & equipment rostering supporting arbitrary user-defined rotation patterns (4-panel `2D/2N/4O`, `7-on/7-off`, custom shifts), certification & expiry checks, leave/PM windows, and hard fatigue limits (min rest hours, max consecutive shifts/nights, rolling weekly caps), rolling manned availability directly into `ResourcePeriodParameters`. |

---

## Stack

- **Backend:** FastAPI, SQLAlchemy 2, Alembic (69-table unified schema), PostgreSQL (primary) / SQLite (unit tests), Google OR-Tools (`ortools`), NumPy / SciPy / PyKrige / Shapely / Rasterio / PyProj / ezdxf, `bcrypt` + `PyJWT` HS256 auth + DB-backed sessions & audit log.
- **Frontend:** React 19, Vite, Tailwind CSS v4, `dockview`, `@react-three/fiber` + `@react-three/drei` + `three-mesh-bvh`, `@xyflow/react`, `zustand`, `lucide-react`.

---

## Quickstart

### Docker Compose (Recommended — PostgreSQL + API + Nginx)

```bash
docker compose up --build
```

- **Frontend:** `http://localhost:80`
- **Backend API Docs:** `http://localhost:8000/docs`

### Local Development

**Backend (Python 3.11 / 3.12):**
```bash
cd backend
pip install -r requirements.txt
alembic upgrade head
python -m app.cli create-admin --username admin --password "ChangeMeNow!123"
uvicorn app.main:app --reload
```

**Frontend (Node 20+):**
```bash
cd frontend
npm install
npm run dev
```

---

## Verification & CI Gates

All pull requests targeting `main` and `rebuild/v2-rc` run automated GitHub Actions verification:
- **Schema Parity:** Fresh `alembic upgrade head` verified against 100% of SQLAlchemy `Base.metadata.tables`.
- **Backend Tests:** `pytest` (including Alembic parity, auth/security hardening, 3D kriging, CP-SAT shift rostering, OR-Tools MILP production & flow/CHPP optimization, and full 4-pillar end-to-end UAT).
- **Root App Resolution:** `python -m pytest tests/test_root_app_module_resolution.py`
- **Frontend Gates:** `npm run lint` (`eslint`), `npm test -- --watchAll=false` (`jest` + React Testing Library), and `npm run build` (`vite`).
