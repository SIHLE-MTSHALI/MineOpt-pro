<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../docs/brand/mineopt-logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="../docs/brand/mineopt-logo-light.svg" />
    <img alt="MineOpt Pro" src="../docs/brand/mineopt-logo-dark.svg" width="360" />
  </picture>
</p>

# MineOpt Pro — Real-World & Synthetic Mine Datasets

## 1. USGS Powder River Basin — Decker Opencast Mine (`build_usgs_prb_mine.py`)

Seeds an enterprise open-cast coal mine database from real USGS DS-713 Powder River Basin borehole records (`391` holes across `ANDERSON`, `DIETZ 2`, `DIETZ 3`, and `CANYON` seams, natural topography TIN, 3D block model, haulage fleet, CHPP circuit, LOM budget scenario, and RBAC demo accounts):

```powershell
cd backend
uv run --python 3.12 --no-project --with fastapi --with sqlalchemy --with numpy --with pandas --with scipy --with pykrige --with shapely --with ortools --with bcrypt --with PyJWT python scripts/build_usgs_prb_mine.py
```

Default seeded operator login: username `admin` / password `StrongPassword!999` (change immediately before shared deployment).

## 2. Highveld Open-Cast Colliery Generator (`generate_real_world_colliery.py`)

Generates a complete `2.4 km × 1.8 km` (`EPSG:32735`) Highveld open-cast coal colliery dataset (`1,000` boreholes, `~9,000` intervals, Esri ASCII/CSV DTM, AutoCAD DXF pit crest/haul roads, georeferenced RGB GeoTIFF aerial orthophoto, float-sink washability CSV, and Q1 operational actuals):

```powershell
cd backend
uv run --python 3.12 --no-project --with ezdxf --with numpy --with pandas --with pillow --with rasterio python scripts/generate_real_world_colliery.py --files-only
```

Omit `--files-only` to seed a local SQLite database directly.
