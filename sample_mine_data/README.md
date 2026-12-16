<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../docs/brand/mineopt-logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="../docs/brand/mineopt-logo-light.svg" />
    <img alt="MineOpt Pro" src="../docs/brand/mineopt-logo-dark.svg" width="360" />
  </picture>
</p>

# MineOpt Pro — Real-World & Synthetic Mine Datasets

## 1. Self-Contained Open-Cast Colliery Generator (Recommended Quickstart)

Generates a complete `2.4 km × 1.8 km` (`EPSG:32735`) synthetic open-cast coal colliery dataset with zero external files required (`1,000` boreholes, `~9,000` intervals, Esri ASCII/CSV DTM, AutoCAD DXF pit crest & haul roads, georeferenced RGB GeoTIFF aerial orthophoto, float-sink washability CSV, and Q1 operational actuals) and seeds the database:

```bash
cd backend
export MINEOPT_DEMO_PASSWORD="YourLocalDemoPassword!2026"
python scripts/generate_real_world_colliery.py
```

Add `--files-only` to generate only the raw DXF/CSV/TIFF files into `sample_mine_data/mpumalanga_colliery/` without touching the database.

---

## 2. USGS Powder River Basin Importer (`build_usgs_prb_mine.py`)

Imports real public-domain **USGS Data Series 713** Powder River Basin (Decker area) borehole records when placed in `sample_mine_data/usgs_prb_raw/` (`391` holes across `ANDERSON`, `DIETZ 2`, `DIETZ 3`, and `CANYON` seams, natural topography TIN, 3D block model, CHPP circuit, LOM budget scenario, and RBAC accounts):

```bash
cd backend
export MINEOPT_DEMO_PASSWORD="YourLocalDemoPassword!2026"
python scripts/build_usgs_prb_mine.py
```

> **Note:** Raw USGS source CSVs (`sample_mine_data/`) are `.gitignore`d to keep the repository lightweight. Use `generate_real_world_colliery.py` out of the box if you have not downloaded USGS DS-713 raw tables locally.
