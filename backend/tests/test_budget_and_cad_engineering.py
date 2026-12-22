"""
Automated Verification Suite for:
- Extended CAD String Geometry (fillet, drape onto TIN surface, 3D metrics & grade compliance)
- Stratigraphic Grid Math & Borehole Seam Correlation Matrix
- Multi-Sector Geotechnical Slope Domains, Pushback Phasing, Drill & Blast Pattern, Ramp Audit
- LOM Mine Budgeting, Cashflow, NPV/IRR, Tornado Sensitivity & CSV/HTML Exports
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
def eng_client(tmp_path, monkeypatch):
    db_file = tmp_path / "eng_deep.db"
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
        client.post("/auth/register", json={"username": "deep_eng", "password": "StrongPassword!999"})
        from tests.conftest import grant_role_in_db
        grant_role_in_db(TestingSessionLocal, "deep_eng", "admin")
        tok = client.post("/auth/token", data={"username": "deep_eng", "password": "StrongPassword!999"}).json()["access_token"]
        yield client, {"Authorization": f"Bearer {tok}"}, TestingSessionLocal
    app.dependency_overrides.clear()
    engine.dispose()


def _seed_site_with_seams_and_surface(client, headers):
    site = client.post(
        "/config/sites",
        json={"name": "Deep Engineering Test Pit", "time_zone": "America/Denver"},
        headers=headers,
    ).json()
    sid = site["site_id"]

    c_rows = ["HOLE_ID,EASTING,NORTHING,ELEVATION,TOTAL_DEPTH,HOLE_TYPE"]
    l_rows = ["HOLE_ID,FROM,TO,SEAM,LITHOLOGY"]
    a_rows = ["HOLE_ID,FROM,TO,ASH_ADB,CV_ARB"]
    idx = 0
    for ix in range(3):
        for iy in range(3):
            idx += 1
            hid = f"BH-{idx:02d}"
            e = 355000.0 + ix * 300.0
            n = 4989000.0 + iy * 300.0
            el = 1060.0 + ix * 12.0 + iy * 8.0
            c_rows.append(f"{hid},{e},{n},{el},95,EXPLORATION")
            l_rows.append(f"{hid},0,18,,Sandstone")
            l_rows.append(f"{hid},18,25,SEAM_A,Bituminous Coal")
            l_rows.append(f"{hid},25,36,,Mudstone")
            l_rows.append(f"{hid},36,41,SEAM_B,Bituminous Coal")
            a_rows.append(f"{hid},18,25,11.2,22.4")
            a_rows.append(f"{hid},36,41,13.5,21.1")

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
    assert imp.status_code == 200

    sb = client.post(
        "/geology/stratigraphy/build",
        json={
            "site_id": sid,
            "seam_order": ["SEAM_A", "SEAM_B"],
            "grid_spacing_m": 100.0,
            "bow_depth_m": 3.0,
        },
        headers=headers,
    )
    assert sb.status_code == 200
    return sid


def test_cad_geometry_grid_math_design_and_budget_pipeline(eng_client):
    client, headers, TestingSessionLocal = eng_client
    sid = _seed_site_with_seams_and_surface(client, headers)

    # 1. CAD String creation, fillet, drape onto surface & full metrics + ramp audit
    surfs = client.get(f"/surfaces/site/{sid}", headers=headers).json()
    target_surf_id = surfs[0]["surface_id"]

    st_res = client.post(
        "/strings/",
        json={
            "site_id": sid,
            "name": "Ultimate_Pit_Outline",
            "vertices": [
                [355100.0, 4989100.0, 1000.0],
                [355500.0, 4989100.0, 1005.0],
                [355500.0, 4989500.0, 1020.0],
                [355100.0, 4989500.0, 1010.0],
            ],
            "string_type": "pit_boundary",
            "is_closed": True,
            "layer": "PIT_DESIGN",
        },
        headers=headers,
    )
    assert st_res.status_code == 200
    str_id = st_res.json()["string_id"]

    fil = client.post(f"/strings/{str_id}/fillet?radius_m=20&segments=3", headers=headers)
    assert fil.status_code == 200 and fil.json()["vertex_count"] > 4

    draped = client.post(f"/strings/{str_id}/drape?surface_id={target_surf_id}&z_offset=2.0", headers=headers)
    assert draped.status_code == 200 and draped.json()["surface_id"] == target_surf_id

    metrics = client.get(f"/strings/{str_id}/metrics?max_allowed_grade_pct=12.0", headers=headers)
    assert metrics.status_code == 200
    mdata = metrics.json()
    assert mdata["area_ha"] > 10.0
    assert mdata["length_3d_m"] > 1200.0

    ramp_str = client.post(
        "/strings/",
        json={
            "site_id": sid,
            "name": "Main_Haul_Ramp",
            "vertices": [
                [355100.0, 4989100.0, 1000.0],
                [355300.0, 4989100.0, 1018.0],
                [355450.0, 4989250.0, 1036.0],
            ],
            "string_type": "ramp",
            "is_closed": False,
        },
        headers=headers,
    ).json()["string_id"]

    audit = client.post(
        "/design/audit-ramp",
        json={"site_id": sid, "string_id": ramp_str, "max_grade_pct": 10.0, "min_turn_radius_m": 25.0},
        headers=headers,
    )
    assert audit.status_code == 200 and audit.json()["total_length_3d_m"] > 350.0

    # 2. Stratigraphic Grid Math & Seam Correlation Matrix
    gm = client.post(
        "/geology/grid-math",
        json={"site_id": sid, "operation": "economic_sr_mask", "max_strip_ratio": 12.0, "min_thickness_m": 0.6},
        headers=headers,
    )
    assert gm.status_code == 200
    gm_data = gm.json()
    assert gm_data["economic_coal_tonnes"] > 0 and gm_data["economic_area_ha"] > 0

    ib = client.post(
        "/geology/grid-math",
        json={"site_id": sid, "operation": "interburden", "seam_a": "SEAM_A", "seam_b": "SEAM_B"},
        headers=headers,
    )
    assert ib.status_code == 200 and ib.json()["mean_val"] > 5.0

    corr = client.get(f"/geology/site/{sid}/seam-correlation", headers=headers)
    assert corr.status_code == 200
    cdata = corr.json()
    assert cdata["hole_count"] == 9 and "SEAM_A" in cdata["seams"]

    # 3. Multi-Sector Slope Domains Pit, Pushbacks & Drill/Blast Pattern
    pit = client.post(
        "/design/project-pit",
        json={
            "site_id": sid,
            "base_vertices": [
                [355120.0, 4989120.0, 1005.0],
                [355480.0, 4989120.0, 1005.0],
                [355480.0, 4989480.0, 1005.0],
                [355120.0, 4989480.0, 1005.0],
            ],
            "num_benches": 3,
            "bench_height_m": 12.0,
            "slope_domains": [
                {"azimuth_start_deg": 315, "azimuth_end_deg": 45, "batter_angle_deg": 68, "berm_width_m": 7},
                {"azimuth_start_deg": 45, "azimuth_end_deg": 315, "batter_angle_deg": 58, "berm_width_m": 9},
            ],
        },
        headers=headers,
    )
    assert pit.status_code == 200 and pit.json()["slope_domains_applied"] == 2

    pb = client.post(
        "/design/generate-pushbacks",
        json={
            "site_id": sid,
            "ultimate_vertices": [
                [355100.0, 4989100.0, 1005.0],
                [355500.0, 4989100.0, 1005.0],
                [355500.0, 4989500.0, 1005.0],
                [355100.0, 4989500.0, 1005.0],
            ],
            "num_phases": 3,
            "starter_scale_pct": 45.0,
        },
        headers=headers,
    )
    assert pb.status_code == 200
    pb_data = pb.json()
    assert pb_data["phases_created"] == 3 and pb_data["ultimate_coal_tonnes"] > 0

    blast = client.post(
        "/design/blast-pattern",
        json={
            "site_id": sid,
            "boundary_vertices": [
                [355150.0, 4989150.0, 1030.0],
                [355250.0, 4989150.0, 1030.0],
                [355250.0, 4989230.0, 1030.0],
                [355150.0, 4989230.0, 1030.0],
            ],
            "bench_height_m": 12.0,
            "burden_m": 4.5,
            "spacing_m": 5.5,
            "pattern_type": "staggered",
        },
        headers=headers,
    )
    assert blast.status_code == 200
    bdata = blast.json()
    assert bdata["total_holes"] > 100
    assert 0.2 <= bdata["powder_factor_kg_bcm"] <= 2.5
    assert bdata["unit_cost_per_bcm"] > 0

    # 4. Mine Budgeting, Cashflow, NPV/IRR, Tornado Sensitivity & Exports (seeded with real ActivityArea volumes)
    from app.domain.models_resource import ActivityArea
    with TestingSessionLocal() as db:
        db.add(ActivityArea(
            area_id="area-budget-eng-1",
            site_id=sid,
            name="Pit A Benchmark Strip",
            slice_states=[
                {"slice_index": 0, "is_coal": False, "tonnes": 6_900_000.0, "volume_bcm": 3_000_000.0},
                {"slice_index": 1, "is_coal": True, "tonnes": 950_000.0},
            ],
        ))
        db.commit()

    scens = client.get(f"/budget/site/{sid}/scenarios", headers=headers)
    assert scens.status_code == 200 and len(scens.json()) == 1
    sc_id = scens.json()[0]["scenario_id"]

    upd = client.put(
        f"/budget/scenarios/{sc_id}",
        json={"export_price_per_t": 98.0, "chpp_yield_pct": 88.0},
        headers=headers,
    )
    assert upd.status_code == 200 and upd.json()["export_price_per_t"] == 98.0

    ev = client.post(f"/budget/scenarios/{sc_id}/evaluate", headers=headers)
    assert ev.status_code == 200
    ev_data = ev.json()
    assert ev_data["kpis"]["lom_revenue"] > 0
    assert len(ev_data["periods"]) >= 4
    assert len(ev_data["tornado_sensitivity"]) == 4

    csv_exp = client.get(f"/budget/scenarios/{sc_id}/export?format=csv", headers=headers)
    assert csv_exp.status_code == 200 and "Free Cash Flow" in csv_exp.text

    html_exp = client.get(f"/budget/scenarios/{sc_id}/export?format=html", headers=headers)
    assert html_exp.status_code == 200 and "LOM Financial" in html_exp.text

    forked = client.post(
        f"/budget/site/{sid}/scenarios",
        json={"name": "Downside Sensitivity", "export_price_per_t": 72.0},
        headers=headers,
    )
    assert forked.status_code == 200
    f_id = forked.json()["scenario_id"]
    d_res = client.delete(f"/budget/scenarios/{f_id}", headers=headers)
    assert d_res.status_code == 200 and d_res.json()["deleted"] is True
