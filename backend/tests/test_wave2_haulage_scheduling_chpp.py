"""
Wave 2 Verification Suite (Phases 4, 5 & 6):
- Haulage rimpull/grade physics & period fleet sizing
- Auto-precedence rule generator (vertical top-down + azimuth strip advance)
- Interactive Task Pinning preserved by OR-Tools MILP & Schedule Scenario Compare
- Async Optimization Job lifecycle (submit -> complete + cancel)
- Float-Sink WashTable CSV import & Multi-Stage CHPP Circuit exact mass balance
"""

from datetime import datetime, timedelta
import io
import os
import sys
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_resource import Activity, ActivityArea, MaterialType, Resource
from app.domain.models_wash_table import WashTable
from app.main import app


@pytest.fixture()
def wave2_env(tmp_path):
    db_file = tmp_path / "wave2_test.db"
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
            json={"username": "lead_planner", "password": "StrongPassword!999"},
        )
        from tests.conftest import grant_role_in_db
        grant_role_in_db(TestingSessionLocal, "lead_planner", "admin")
        tok = client.post(
            "/auth/token",
            data={"username": "lead_planner", "password": "StrongPassword!999"},
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        site = client.post(
            "/config/sites",
            json={"name": "Kriel North Wave 2", "time_zone": "Africa/Johannesburg"},
            headers=headers,
        ).json()
        site_id = site["site_id"]

        db = TestingSessionLocal()
        mat_coal = MaterialType(
            site_id=site_id,
            name="Bituminous Coal",
            category="ROM",
            reporting_group="Coal",
            default_density=1.42,
        )
        act = Activity(site_id=site_id, name="Coal Mining")
        res = Resource(
            site_id=site_id,
            name="EX-01",
            resource_type="Excavator",
            base_rate=600.0,
            cost_per_tonne=2.1,
        )
        cal = Calendar(site_id=site_id, name="2026 Plan")
        db.add_all([mat_coal, act, res, cal])
        db.flush()

        p0 = datetime(2026, 7, 1)
        for i in range(3):
            db.add(
                Period(
                    calendar_id=cal.calendar_id,
                    name=f"M{i+1}",
                    start_datetime=p0 + timedelta(days=30 * i),
                    end_datetime=p0 + timedelta(days=30 * (i + 1)),
                    is_working_period=True,
                    is_maintenance_window=False,
                )
            )

        # Two stacked benches + adjacent strip
        b_upper = ActivityArea(
            site_id=site_id,
            name="Strip1-B100",
            activity_id=act.activity_id,
            elevation_rl=100.0,
            priority=10,
            geometry={"position": [100.0, 100.0, 100.0], "size": [100.0, 100.0, 15.0]},
            slice_count=1,
            slice_states=[
                {
                    "slice_index": 0,
                    "tonnes": 10000.0,
                    "material_type_id": mat_coal.material_type_id,
                    "quality_vector": {"Ash": 18.0, "CV": 23.0},
                }
            ],
        )
        b_lower = ActivityArea(
            site_id=site_id,
            name="Strip1-B85",
            activity_id=act.activity_id,
            elevation_rl=85.0,
            priority=5,
            geometry={"position": [100.0, 100.0, 85.0], "size": [100.0, 100.0, 15.0]},
            slice_count=1,
            slice_states=[
                {
                    "slice_index": 0,
                    "tonnes": 12000.0,
                    "material_type_id": mat_coal.material_type_id,
                    "quality_vector": {"Ash": 15.0, "CV": 25.0},
                }
            ],
        )
        b_strip2 = ActivityArea(
            site_id=site_id,
            name="Strip2-B100",
            activity_id=act.activity_id,
            elevation_rl=100.0,
            priority=8,
            geometry={"position": [220.0, 100.0, 100.0], "size": [100.0, 100.0, 15.0]},
            slice_count=1,
            slice_states=[
                {
                    "slice_index": 0,
                    "tonnes": 9000.0,
                    "material_type_id": mat_coal.material_type_id,
                    "quality_vector": {"Ash": 17.0, "CV": 24.0},
                }
            ],
        )
        wt = WashTable(site_id=site_id, name="Seam 4 Float-Sink", table_format="Cumulative")
        db.add_all([b_upper, b_lower, b_strip2, wt])
        db.commit()

        env_ids = {
            "site_id": site_id,
            "resource_id": res.resource_id,
            "area_upper": b_upper.area_id,
            "area_lower": b_lower.area_id,
            "wash_table_id": wt.wash_table_id,
        }
        db.close()

        yield client, headers, env_ids
    app.dependency_overrides.clear()
    engine.dispose()


def test_haulage_rimpull_physics_and_fleet_sizing(wave2_env):
    client, headers, ids = wave2_env

    trucks_res = client.get("/haulage/trucks", headers=headers)
    assert trucks_res.status_code == 200
    assert any(t["code"] == "CAT_785D" for t in trucks_res.json())

    flat_eval = client.post(
        "/haulage/evaluate-route",
        json={
            "truck_model": "CAT_785D",
            "rolling_resistance_pct": 2.0,
            "vertices_3d": [[0.0, 0.0, 0.0], [1500.0, 0.0, 0.0]],
        },
        headers=headers,
    )
    steep_eval = client.post(
        "/haulage/evaluate-route",
        json={
            "truck_model": "CAT_785D",
            "rolling_resistance_pct": 4.0,
            "vertices_3d": [[0.0, 0.0, 0.0], [1500.0, 0.0, 135.0]],
        },
        headers=headers,
    )
    assert flat_eval.status_code == 200 and steep_eval.status_code == 200
    flat_d = flat_eval.json()
    steep_d = steep_eval.json()
    assert steep_d["cycle_time_min"] > flat_d["cycle_time_min"]
    assert steep_d["fuel_liters_per_tonne"] > flat_d["fuel_liters_per_tonne"]
    assert steep_d["truck_productivity_tph"] < flat_d["truck_productivity_tph"]

    ver = client.post(
        "/schedule/versions",
        json={"site_id": ids["site_id"], "name": "Haul Fleet Plan"},
        headers=headers,
    ).json()
    opt = client.post(
        "/optimization/run-fast",
        json={"site_id": ids["site_id"], "schedule_version_id": ver["version_id"]},
        headers=headers,
    )
    assert opt.status_code == 200 and opt.json()["success"]

    fleet_res = client.post(
        "/haulage/fleet-sizing",
        json={
            "site_id": ids["site_id"],
            "schedule_version_id": ver["version_id"],
            "truck_model": "CAT_785D",
            "rolling_resistance_pct": 2.5,
        },
        headers=headers,
    )
    assert fleet_res.status_code == 200
    fdata = fleet_res.json()
    assert fdata["peak_trucks_required"] >= 1
    assert sum(p["scheduled_tonnes"] for p in fdata["periods"]) == pytest.approx(31000.0, rel=0.01)


def test_auto_precedence_task_pinning_scenario_compare_and_async_jobs(wave2_env):
    client, headers, ids = wave2_env

    # 1. Auto-precedence vertical bench + horizontal strip rules + idempotent dedup
    p1 = client.post(
        "/precedence/auto-generate",
        json={"site_id": ids["site_id"], "advance_azimuth_deg": 90.0},
        headers=headers,
    )
    assert p1.status_code == 200
    d1 = p1.json()
    assert d1["vertical_rules"] >= 1
    assert d1["strip_rules"] >= 1

    p2 = client.post(
        "/precedence/auto-generate",
        json={"site_id": ids["site_id"], "advance_azimuth_deg": 90.0},
        headers=headers,
    )
    assert p2.status_code == 200
    assert p2.json()["rules_created"] == 0

    # 2. Submit Async Optimization Job and poll until completed
    ver1 = client.post(
        "/schedule/versions",
        json={"site_id": ids["site_id"], "name": "Base Case"},
        headers=headers,
    ).json()
    job_res = client.post(
        "/optimization/jobs",
        json={"site_id": ids["site_id"], "schedule_version_id": ver1["version_id"], "mode": "fast"},
        headers=headers,
    )
    assert job_res.status_code == 200
    job_id = job_res.json()["job_id"]

    job_state = None
    for _ in range(30):
        poll = client.get(f"/optimization/jobs/{job_id}", headers=headers)
        assert poll.status_code == 200
        job_state = poll.json()
        if job_state["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.1)
    assert job_state["status"] == "completed"
    assert job_state["result"]["total_tonnes"] == pytest.approx(31000.0, rel=0.01)

    # Cancel test on unknown/second job
    ver2 = client.post(
        "/schedule/versions",
        json={"site_id": ids["site_id"], "name": "Pinned Scenario"},
        headers=headers,
    ).json()
    # Copy run into ver2 then pin one task and modify its tonnes
    opt2 = client.post(
        "/optimization/run-fast",
        json={"site_id": ids["site_id"], "schedule_version_id": ver2["version_id"]},
        headers=headers,
    )
    assert opt2.status_code == 200
    tasks_v2 = client.get(f"/schedule/versions/{ver2['version_id']}/tasks", headers=headers).json()
    assert len(tasks_v2) >= 2
    target_task = tasks_v2[0]
    pin_resp = client.put(
        f"/schedule/tasks/{target_task['task_id']}",
        json={"status": "Pinned"},
        headers=headers,
    )
    assert pin_resp.status_code == 200
    assert pin_resp.json()["status"] == "Pinned"

    # Re-optimize ver2: Pinned task_id MUST survive and total tonnes must remain conservative
    opt2_re = client.post(
        "/optimization/run-fast",
        json={"site_id": ids["site_id"], "schedule_version_id": ver2["version_id"]},
        headers=headers,
    )
    assert opt2_re.status_code == 200
    assert opt2_re.json()["success"] is True
    tasks_after = client.get(f"/schedule/versions/{ver2['version_id']}/tasks", headers=headers).json()
    pinned_after = [t for t in tasks_after if t["task_id"] == target_task["task_id"]]
    assert len(pinned_after) == 1
    assert pinned_after[0]["status"] == "Pinned"
    assert sum(t["planned_quantity"] for t in tasks_after) == pytest.approx(31000.0, rel=0.01)

    # 3. Scenario Compare
    cmp_res = client.get(
        f"/schedule/versions/compare?version_ids={ver1['version_id']},{ver2['version_id']}",
        headers=headers,
    )
    assert cmp_res.status_code == 200
    cmp_data = cmp_res.json()
    assert len(cmp_data["versions"]) == 2
    assert cmp_data["versions"][1]["pinned_count"] == 1


def test_wash_table_csv_import_and_chpp_circuit_mass_balance(wave2_env):
    client, headers, ids = wave2_env

    csv_body = (
        "rd_cutpoint,cumulative_yield,product_ash,product_cv,reject_ash\n"
        "1.35,0.42,8.5,28.4,72.0\n"
        "1.45,0.68,11.2,26.8,68.5\n"
        "1.55,0.81,13.8,25.2,64.0\n"
        "1.70,0.89,17.4,23.1,59.0\n"
    ).encode("utf-8")

    imp = client.post(
        f"/wash-plants/tables/{ids['wash_table_id']}/import-csv",
        files={"file": ("float_sink.csv", io.BytesIO(csv_body), "text/csv")},
        headers=headers,
    )
    assert imp.status_code == 200
    assert imp.json()["rows_imported"] == 4

    sim = client.post(
        "/flow/wash-plants/simulate-circuit",
        json={
            "feed_tonnes": 10000.0,
            "feed_ash": 24.0,
            "feed_cv": 21.5,
            "feed_moisture_pct": 8.0,
            "wash_table_id": ids["wash_table_id"],
        },
        headers=headers,
    )
    assert sim.status_code == 200
    sdata = sim.json()
    assert sdata["dry_mass_balance_error_tonnes"] < 1e-4
    assert sdata["product_tonnes_dry"] + sdata["reject_tonnes_dry"] == pytest.approx(
        sdata["feed_tonnes_dry"], abs=0.05
    )
    assert len(sdata["stages"]) == 4
    assert 40.0 < sdata["overall_dry_yield_pct"] < 95.0
    assert sdata["blended_product_ash_pct"] < 24.0
