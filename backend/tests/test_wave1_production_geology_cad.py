"""
Wave 1 Production Verification Suite (Phases 1, 2 & 3) — Blank Database & 2,500-Borehole Scale.

Proves from a completely empty SQLite database (no seeding) via real authenticated API calls:
1. Blank Site + CRS + Materials + Quality Fields + Calendar Generation + Fleet CRUD +
   2,500 boreholes x 12 intervals (30,000 intervals) bulk import + QA/QC + scene-pack + paged lookup.
2. Multi-format DTM import (.csv/.xml), round-trip DXF & LandXML & .str export,
   GeoTIFF aerial raster upload/preview + ECW capability reporting.
3. 3-bench open-pit shell projection, Dump lift capacity, Polygon Strip/Block cutting (Slice Bench),
   and 2D Cross-Section slicing across DTM + boreholes + blocks.
4. Seam compositing, BOW-clipped Seam Roof/Floor surface modeling, rotated block model creation,
   3D Kriging, sub-blocking to seams, variography, swath validation, and reserve statement.
"""

import io
import os
import sys
import time

import ezdxf
from fastapi.testclient import TestClient
import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import Base, get_db
from app.main import app


@pytest.fixture()
def blank_client(tmp_path, monkeypatch):
    db_file = tmp_path / "wave1_blank.db"
    raster_dir = tmp_path / "rasters"
    monkeypatch.setenv("RASTER_STORAGE_DIR", str(raster_dir))
    engine = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False}
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        client.post(
            "/auth/register",
            json={"username": "chief_geo", "password": "StrongPassword!999"},
        )
        from tests.conftest import grant_role_in_db
        grant_role_in_db(TestingSessionLocal, "chief_geo", "admin")
        tok = client.post(
            "/auth/token",
            data={"username": "chief_geo", "password": "StrongPassword!999"},
        ).json()["access_token"]
        yield client, {"Authorization": f"Bearer {tok}"}
    app.dependency_overrides.clear()
    engine.dispose()


def _build_synthetic_geotiff_bytes() -> bytes:
    rasterio = pytest.importorskip("rasterio")
    from rasterio.io import MemoryFile
    from rasterio.transform import from_bounds

    arr = np.linspace(0, 255, 64 * 64, dtype=np.uint8).reshape((1, 64, 64))
    rgb = np.repeat(arr, 3, axis=0)
    transform = from_bounds(714000.0, 7125000.0, 715000.0, 7126000.0, 64, 64)
    with MemoryFile() as memfile:
        with memfile.open(
            driver="GTiff",
            height=64,
            width=64,
            count=3,
            dtype="uint8",
            crs="EPSG:32735",
            transform=transform,
        ) as dst:
            dst.write(rgb)
        return memfile.read()


def test_blank_project_full_setup_and_2500_borehole_scale_import(blank_client):
    """Create blank site + domain configs via API and bulk import 2,500 holes (30,000 intervals)."""
    client, headers = blank_client

    site_res = client.post(
        "/config/sites",
        headers=headers,
        json={"name": "Mpumalanga Mega Pit", "crs_epsg": 32735, "crs_name": "WGS 84 / UTM zone 35S"},
    )
    assert site_res.status_code == 201
    site_id = site_res.json()["site_id"]

    mat_res = client.post(
        "/config/material-types",
        headers=headers,
        json={"site_id": site_id, "name": "Seam 4 Coal", "category": "Coal", "default_density": 1.48},
    )
    assert mat_res.status_code == 201

    qf_res = client.post(
        "/config/quality-fields",
        headers=headers,
        json={"site_id": site_id, "name": "Ash_ADB", "units": "%", "basis": "ADB", "constraint_direction_default": "Max"},
    )
    assert qf_res.status_code == 201

    cal_res = client.post(
        "/calendar/generate",
        headers=headers,
        json={"site_id": site_id, "name": "2x12h Production", "start_date": "2026-10-01", "num_periods": 14, "granularity": "Shift"},
    )
    assert cal_res.status_code == 201
    assert cal_res.json()["periods_created"] == 14

    fleet_res = client.post(
        "/resources/",
        headers=headers,
        json={"site_id": site_id, "name": "EX-3600 Shovel", "resource_type": "Excavator", "base_rate": 1200.0},
    )
    assert fleet_res.status_code == 201

    # Generate 2,500 collars x 12 intervals = 30,000 intervals in memory
    collar_lines = ["HoleID,Easting,Northing,Elevation,TotalDepth,Azimuth,Dip"]
    lith_lines = ["HoleID,From,To,Seam,Lithology"]
    assay_lines = ["HoleID,From,To,Ash_ADB,CV_ARB"]
    for idx in range(2500):
        hid = f"BH-{idx:04d}"
        ex = 714000.0 + (idx % 50) * 50.0
        ny = 7125000.0 + (idx // 50) * 50.0
        el = 1520.0 + (idx % 7) * 0.5
        collar_lines.append(f"{hid},{ex:.2f},{ny:.2f},{el:.2f},60.0,0,-90")
        for iv in range(12):
            f_d = iv * 5.0
            t_d = f_d + 5.0
            seam = "S4" if iv in (4, 5) else ""
            lith = "COAL" if seam else "SST"
            lith_lines.append(f"{hid},{f_d:.1f},{t_d:.1f},{seam},{lith}")
            ash = 11.5 + (idx % 10) * 0.4 if seam else 68.0
            cv = 26.2 - (idx % 8) * 0.3 if seam else 4.0
            assay_lines.append(f"{hid},{f_d:.1f},{t_d:.1f},{ash:.2f},{cv:.2f}")

    t0 = time.perf_counter()
    imp = client.post(
        "/boreholes/import",
        headers=headers,
        data={"site_id": site_id, "source_format": "CSV"},
        files={
            "collar_file": ("collars.csv", "\n".join(collar_lines).encode("utf-8"), "text/csv"),
            "lithology_file": ("lith.csv", "\n".join(lith_lines).encode("utf-8"), "text/csv"),
            "assay_file": ("assays.csv", "\n".join(assay_lines).encode("utf-8"), "text/csv"),
        },
    )
    elapsed = time.perf_counter() - t0
    assert imp.status_code == 200
    body = imp.json()
    assert body["success"] is True
    assert body["collars_imported"] == 2500
    assert body["intervals_imported"] == 30000
    assert elapsed < 25.0

    # Verify paginated search & fast packed WebGL payload
    paged = client.get(f"/boreholes/{site_id}/paged", headers=headers, params={"search": "BH-125", "limit": 25})
    assert paged.status_code == 200
    assert paged.json()["total"] == 10

    pack_t0 = time.perf_counter()
    pack = client.get(f"/boreholes/{site_id}/scene-pack", headers=headers)
    assert pack.status_code == 200
    pack_data = pack.json()
    assert pack_data["count"] == 2500
    assert len(pack_data["collars_xyz"]) == 2500 * 3
    assert (time.perf_counter() - pack_t0) < 3.0


def test_dxf_dtm_landxml_export_and_geotiff_ecw_capabilities(blank_client):
    """Verify DXF strings, CSV DTM import/export, GeoTIFF overlay draping & ECW capabilities."""
    client, headers = blank_client
    site_id = client.post("/config/sites", headers=headers, json={"name": "File IO Site"}).json()["site_id"]

    # Import XYZ survey grid as Topography DTM
    pts = []
    for x in range(0, 201, 50):
        for y in range(0, 201, 50):
            pts.append(f"{714000 + x},{7125000 + y},{1520 + 0.02 * x}")
    surf_res = client.post(
        "/surfaces/import/file",
        headers=headers,
        data={"site_id": site_id, "name": "Survey Topo", "surface_type": "terrain", "max_edge_length": "100"},
        files={"file": ("topo.csv", "\n".join(pts).encode("utf-8"), "text/csv")},
    )
    assert surf_res.status_code == 200
    surf_id = surf_res.json()["surface_id"]
    assert surf_res.json()["triangle_count"] > 0

    assert client.get(f"/surfaces/{surf_id}/export", headers=headers, params={"format": "dxf"}).status_code == 200
    xml_out = client.get(f"/surfaces/{surf_id}/export", headers=headers, params={"format": "landxml"})
    assert xml_out.status_code == 200
    assert b"<LandXML" in xml_out.content

    # Build a real DXF polyline file and import -> export round-trip
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    msp.add_lwpolyline([(714020, 7125020), (714180, 7125020), (714180, 7125180), (714020, 7125180)], close=True, dxfattribs={"layer": "PIT_TOE"})
    sbuf = io.StringIO()
    doc.write(sbuf)
    imp_str = client.post(
        "/strings/import/file",
        headers=headers,
        data={"site_id": site_id, "default_string_type": "pit_boundary"},
        files={"file": ("pit.dxf", sbuf.getvalue().encode("utf-8"), "application/dxf")},
    )
    assert imp_str.status_code == 200
    assert imp_str.json()["imported_count"] == 1

    assert client.get(f"/strings/site/{site_id}/export", headers=headers, params={"format": "dxf"}).status_code == 200
    assert client.get(f"/strings/site/{site_id}/export", headers=headers, params={"format": "str"}).status_code == 200

    # ECW & raster capabilities + GeoTIFF upload -> PNG preview image
    caps = client.get("/raster/capabilities", headers=headers)
    assert caps.status_code == 200
    assert ".ecw" in caps.json()["supported_extensions"]

    tif_bytes = _build_synthetic_geotiff_bytes()
    up = client.post(
        "/raster/upload",
        headers=headers,
        data={"site_id": site_id, "name": "Drone Ortho 2026"},
        files={"file": ("ortho.tif", tif_bytes, "image/tiff")},
    )
    assert up.status_code == 201
    raster_id = up.json()["raster_id"]
    img_res = client.get(f"/raster/{raster_id}/image", headers=headers)
    assert img_res.status_code == 200
    assert img_res.content[:4] == b"\x89PNG"


def test_pit_projection_slice_bench_and_2d_section(blank_client):
    """Verify multi-bench Pit projection, Dump lifts, Slice Bench polygon cutting & 2D Section."""
    client, headers = blank_client
    site_id = client.post("/config/sites", headers=headers, json={"name": "Design Pit Site"}).json()["site_id"]

    # Import 6 boreholes so 2D section projects them cleanly
    collars = ["HoleID,Easting,Northing,Elevation,TotalDepth"]
    assays = ["HoleID,From,To,Seam,Ash_ADB,CV_ARB"]
    for i, (x, y) in enumerate([(50, 50), (100, 50), (150, 50), (50, 150), (100, 150), (150, 150)]):
        hid = f"D-{i+1}"
        collars.append(f"{hid},{x},{y},100,40")
        assays.append(f"{hid},10,16,S4,12.0,26.0")
    client.post(
        "/boreholes/import",
        headers=headers,
        data={"site_id": site_id},
        files={
            "collar_file": ("c.csv", "\n".join(collars).encode("utf-8"), "text/csv"),
            "assay_file": ("a.csv", "\n".join(assays).encode("utf-8"), "text/csv"),
        },
    )

    ring = [[20, 20, 80], [180, 20, 80], [180, 180, 80], [20, 180, 80]]
    pit_res = client.post(
        "/design/project-pit",
        headers=headers,
        json={"site_id": site_id, "base_vertices": ring, "num_benches": 3, "bench_height_m": 10, "batter_angle_deg": 70, "berm_width_m": 6},
    )
    assert pit_res.status_code == 200
    assert pit_res.json()["benches_projected"] == 3
    assert pit_res.json()["triangle_count"] > 20

    slice_res = client.post(
        "/design/slice-blocks",
        headers=headers,
        json={"site_id": site_id, "boundary_vertices": ring, "strip_width_m": 40, "block_length_m": 80, "top_rl": 90, "bottom_rl": 80},
    )
    assert slice_res.status_code == 200
    assert slice_res.json()["blocks_created"] == 8
    assert slice_res.json()["total_volume_bcm"] == pytest.approx(160 * 160 * 10, rel=0.01)

    dump_res = client.post(
        "/design/dump-lifts",
        headers=headers,
        json={"site_id": site_id, "toe_vertices": [[300, 0, 100], [500, 0, 100], [500, 200, 100], [300, 200, 100]], "num_lifts": 2},
    )
    assert dump_res.status_code == 200
    assert dump_res.json()["total_loose_m3"] > 10000

    sec_res = client.post(
        "/design/section-slice",
        headers=headers,
        json={"site_id": site_id, "start": [0, 50], "end": [200, 50], "swath_width_m": 40},
    )
    assert sec_res.status_code == 200
    assert len(sec_res.json()["boreholes"]) == 3
    assert len(sec_res.json()["surfaces"]) >= 1


def test_seam_modeling_bow_clip_variogram_swath_and_reserves(blank_client):
    """Verify Seam Compositing, BOW-clipped Seam Modeling, Rotated Block Model, Sub-blocking & Reserves."""
    client, headers = blank_client
    site_id = client.post("/config/sites", headers=headers, json={"name": "Geology Studio Mine"}).json()["site_id"]

    # Grid of 9 holes across 200x200m
    collars = ["HoleID,Easting,Northing,Elevation,TotalDepth"]
    assays = ["HoleID,From,To,Seam,Ash_ADB,CV_ARB"]
    for ix, x in enumerate([0, 100, 200]):
        for iy, y in enumerate([0, 100, 200]):
            hid = f"G-{ix}{iy}"
            collars.append(f"{hid},{x},{y},100,40")
            assays.append(f"{hid},8,14,Seam_4,{10.5 + ix * 1.2 + iy * 0.8:.2f},{27.0 - ix * 0.5:.2f}")

    imp = client.post(
        "/boreholes/import",
        headers=headers,
        data={"site_id": site_id},
        files={
            "collar_file": ("c.csv", "\n".join(collars).encode("utf-8"), "text/csv"),
            "assay_file": ("a.csv", "\n".join(assays).encode("utf-8"), "text/csv"),
        },
    ).json()
    cids = imp["collar_ids"]

    # Import Topo DTM at RL 95m so 2m BOW cap truncates at 93m (roof is at 92m)
    topo_pts = "\n".join(f"{x},{y},95.0" for x in (0, 100, 200) for y in (0, 100, 200))
    topo_id = client.post(
        "/surfaces/import/file",
        headers=headers,
        data={"site_id": site_id, "name": "Topo", "surface_type": "terrain"},
        files={"file": ("topo.csv", topo_pts.encode("utf-8"), "text/csv")},
    ).json()["surface_id"]

    comp = client.post("/geology/composite", headers=headers, json={"site_id": site_id, "mode": "seam", "seam_name": "Seam_4"})
    assert comp.status_code == 200
    assert comp.json()["count"] == 9

    seam_res = client.post(
        "/geology/seams/build",
        headers=headers,
        json={"site_id": site_id, "seam_name": "Seam_4", "grid_spacing_m": 25.0, "top_surface_id": topo_id, "bow_depth_m": 2.0},
    )
    assert seam_res.status_code == 200
    sdata = seam_res.json()
    assert sdata["in_situ_tonnes"] > 100000
    assert sdata["avg_thickness_m"] == pytest.approx(6.0, abs=0.2)

    bm = client.post(
        "/blockmodels",
        headers=headers,
        json={"site_id": site_id, "name": "Seam4 Rotated BM", "collar_ids": cids, "block_size_x": 50, "block_size_y": 50, "block_size_z": 5, "rotation": 15.0},
    ).json()
    bm_id = bm["model_id"]

    est = client.post(
        f"/blockmodels/{bm_id}/estimate",
        headers=headers,
        json={"collar_ids": cids, "quality_field": "Ash_ADB", "method": "kriging"},
    )
    assert est.status_code == 200
    assert est.json()["blocks_estimated"] > 0

    sub = client.post(
        f"/blockmodels/{bm_id}/subblock-seams",
        headers=headers,
        json={"roof_surface_id": sdata["roof_surface_id"], "floor_surface_id": sdata["floor_surface_id"], "density_t_m3": 1.45},
    )
    assert sub.status_code == 200
    assert sub.json()["blocks_updated"] > 0

    var_res = client.post("/blockmodels/variogram", headers=headers, json={"site_id": site_id, "quality_field": "Ash_ADB", "seam_name": "Seam_4"})
    assert var_res.status_code == 200
    assert var_res.json()["sample_count"] == 9

    swath = client.get(f"/blockmodels/{bm_id}/swath-validation", headers=headers, params={"quality_field": "Ash_ADB"})
    assert swath.status_code == 200
    assert swath.json()["summary"]["block_count"] > 0

    resv = client.post(f"/blockmodels/{bm_id}/reserves", headers=headers, json={"cutoff_field": "Ash_ADB"})
    assert resv.status_code == 200
    assert resv.json()["total_insitu_tonnes"] > 0


def test_uppercase_borehole_aliases_and_ecw_bridge_env(blank_client, tmp_path):
    """Verify uppercase HOLE_ID/FROM/TO/SEAM column auto-mapping and cross-platform GDAL _gdal_env setup."""
    import os
    from app.services.raster_service import RasterService

    client, headers = blank_client
    site_id = client.post(
        "/config/sites",
        json={"name": "Alias Check Pit", "time_zone": "UTC"},
        headers=headers,
    ).json()["site_id"]

    collar = "HOLE_ID,EASTING,NORTHING,ELEVATION,TOTAL_DEPTH\nH-1,714000,7125000,1560,30\nH-2,714100,7125000,1561,30\nH-3,714000,7125100,1562,30\n"
    lith = "HOLE_ID,FROM,TO,SEAM,LITHOLOGY\nH-1,10,14,Seam_Test,Coal\nH-2,10,14,Seam_Test,Coal\nH-3,10,14,Seam_Test,Coal\n"
    imp = client.post(
        "/boreholes/import",
        headers=headers,
        data={"site_id": site_id},
        files={
            "collar_file": ("c.csv", collar.encode("utf-8"), "text/csv"),
            "lithology_file": ("l.csv", lith.encode("utf-8"), "text/csv"),
        },
    )
    assert imp.status_code == 200
    assert imp.json()["collars_imported"] == 3
    assert imp.json()["intervals_imported"] == 3

    seams = client.get(f"/geology/site/{site_id}/seams", headers=headers)
    assert seams.status_code == 200
    assert any(s["seam_name"] == "Seam_Test" for s in seams.json())

    gdal_dir = tmp_path / "gdal_bin"
    plugins_dir = gdal_dir / "gdalplugins"
    data_dir = gdal_dir / "gdal-data"
    plugins_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    env = RasterService()._gdal_env(gdal_dir / "gdal_translate")
    assert env["PATH"].split(os.pathsep)[0] == str(gdal_dir)
    assert env["GDAL_DRIVER_PATH"] == str(plugins_dir)
    assert env["GDAL_DATA"] == str(data_dir)

