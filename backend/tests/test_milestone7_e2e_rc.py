"""
Milestone 7 End-to-End Release Candidate UAT

Exercises the complete 4-Pillar MineOpt Pro v2 RC workflow against a fresh
Alembic-migrated database (`alembic upgrade head`) using authenticated API calls:
1. Auth & DB-backed user preferences (`PUT/GET /settings/preferences`)
2. Pillar 1 (Geology): 3D Kriging estimation -> BlockModel -> ActivityArea mining blocks
3. Pillar 4 (Shift Scheduling): Custom RosterTemplate + Qualification + Crew + Personnel
   + EquipmentUnit + PM Window -> OR-Tools CP-SAT solve -> ResourcePeriodParameters roll-up
4. Pillar 2 (Production Scheduling): OR-Tools MILP full-pass respecting M4 capacity roll-up
5. Pillar 3 (Material Flow, Blending & Wash Plant): Source -> ROM Stockpile -> CHPP (WashTable)
   -> ProductSink with Max Ash blend spec -> exact mass conservation (< 1e-4 t)
6. Version Publish immutability (`409` on edit) & Reporting exports (JSON, CSV, HTML)
"""

from datetime import datetime, timedelta
from pathlib import Path
import os
import sys

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import get_db
from app.domain.models_block_model import Block, BlockModelDefinition
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_flow import StockpileConfig, WashPlantConfig
from app.domain.models_resource import Activity, MaterialType, QualityField, Resource
from app.domain.models_wash_table import WashTable, WashTableRow
from app.main import app
from app.services.block_model_service import BlockModelService
from app.services.kriging_service import KrigingService, SamplePoint, VariogramModel, VariogramParams


@pytest.fixture()
def rc_uat_client(tmp_path):
    db_file = tmp_path / "rc_uat.db"
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file}")
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False}
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, TestingSessionLocal
    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


def test_full_4_pillar_rc_end_to_end_workflow(rc_uat_client):
    client, SessionLocal = rc_uat_client

    # 1. Auth & DB-backed user preferences
    reg = client.post(
        "/auth/register",
        json={"username": "chief_engineer", "password": "EnterprisePassword!2026"},
    )
    assert reg.status_code == 201
    from tests.conftest import grant_role_in_db
    grant_role_in_db(SessionLocal, "chief_engineer", "admin")
    tok = client.post(
        "/auth/token",
        data={"username": "chief_engineer", "password": "EnterprisePassword!2026"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}

    assert client.put(
        "/settings/preferences",
        headers=headers,
        json={"theme": "light", "sidebar_collapsed": True},
    ).status_code == 200
    prefs = client.get("/settings/preferences", headers=headers).json()
    assert prefs["theme"] == "light"
    assert prefs["sidebar_collapsed"] is True

    # 2. Seed Site, Calendar, Periods, MaterialTypes, QualityFields & Pillar 1 Geology
    base_dt = datetime(2026, 10, 1, 6, 0, 0)
    with SessionLocal() as db:
        site = Site(site_id="uat-site", name="Highveld Open-Cast RC")
        cal = Calendar(calendar_id="uat-cal", site_id="uat-site", name="12h Production")
        p1 = Period(
            period_id="uat-p1",
            calendar_id="uat-cal",
            name="Oct-01 Day",
            start_datetime=base_dt,
            end_datetime=base_dt + timedelta(hours=12),
            duration_hours=12.0,
            group_shift="Day",
            group_day="2026-10-01",
            is_working_period=True,
            sequence=1,
        )
        p2 = Period(
            period_id="uat-p2",
            calendar_id="uat-cal",
            name="Oct-01 Night",
            start_datetime=base_dt + timedelta(hours=12),
            end_datetime=base_dt + timedelta(hours=24),
            duration_hours=12.0,
            group_shift="Night",
            group_day="2026-10-01",
            is_working_period=True,
            sequence=2,
        )
        mat_coal = MaterialType(
            material_type_id="uat-coal", site_id="uat-site", name="ROM Coal", category="Coal"
        )
        qf_ash = QualityField(
            quality_field_id="uat-ash", site_id="uat-site", name="Ash", basis="ADB"
        )
        act = Activity(activity_id="uat-act", site_id="uat-site", name="Coal Mining")
        res = Resource(
            resource_id="uat-ex",
            site_id="uat-site",
            name="EX1200 Shovel",
            resource_type="Excavator",
            base_rate=200.0,  # 200 t/h * 12h = 2,400 t/shift
            cost_per_tonne=3.0,
        )
        db.add_all([site, cal, p1, p2, mat_coal, qf_ash, act, res])
        db.flush()

        # Pillar 1: 3D Kriging + BlockModel -> ActivityAreas
        samples = [
            SamplePoint(0, 0, 100, 11.5),
            SamplePoint(100, 0, 100, 12.0),
            SamplePoint(0, 100, 100, 11.0),
            SamplePoint(100, 100, 100, 12.5),
            SamplePoint(50, 50, 105, 11.8),
        ]
        est = KrigingService().ordinary_kriging(
            samples,
            [(25, 25, 102), (75, 75, 102)],
            VariogramParams(model=VariogramModel.SPHERICAL, nugget=0.1, sill=5.0, range=200.0),
        )
        assert est[0].estimation_method == "ordinary_kriging_3d"

        bm = BlockModelDefinition(
            model_id="uat-bm",
            site_id="uat-site",
            name="Seam 4 BM",
            origin_x=0.0,
            origin_y=0.0,
            origin_z=100.0,
            block_size_x=50.0,
            block_size_y=50.0,
            block_size_z=5.0,
            count_x=2,
            count_y=1,
            count_z=1,
        )
        db.add(bm)
        db.flush()
        db.add_all(
            [
                Block(
                    model_id="uat-bm",
                    i=0,
                    j=0,
                    k=0,
                    centroid_x=25.0,
                    centroid_y=25.0,
                    centroid_z=102.5,
                    tonnes=1000.0,
                    primary_field="Ash",
                    primary_value=est[0].estimated_value,
                    material_type_id="uat-coal",
                    quality_vector={"Ash": round(est[0].estimated_value, 2), "CV": 25.0},
                    is_mineable=True,
                ),
                Block(
                    model_id="uat-bm",
                    i=1,
                    j=0,
                    k=0,
                    centroid_x=75.0,
                    centroid_y=25.0,
                    centroid_z=102.5,
                    tonnes=1000.0,
                    primary_field="Ash",
                    primary_value=est[1].estimated_value,
                    material_type_id="uat-coal",
                    quality_vector={"Ash": round(est[1].estimated_value, 2), "CV": 24.8},
                    is_mineable=True,
                ),
            ]
        )
        db.flush()
        areas = BlockModelService(db).create_activity_areas_from_blocks(
            model_id="uat-bm", min_value=5.0, activity_type="Coal Mining", seam_name="Seam 4"
        )
        assert len(areas) == 1

        # Wash table for CHPP
        wt = WashTable(wash_table_id="uat-wt", site_id="uat-site", name="Seam 4 Wash")
        db.add(wt)
        db.flush()
        db.add_all(
            [
                WashTableRow(
                    wash_table_id="uat-wt",
                    rd_cutpoint=1.45,
                    cumulative_yield_fraction=0.72,
                    product_quality_vector={"Ash": 8.5, "CV": 27.5},
                    reject_quality_vector={"Ash": 52.0, "CV": 8.0},
                ),
                WashTableRow(
                    wash_table_id="uat-wt",
                    rd_cutpoint=1.60,
                    cumulative_yield_fraction=0.86,
                    product_quality_vector={"Ash": 11.2, "CV": 25.8},
                    reject_quality_vector={"Ash": 62.0, "CV": 4.5},
                ),
            ]
        )
        db.commit()

    # 3. Pillar 4: Shift Scheduling (CP-SAT) with PM window on Period 2
    tpl_id = client.post(
        "/shift-scheduling/roster-templates",
        headers=headers,
        json={
            "site_id": "uat-site",
            "name": "4-Panel 2D/2N/4O",
            "shift_duration_hours": 12.0,
            "changeover_loss_hours": 0.5,
            "pattern": ["Day", "Day", "Night", "Night", "Off", "Off", "Off", "Off"],
        },
    ).json()["template_id"]
    qual_id = client.post(
        "/shift-scheduling/qualifications",
        headers=headers,
        json={"site_id": "uat-site", "code": "EX1200", "name": "Shovel Ticket"},
    ).json()["qualification_id"]
    crew_id = client.post(
        "/shift-scheduling/crews",
        headers=headers,
        json={"site_id": "uat-site", "name": "Crew A", "roster_template_id": tpl_id, "cycle_offset_days": 0},
    ).json()["crew_id"]
    pers_id = client.post(
        "/shift-scheduling/personnel",
        headers=headers,
        json={"site_id": "uat-site", "employee_code": "OP-100", "full_name": "Bongani Khumalo", "crew_id": crew_id},
    ).json()["personnel_id"]
    cert_resp = client.post(
        f"/shift-scheduling/personnel/{pers_id}/qualifications",
        headers=headers,
        json={
            "qualification_id": qual_id,
            "issued_date": (base_dt - timedelta(days=30)).isoformat(),
            "expiry_date": (base_dt + timedelta(days=180)).isoformat(),
        },
    )
    assert cert_resp.status_code == 200
    unit_id = client.post(
        "/shift-scheduling/equipment-units",
        headers=headers,
        json={
            "site_id": "uat-site",
            "resource_id": "uat-ex",
            "unit_code": "EX-1201",
            "name": "Hitachi EX1200",
            "required_qualification_id": qual_id,
            "rated_hours_per_shift": 11.5,
        },
    ).json()["unit_id"]

    # PM window on Period 2 (Night shift)
    client.post(
        "/shift-scheduling/windows",
        headers=headers,
        json={
            "site_id": "uat-site",
            "target_type": "equipment",
            "target_id": unit_id,
            "start_datetime": (base_dt + timedelta(hours=12)).isoformat(),
            "end_datetime": (base_dt + timedelta(hours=24)).isoformat(),
            "reason": "Night Shift PM",
        },
    )

    shift_res = client.post(
        "/shift-scheduling/solve",
        headers=headers,
        json={"site_id": "uat-site", "calendar_id": "uat-cal"},
    ).json()
    assert shift_res["manned_unit_shifts"] == 1
    assert shift_res["maintenance_unit_shifts"] == 1
    rollup_by_p = {r["period_id"]: r["availability_fraction"] for r in shift_res["capacity_rollup"]}
    assert rollup_by_p["uat-p1"] == 1.0
    assert rollup_by_p["uat-p2"] == 0.0

    # 4. Pillar 2: Production Scheduling (OR-Tools MILP) consumes M4 availability roll-up
    ver_id = client.post(
        "/schedule/versions",
        headers=headers,
        json={"site_id": "uat-site", "name": "RC Baseline v1"},
    ).json()["version_id"]
    run_res = client.post(
        "/schedule/run/full-pass",
        headers=headers,
        json={"schedule_version_id": ver_id},
    ).json()
    assert run_res["status"] == "completed"
    assert run_res["total_tonnes"] == pytest.approx(2000.0, abs=0.5)

    tasks = client.get(f"/schedule/versions/{ver_id}/tasks", headers=headers).json()
    assert all(t["period_id"] == "uat-p1" for t in tasks)  # Period 2 had PM (0.0 avail)!

    # 5. Pillar 3: Flow Network + Wash Plant + Blending Spec
    net_id = client.post(
        "/flow/networks",
        headers=headers,
        params={"site_id": "uat-site", "name": "RC Coal Chain"},
    ).json()["network_id"]
    n_src = client.post(
        f"/flow/networks/{net_id}/nodes",
        headers=headers,
        json={"name": "Bench Source", "node_type": "Source"},
    ).json()["node_id"]
    n_wp = client.post(
        f"/flow/networks/{net_id}/nodes",
        headers=headers,
        json={"name": "Main CHPP", "node_type": "WashPlant", "feed_capacity_tph": 250.0, "wash_table_id": "uat-wt"},
    ).json()["node_id"]
    n_sink = client.post(
        f"/flow/networks/{net_id}/nodes",
        headers=headers,
        json={"name": "Export Loadout", "node_type": "ProductSink"},
    ).json()["node_id"]
    n_dump = client.post(
        f"/flow/networks/{net_id}/nodes",
        headers=headers,
        json={"name": "CHPP Rejects", "node_type": "Dump"},
    ).json()["node_id"]
    assert n_dump

    client.post(
        f"/flow/networks/{net_id}/arcs",
        headers=headers,
        json={"from_node_id": n_src, "to_node_id": n_wp},
    )
    a_wp_sink = client.post(
        f"/flow/networks/{net_id}/arcs",
        headers=headers,
        json={"from_node_id": n_wp, "to_node_id": n_sink},
    ).json()["arc_id"]
    client.post(
        f"/flow/arcs/{a_wp_sink}/objectives",
        headers=headers,
        json={"quality_field_id": "uat-ash", "max_value": 11.5, "softness": "Hard"},
    )

    flow_opt = client.post(
        "/flow/optimize",
        headers=headers,
        json={"site_id": "uat-site", "schedule_version_id": ver_id, "network_id": net_id},
    ).json()
    assert flow_opt["success"] is True
    assert flow_opt["mass_balance_error_tonnes"] < 1e-4
    assert len(flow_opt["wash_plant_operating_points"]) == 1

    # 6. Publish Schedule & Reporting Exports
    pub = client.post(f"/schedule/versions/{ver_id}/publish", headers=headers)
    assert pub.status_code == 200
    assert pub.json()["status"] == "Published"
    assert (
        client.post(
            f"/schedule/versions/{ver_id}/tasks",
            headers=headers,
            json={"planned_quantity": 50.0},
        ).status_code
        == 409
    )

    dash = client.get(f"/reporting/dashboard/{ver_id}", headers=headers)
    assert dash.status_code == 200
    assert dash.json()["coal_tons"] == pytest.approx(2000.0, abs=0.5)

    for fmt, rtype in (
        ("json", "plant_performance"),
        ("csv", "daily_summary"),
        ("html", "quality_compliance"),
    ):
        exp = client.post(
            f"/reporting/export/{fmt}/{rtype}",
            headers=headers,
            json={"schedule_version_id": ver_id},
        )
        assert exp.status_code == 200
        assert len(exp.text) > 20
