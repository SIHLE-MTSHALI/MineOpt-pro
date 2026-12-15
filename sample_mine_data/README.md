# Sample Real-World Mine Data Generator

To generate a complete 2.4km x 1.8km (EPSG:32735) Highveld open-cast coal colliery dataset (1,000 boreholes, ~9,000 intervals, Esri ASCII/CSV DTM, AutoCAD DXF pit crest/haul roads, georeferenced RGB GeoTIFF aerial orthophoto, float-sink washability CSV, and Q1 operational actuals):

```powershell
cd backend
uv run --python 3.12 --no-project --with ezdxf --with numpy --with pandas --with pillow --with rasterio python scripts/generate_real_world_colliery.py --files-only
```

Or omit `--files-only` to also seed a local SQLite database directly.
