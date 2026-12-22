"""
Verification Suite for Conformable Stratigraphic & 3D Open-Cast Mine Design Engines:
- 3D scene-pack interval_segments & UTM bounds
- Multi-borehole Fence Correlation (with seam ribbons & pinch-out flags)
- Multi-Seam Conformable Stratigraphic Gridding, Loss/Dilution & JORC classification
- Marching-Squares Contour generation (Elevation, Thickness, Strip Ratio, Ash)
- Polygon Reserve Evaluation
- 3D Pit + Helical Haul Ramp Projection (OSA, Pit Depth, Ramp Length)
- Geo-Model -> Mining Model block generation & Cut/Fill surface volume calculation
"""

import io
import os
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import Base, get_db
from app.main import app


@pytest.fixture()
def mv_client(tmp_path, monkeypatch):
    db_file = tmp_path / "strat_design.db"
    monkeypatch.setenv("RASTER_STORAGE_DIR", str(tmp_path / "rasters"))
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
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
        client.post("/auth/register", json={"username": "mv_eng", "password": "StrongPassword!999"})
        from tests.conftest import grant_role_in_db
        grant_role_in_db(TestingSessionLocal, "mv_eng", "admin")
        tok = client.post("/auth/token", data={"username": "mv_eng", "password": "StrongPassword!999"}).json()["access_token"]
        yield client, {"Authorization": f"Bearer {tok}"}
    app.dependency_overrides.clear()
    engine.dispose()


def _seed_multi_seam_boreholes(client, headers):
    site = client.post("/config/sites", json={"name": "Decker Bench Test", "time_zone": "America/Denver"}, headers=headers).json()
    sid = site["site_id"]

    # 3x3 borehole grid with > 60m real relief & two dipping seams (ANDERSON & DIETZ 2)
    c_rows = ["HOLE_ID,EASTING,NORTHING,ELEVATION,TOTAL_DEPTH,HOLE_TYPE"]
    l_rows = ["HOLE_ID,FROM,TO,SEAM,LITHOLOGY"]
    a_rows = ["HOLE_ID,FROM,TO,ASH_ADB,CV_ARB"]
    idx = 0
    for ix in range(3):
        for iy in range(3):
            idx += 1
            hid = f"DH-{idx:02d}"
            e = 355000.0 + ix * 300.0
            n = 4989000.0 + iy * 300.0
            el = 1050.0 + ix * 22.0 + iy * 12.0  # up to 68m relief across grid
            c_rows.append(f"{hid},{e},{n},{el},95,COAL TEST")
            # OB -> Anderson (6m) -> IB -> Dietz 2 (4.5m) -> Floor
            l_rows.append(f"{hid},0,20,,Sandstone")
            l_rows.append(f"{hid},20,26,ANDERSON,Bituminous Coal")
            l_rows.append(f"{hid},26,38,,Shale")
            l_rows.append(f"{hid},38,42.5,DIETZ 2,Bituminous Coal")
            l_rows.append(f"{hid},42.5,60,,Siltstone")
            a_rows.append(f"{hid},20,26,{7.0 + ix},{21.5 - ix * 0.4}")
            a_rows.append(f"{hid},38,42.5,{8.2 + iy},{20.8 - iy * 0.3}")

    imp = client.post(
        "/boreholes/import",
        data={"site_id": sid},
        files={
            "collar_file": ("collars.csv", io.BytesIO("\n".join(c_rows).encode()), "text/csv"),
            "lithology_file": ("lithology.csv", io.BytesIO("\n".join(l_rows).encode()), "text/csv"),
            "assay_file": ("assays.csv", io.BytesIO("\n".join(a_rows).encode()), "text/csv"),
        },
        headers=headers,
    )
    assert imp.status_code == 200 and imp.json()["collars_imported"] == 9
    return sid


def test_stratigraphy_contours_fence_and_mining_model(mv_client):
    client, headers = mv_client
    sid = _seed_multi_seam_boreholes(client, headers)

    # 1. Upgraded scene-pack with bounds & 3D interval_segments
    pack = client.get(f"/boreholes/{sid}/scene-pack", headers=headers)
    assert pack.status_code == 200
    pd = pack.json()
    assert pd["count"] == 9
    assert len(pd["interval_segments"]) == 45
    assert pd["bounds"]["max_rl"] - pd["bounds"]["min_rl"] >= 60.0
    assert "ANDERSON" in pd["seams"]

    # 2. Multi-Seam Stratigraphic Build & Summary
    sb = client.post(
        "/geology/stratigraphy/build",
        json={
            "site_id": sid,
            "seam_order": ["ANDERSON", "DIETZ 2"],
            "grid_spacing_m": 100.0,
            "bow_depth_m": 3.0,
            "min_mining_thickness_m": 0.5,
            "roof_loss_m": 0.05,
            "floor_loss_m": 0.05,
            "roof_dilution_m": 0.05,
            "floor_dilution_m": 0.05,
        },
        headers=headers,
    )
    assert sb.status_code == 200
    sdata = sb.json()
    assert sdata["seams_modeled"] == 2
    assert sdata["totals"]["rom_tonnes"] > 1_000_000
    assert sdata["totals"]["mining_loss_tonnes"] > 0
    assert sdata["totals"]["dilution_tonnes"] > 0
    assert sdata["totals"]["measured_tonnes"] > 0

    gs = client.get(f"/geology/site/{sid}/stratigraphy/summary", headers=headers)
    assert gs.status_code == 200 and gs.json()["seams_modeled"] == 2

    # 3. Marching-Squares Contours & Polygon Reserve Evaluator
    cnt = client.post(
        "/geology/contours",
        json={"site_id": sid, "attribute": "elevation", "interval": 10.0},
        headers=headers,
    )
    assert cnt.status_code == 200 and cnt.json()["contour_count"] >= 2

    poly_res = client.post(
        "/geology/reserves/evaluate-polygon",
        json={
            "site_id": sid,
            "vertices": [
                [355050.0, 4989050.0],
                [355550.0, 4989050.0],
                [355550.0, 4989550.0],
                [355050.0, 4989550.0],
            ],
        },
        headers=headers,
    )
    assert poly_res.status_code == 200 and poly_res.json()["rom_tonnes"] > 0

    # 4. Multi-Borehole Fence Correlation Diagram
    fnc = client.post(
        "/boreholes/fence-correlation",
        json={"site_id": sid, "start": [355000.0, 4989300.0], "end": [355600.0, 4989300.0], "swath_width_m": 200.0},
        headers=headers,
    )
    assert fnc.status_code == 200
    fdata = fnc.json()
    assert len(fdata["holes"]) >= 3
    assert len(fdata["seam_correlations"]) >= 2

    # 5. 3D Pit Shell + Helical Haul Ramp & Cut/Fill Volume
    surfs = client.get(f"/surfaces/site/{sid}", headers=headers).json()
    roof_id = surfs[0]["surface_id"]
    pit = client.post(
        "/design/project-pit",
        json={
            "site_id": sid,
            "base_vertices": [
                [355100.0, 4989100.0, 1020.0],
                [355500.0, 4989100.0, 1020.0],
                [355500.0, 4989500.0, 1020.0],
                [355100.0, 4989500.0, 1020.0],
            ],
            "num_benches": 4,
            "bench_height_m": 15.0,
            "batter_angle_deg": 65.0,
            "berm_width_m": 8.0,
            "ramp_width_m": 24.0,
            "ramp_gradient_pct": 10.0,
        },
        headers=headers,
    )
    assert pit.status_code == 200
    pdata = pit.json()
    assert pdata["overall_slope_angle_deg"] > 30.0
    assert pdata["ramp_length_m"] > 100.0
    assert pdata["excavation_volume_bcm"] > 1_000_000.0

    cf = client.post(
        "/design/cut-fill-volume",
        json={"site_id": sid, "base_surface_id": roof_id, "design_surface_id": pdata["surface_id"], "grid_spacing_m": 50.0},
        headers=headers,
    )
    assert cf.status_code == 200 and (cf.json()["cut_volume_bcm"] + cf.json()["fill_volume_bcm"]) > 0

    # 6. Geo-Model -> Mining Model Block Generator
    mm = client.post(
        "/design/generate-mining-model",
        json={
            "site_id": sid,
            "boundary_vertices": [
                [355100.0, 4989100.0],
                [355500.0, 4989100.0],
                [355500.0, 4989500.0],
                [355100.0, 4989500.0],
            ],
            "strip_width_m": 200.0,
            "block_length_m": 200.0,
            "seam_names": ["ANDERSON", "DIETZ 2"],
            "auto_precedence": True,
        },
        headers=headers,
    )
    assert mm.status_code == 200
    mdata = mm.json()
    assert mdata["blocks_created"] >= 8
    assert mdata["coal_blocks"] >= 4
    assert mdata["total_coal_tonnes"] > 0 and mdata["avg_strip_ratio"] > 0

    # 7. Surface Heatmap Endpoints (Strip Ratio, Overburden, Thickness, Ash, CV)
    for attr in ("strip_ratio", "overburden_m", "thickness_m", "ash_pct", "cv_mj_kg"):
        hm = client.get(f"/geology/site/{sid}/surface-heatmap", params={"attribute": attr}, headers=headers)
        assert hm.status_code == 200, f"Heatmap failed for {attr}: {hm.text}"
        hdata = hm.json()
        assert hdata["nx"] >= 4 and hdata["ny"] >= 4
        assert len(hdata["bounds"]) == 4
        assert len(hdata["values"]) == hdata["ny"]
        assert hdata["max_val"] >= hdata["min_val"]

    # 8. Pit Cutout Carving into Topography Surface
    topo_pts = []
    for ix in range(9):
        for iy in range(9):
            px = 354900.0 + ix * 120.0
            py = 4988900.0 + iy * 120.0
            topo_pts.append([px, py, 1080.0 + ix * 3.0 + iy * 2.0])
    topo_res = client.post(
        "/surfaces/create-from-points",
        json={"site_id": sid, "name": "Natural Topo Grid", "surface_type": "terrain", "points": topo_pts},
        headers=headers,
    )
    assert topo_res.status_code == 200
    topo_id = topo_res.json()["surface_id"]
    orig_tris = topo_res.json()["triangle_count"]

    carve_res = client.post(
        "/design/carve-pit",
        json={
            "site_id": sid,
            "base_surface_id": topo_id,
            "pit_surface_id": pdata["surface_id"],
            "name": "Excavated Topo Test",
        },
        headers=headers,
    )
    assert carve_res.status_code == 200
    cdata = carve_res.json()
    assert cdata["triangle_count"] > 0 and cdata["cutout_area_ha"] > 5.0
    assert cdata["triangle_count"] != orig_tris

    pit_carved = client.post(
        "/design/project-pit",
        json={
            "site_id": sid,
            "base_vertices": [
                [355150.0, 4989150.0, 1020.0],
                [355450.0, 4989150.0, 1020.0],
                [355450.0, 4989450.0, 1020.0],
                [355150.0, 4989450.0, 1020.0],
            ],
            "num_benches": 3,
            "bench_height_m": 15.0,
            "carve_into_surface_id": topo_id,
            "clip_to_surface_id": topo_id,
            "name_prefix": "AutoCarve",
        },
        headers=headers,
    )
    assert pit_carved.status_code == 200
    assert pit_carved.json()["carved_surface_id"] is not None

    # 9. SAMREC / JORC Compliance Report Generation (JSON, HTML, CSV)
    rep_json = client.post(
        f"/reporting/site/{sid}/compliance-report",
        json={
            "standard": "DUAL_JORC_SAMREC",
            "format": "json",
            "cp_metadata": {
                "cp_name": "Dr. Thabo Mokoena",
                "cp_registration_body": "SACNASP / SAIMM",
                "cp_registration_number": "400123/12",
                "company_name": "PRB Technical Audits",
                "attribution_pct": 100.0,
            },
            "modifying_overrides": {"geological_loss_pct": 5.0},
        },
        headers=headers,
    )
    assert rep_json.status_code == 200, rep_json.text
    rj = rep_json.json()
    assert rj["totals"]["gtis_tonnes"] >= rj["totals"]["ttis_tonnes"] > 0
    assert rj["totals"]["total_rom_reserves_tonnes"] == pytest.approx(
        rj["totals"]["proved_rom_tonnes"] + rj["totals"]["probable_rom_tonnes"], rel=1e-3
    )
    assert rj["is_statutory_compliant"] is False
    assert rj["readiness_status"] == "INCOMPLETE_DRAFT"
    assert (
        rj["totals"]["saleable_product_tonnes"] is None
        or rj["totals"]["saleable_product_tonnes"] <= rj["totals"]["total_rom_reserves_tonnes"]
    )
    assert len(rj["table_1"]) == 4
    assert len(rj["sha256_digest"]) == 64

    rep_html = client.post(
        f"/reporting/site/{sid}/compliance-report",
        json={"standard": "SAMREC_2016", "format": "html"},
        headers=headers,
    )
    assert rep_html.status_code == 200 and "SAMREC" in rep_html.text and "Table 1" in rep_html.text

    rep_csv = client.post(
        f"/reporting/site/{sid}/compliance-report",
        json={"standard": "JORC_2012", "format": "csv"},
        headers=headers,
    )
    assert rep_csv.status_code == 200 and "GTIS (t)" in rep_csv.text

    # 10. Flow Canvas Sanitization Guard against 3D UTM Stockpile Coordinates
    net = client.post(f"/flow/networks?site_id={sid}&name=Test+Flow", headers=headers).json()
    nid = net["network_id"]
    sp_node = client.post(
        f"/flow/networks/{nid}/nodes",
        json={
            "name": "UTM Stockpile",
            "node_type": "Stockpile",
            "position_x": 356660.0,
            "position_y": 4989220.0,
            "capacity_tonnes": 500000.0,
        },
        headers=headers,
    ).json()
    full_net = client.get(f"/flow/networks/{nid}/full", headers=headers).json()
    fetched_sp = next(n for n in full_net["nodes"] if n["node_id"] == sp_node["node_id"])
    assert 0 <= fetched_sp["position_x"] <= 2000
    assert 0 <= fetched_sp["position_y"] <= 2000
    # Saving dragged layout preserves 3D UTM position while storing 2D canvas_position
    save_res = client.put(
        f"/flow/networks/{nid}/layout",
        json={"nodes": [{"node_id": sp_node["node_id"], "position_x": 512.0, "position_y": 144.0}], "arcs": []},
        headers=headers,
    )
    assert save_res.status_code == 200
    full_after = client.get(f"/flow/networks/{nid}/full", headers=headers).json()
    upd_sp = next(n for n in full_after["nodes"] if n["node_id"] == sp_node["node_id"])
    assert upd_sp["position_x"] == 512.0 and upd_sp["position_y"] == 144.0
    assert upd_sp["location_geometry"]["position"][0] == 356660.0
