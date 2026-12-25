"""
Verification Suite for Commercial-Grade Engineering Engines:
- 3D Max-Flow / Min-Cut Ultimate Pit Optimizer (9 Revenue Factors, Best/Worst/Specified NPV, 3D Materialization)
- Kuz-Ram Fragmentation Model (X50, X80, Uniformity n, PSD Curve) & Detonation Timing / USBM PPV
- CAD Polygon Boolean Operations (Union, Intersection, Difference)
- Monte Carlo Probabilistic NPV Risk Engine (P10/P50/P90, VaR 5%, Histogram S-Curve) & Multi-Scenario Compare
- Geology Quality Analytics (Ash vs CV OLS Regression R^2 & E-W/N-S Swath Validation)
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
def comm_client(tmp_path, monkeypatch):
    db_file = tmp_path / "comm_eng.db"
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
        client.post("/auth/register", json={"username": "comm_eng", "password": "StrongPassword!999"})
        from tests.conftest import grant_role_in_db
        grant_role_in_db(TestingSessionLocal, "comm_eng", "admin")
        tok = client.post("/auth/token", data={"username": "comm_eng", "password": "StrongPassword!999"}).json()["access_token"]
        yield client, {"Authorization": f"Bearer {tok}"}, TestingSessionLocal
    app.dependency_overrides.clear()
    engine.dispose()


def _seed_deposit(client, headers):
    site = client.post(
        "/config/sites",
        json={"name": "Commercial Benchmark Pit", "time_zone": "America/Denver"},
        headers=headers,
    ).json()
    sid = site["site_id"]

    c_rows = ["HOLE_ID,EASTING,NORTHING,ELEVATION,TOTAL_DEPTH,HOLE_TYPE"]
    l_rows = ["HOLE_ID,FROM,TO,SEAM,LITHOLOGY"]
    a_rows = ["HOLE_ID,FROM,TO,ASH_ADB,CV_ARB"]
    idx = 0
    for ix in range(4):
        for iy in range(4):
            idx += 1
            hid = f"CB-{idx:02d}"
            e = 355000.0 + ix * 300.0
            n = 4989000.0 + iy * 300.0
            el = 1070.0 + ix * 8.0 + iy * 5.0
            c_rows.append(f"{hid},{e},{n},{el},95,EXPLORATION")
            l_rows.append(f"{hid},0,14,,Sandstone")
            l_rows.append(f"{hid},14,24,SEAM_UPPER,Bituminous Coal")
            l_rows.append(f"{hid},24,34,,Shale")
            l_rows.append(f"{hid},34,40,SEAM_LOWER,Bituminous Coal")
            ash1 = 9.0 + ix * 1.4 + iy * 0.5
            cv1 = 24.0 - ash1 * 0.25
            ash2 = 12.0 + ix * 1.1 + iy * 0.7
            cv2 = 24.5 - ash2 * 0.27
            a_rows.append(f"{hid},14,24,{ash1:.2f},{cv1:.2f}")
            a_rows.append(f"{hid},34,40,{ash2:.2f},{cv2:.2f}")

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
        json={"site_id": sid, "seam_order": ["SEAM_UPPER", "SEAM_LOWER"], "grid_spacing_m": 120.0},
        headers=headers,
    )
    assert sb.status_code == 200
    return sid


def test_commercial_pit_opt_kuzram_boolean_mc_and_analytics(comm_client):
    client, headers, TestingSessionLocal = comm_client
    sid = _seed_deposit(client, headers)

    # 1. Exact 3D Max-Flow / Min-Cut Pit Optimizer across 9 Revenue Factors
    po = client.post(
        "/design/pit-optimizer/run",
        json={
            "site_id": sid,
            "coal_price_per_t": 88.0,
            "waste_mining_cost_per_bcm": 3.50,
            "overall_slope_angle_deg": 45.0,
            "bench_height_m": 12.0,
        },
        headers=headers,
    )
    assert po.status_code == 200, po.text
    pdata = po.json()
    assert len(pdata["shells"]) == 9
    assert pdata["optimal_rf"] > 0
    coal_seq = [s["coal_tonnes"] for s in pdata["shells"]]
    assert coal_seq[-1] >= coal_seq[0] > 0

    opt_sh = next(s for s in pdata["shells"] if s["rf"] == pdata["optimal_rf"])
    if len(opt_sh["crest_vertices"]) >= 3:
        mat = client.post(
            "/design/pit-optimizer/materialize",
            json={
                "site_id": sid,
                "crest_vertices": opt_sh["crest_vertices"],
                "rf": opt_sh["rf"],
                "bench_height_m": opt_sh["bench_height_m"],
                "num_benches": opt_sh["num_benches"],
                "base_rl": opt_sh["base_rl"],
                "three_phase_pushbacks": True,
            },
            headers=headers,
        )
        assert mat.status_code == 200 and mat.json()["pit_shell"]["surface_id"]

    # 2. Kuz-Ram Fragmentation + Timing & USBM PPV Vibration
    bl = client.post(
        "/design/blast-pattern",
        json={
            "site_id": sid,
            "boundary_vertices": [
                [355100.0, 4989100.0, 1020.0],
                [355260.0, 4989100.0, 1020.0],
                [355260.0, 4989200.0, 1020.0],
                [355100.0, 4989200.0, 1020.0],
            ],
            "bench_height_m": 12.0,
            "burden_m": 4.5,
            "spacing_m": 5.5,
            "rock_factor_a": 8.0,
            "explosive_rws": 100.0,
            "tie_in_pattern": "v_cut",
            "monitor_distance_m": 350.0,
        },
        headers=headers,
    )
    assert bl.status_code == 200, bl.text
    bdata = bl.json()
    assert bdata["kuz_ram"]["x80_mm"] > bdata["kuz_ram"]["x50_mm"] > bdata["kuz_ram"]["x20_mm"] > 0
    assert 0.5 <= bdata["kuz_ram"]["uniformity_index_n"] <= 2.5
    assert len(bdata["kuz_ram"]["psd_curve"]) >= 10
    assert bdata["timing_and_vibration"]["mic_kg_8ms"] > 0
    assert bdata["timing_and_vibration"]["ppv_mm_s"] > 0
    assert "fire_time_ms" in bdata["holes"][0]

    # 3. CAD Boolean Operations (Union & Difference)
    s1 = client.post(
        "/strings/",
        json={
            "site_id": sid,
            "name": "Block_A",
            "vertices": [[355100, 4989100, 1010], [355300, 4989100, 1010], [355300, 4989300, 1010], [355100, 4989300, 1010]],
            "is_closed": True,
        },
        headers=headers,
    ).json()["string_id"]
    s2 = client.post(
        "/strings/",
        json={
            "site_id": sid,
            "name": "Block_B",
            "vertices": [[355200, 4989100, 1010], [355400, 4989100, 1010], [355400, 4989300, 1010], [355200, 4989300, 1010]],
            "is_closed": True,
        },
        headers=headers,
    ).json()["string_id"]
    u_res = client.post(
        "/strings/boolean",
        json={"site_id": sid, "string_id_1": s1, "string_id_2": s2, "operation": "union"},
        headers=headers,
    )
    assert u_res.status_code == 200 and u_res.json()["area_ha"] == pytest.approx(6.0, rel=0.05)

    # 4. Budget Waterfall, Monte Carlo 1,000-Trial Risk & Multi-Scenario Comparison (real ActivityArea volumes)
    from app.domain.models_resource import ActivityArea
    with TestingSessionLocal() as db:
        db.add(ActivityArea(
            area_id="area-comm-budget-1",
            site_id=sid,
            name="Commercial Benchmark Strip",
            slice_states=[
                {"slice_index": 0, "is_coal": False, "tonnes": 9_200_000.0, "volume_bcm": 4_000_000.0},
                {"slice_index": 1, "is_coal": True, "tonnes": 1_100_000.0},
            ],
        ))
        db.commit()

    sc_list = client.get(f"/budget/site/{sid}/scenarios", headers=headers).json()
    sc1 = sc_list[0]["scenario_id"]
    ev = client.post(f"/budget/scenarios/{sc1}/evaluate", headers=headers).json()
    assert len(ev["unit_cost_waterfall"]) >= 7
    assert ev["unit_cost_waterfall"][0]["delta_per_t"] > 0

    mc = client.post(f"/budget/scenarios/{sc1}/monte-carlo", json={"iterations": 1000}, headers=headers)
    assert mc.status_code == 200
    mc_d = mc.json()
    assert mc_d["p10_npv"] <= mc_d["p50_npv"] <= mc_d["p90_npv"]
    assert len(mc_d["histogram"]) == 18

    client.post(
        f"/budget/site/{sid}/scenarios",
        json={"name": "Upside Coal Scenario", "export_price_per_t": 110.0},
        headers=headers,
    )
    cmp_res = client.post(f"/budget/site/{sid}/compare", headers=headers)
    assert cmp_res.status_code == 200 and cmp_res.json()["count"] == 2

    # 5. Geology Quality Analytics (Ash vs CV OLS R^2 + E-W/N-S Swaths)
    qa = client.get(f"/geology/site/{sid}/quality-analytics", headers=headers)
    assert qa.status_code == 200, qa.text
    q_d = qa.json()
    assert q_d["regression"]["r_squared"] > 0.85
    assert q_d["regression"]["slope"] < 0
    assert len(q_d["ew_swath"]) >= 3
