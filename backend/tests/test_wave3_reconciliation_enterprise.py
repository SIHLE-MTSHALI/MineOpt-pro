"""
Wave 3 Verification Suite (Phases 7 & 8):
- Survey cut/fill auto-depletion updating ActivityArea slice_states
- Weighbridge & Plant Feed CSV ingestion + F1/F2/F3 reconciliation math
- Audited stockpile survey adjustment (StockpileConfig + AuditLog)
- Shift operator reassignment & double-booking 409 conflict rejection
- Admin RBAC user creation, role update, audit logs, system health, and Executive Pack (json/html/csv)
"""

from datetime import datetime, timedelta
import io
import os
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_flow import FlowNetwork, FlowNode
from app.domain.models_resource import Activity, ActivityArea, MaterialType, Resource
from app.domain.models_shift_scheduling import EquipmentUnit, Personnel, ShiftAssignment
from app.main import app


@pytest.fixture()
def wave3_env(tmp_path):
    db_file = tmp_path / "wave3_test.db"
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
            json={"username": "mine_admin", "password": "StrongPassword!999"},
        )
        from tests.conftest import grant_role_in_db
        grant_role_in_db(TestingSessionLocal, "mine_admin", "admin")
        tok = client.post(
            "/auth/token",
            data={"username": "mine_admin", "password": "StrongPassword!999"},
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        site = client.post(
            "/config/sites",
            json={"name": "Optimum Wave 3", "time_zone": "Africa/Johannesburg"},
            headers=headers,
        ).json()
        site_id = site["site_id"]

        db = TestingSessionLocal()
        mat = MaterialType(
            site_id=site_id,
            name="Steam Coal",
            category="ROM",
            reporting_group="Coal",
            default_density=1.45,
        )
        act = Activity(site_id=site_id, name="Mining")
        res = Resource(
            site_id=site_id,
            name="SHV-01",
            resource_type="Excavator",
            base_rate=500.0,
        )
        cal = Calendar(site_id=site_id, name="Cal 2026")
        db.add_all([mat, act, res, cal])
        db.flush()

        p0 = datetime(2026, 8, 1)
        period1 = Period(
            calendar_id=cal.calendar_id,
            name="S1",
            start_datetime=p0,
            end_datetime=p0 + timedelta(days=7),
            is_working_period=True,
            is_maintenance_window=False,
        )
        db.add(period1)
        db.flush()

        area = ActivityArea(
            site_id=site_id,
            name="PitA-B100",
            activity_id=act.activity_id,
            elevation_rl=100.0,
            geometry={"position": [100.0, 100.0, 100.0], "size": [100.0, 100.0, 10.0]},
            slice_count=1,
            slice_states=[
                {
                    "slice_index": 0,
                    "tonnes": 10000.0,
                    "material_type_id": mat.material_type_id,
                    "quality_vector": {"Ash": 18.0, "CV": 24.0},
                }
            ],
        )
        db.add(area)

        net = FlowNetwork(site_id=site_id, name="ROM Network")
        db.add(net)
        db.flush()
        sp_node = FlowNode(
            network_id=net.network_id,
            name="ROM Stockpile 1",
            node_type="Stockpile",
            capacity_tonnes=50000.0,
        )
        db.add(sp_node)

        op1 = Personnel(site_id=site_id, employee_code="OP01", full_name="Alice Nkosi")
        op2 = Personnel(site_id=site_id, employee_code="OP02", full_name="Bheki Zulu")
        unit1 = EquipmentUnit(
            site_id=site_id,
            resource_id=res.resource_id,
            unit_code="EX-101",
            name="Cat 6040 #1",
        )
        unit2 = EquipmentUnit(
            site_id=site_id,
            resource_id=res.resource_id,
            unit_code="EX-102",
            name="Cat 6040 #2",
        )
        db.add_all([op1, op2, unit1, unit2])
        db.flush()

        a1 = ShiftAssignment(
            site_id=site_id,
            period_id=period1.period_id,
            equipment_unit_id=unit1.unit_id,
            personnel_id=op1.personnel_id,
            status="Manned",
            planned_productive_hours=11.0,
        )
        a2 = ShiftAssignment(
            site_id=site_id,
            period_id=period1.period_id,
            equipment_unit_id=unit2.unit_id,
            personnel_id=op2.personnel_id,
            status="Manned",
            planned_productive_hours=11.0,
        )
        db.add_all([a1, a2])
        db.commit()

        env_ids = {
            "site_id": site_id,
            "period_id": period1.period_id,
            "area_id": area.area_id,
            "stockpile_node_id": sp_node.node_id,
            "assignment1_id": a1.assignment_id,
            "op1_id": op1.personnel_id,
            "op2_id": op2.personnel_id,
        }
        db.close()

        yield client, headers, env_ids, TestingSessionLocal
    app.dependency_overrides.clear()
    engine.dispose()


def test_reconciliation_auto_deplete_actuals_and_stockpile_adjust(wave3_env):
    client, headers, ids, SessionLocal = wave3_env

    ver = client.post(
        "/schedule/versions",
        json={"site_id": ids["site_id"], "name": "Reconcile Plan"},
        headers=headers,
    ).json()
    opt = client.post(
        "/optimization/run-fast",
        json={"site_id": ids["site_id"], "schedule_version_id": ver["version_id"]},
        headers=headers,
    )
    assert opt.status_code == 200 and opt.json()["success"]

    # Survey dropped block top from 100m to 99.5m over 100x100m @ 1.45 t/m3 = 7,250 t depleted
    dep = client.post(
        "/reconciliation/survey-deplete",
        json={
            "site_id": ids["site_id"],
            "period_id": ids["period_id"],
            "survey_points": [[100.0, 100.0, 99.5], [150.0, 150.0, 99.5]],
            "density_t_m3": 1.45,
        },
        headers=headers,
    )
    assert dep.status_code == 200
    ddata = dep.json()
    assert ddata["blocks_depleted"] == 1
    assert ddata["total_depleted_tonnes"] == pytest.approx(7250.0, abs=1.0)

    # Remaining slice tonnes in DB reduced to 2,750 t
    db = SessionLocal()
    area_row = db.query(ActivityArea).filter(ActivityArea.area_id == ids["area_id"]).first()
    assert area_row.slice_states[0]["tonnes"] == pytest.approx(2750.0, abs=1.0)
    db.close()

    # Import weighbridge + plant feed CSV
    csv_body = (
        "record_date,source_type,area_or_node,tonnes,ash,cv\n"
        "2026-08-05,plant_feed,PitA-B100,6800,17.2,24.6\n"
    ).encode("utf-8")
    imp = client.post(
        f"/reconciliation/actuals-import?site_id={ids['site_id']}",
        files={"file": ("actuals.csv", io.BytesIO(csv_body), "text/csv")},
        headers=headers,
    )
    assert imp.status_code == 200
    assert imp.json()["records_imported"] == 1

    # Check F1 / F2 / F3 math
    kpis = client.get(
        f"/reconciliation/site/{ids['site_id']}/kpis?schedule_version_id={ver['version_id']}&save_snapshot=true",
        headers=headers,
    )
    assert kpis.status_code == 200
    k = kpis.json()
    assert k["f1_model_to_mine"] == pytest.approx(0.725, abs=0.01)
    assert k["f2_mine_to_plant"] == pytest.approx(6800.0 / 7250.0, abs=0.01)
    assert k["f3_model_to_plant"] == pytest.approx(k["f1_model_to_mine"] * k["f2_mine_to_plant"], abs=0.005)

    # Audited stockpile adjustment
    adj = client.post(
        "/reconciliation/stockpile-adjust",
        json={
            "node_id": ids["stockpile_node_id"],
            "surveyed_tonnes": 14500.0,
            "reason": "Drone photogrammetry survey",
            "adjusted_by": "mine_admin",
        },
        headers=headers,
    )
    assert adj.status_code == 200
    assert adj.json()["adjusted_tonnes"] == 14500.0


def test_shift_reassign_conflict_admin_rbac_and_executive_pack(wave3_env):
    client, headers, ids, _ = wave3_env

    # Double-booking op2 onto assignment1 (while op2 is on assignment2 in same period) -> 409
    bad = client.put(
        f"/shift-scheduling/assignments/{ids['assignment1_id']}/reassign",
        json={"personnel_id": ids["op2_id"]},
        headers=headers,
    )
    assert bad.status_code == 409

    # Create user + update role + read audit log + system health
    u_res = client.post(
        "/admin/users",
        json={"username": "geo_lead", "password": "StrongPassword!999", "role": "geologist"},
        headers=headers,
    )
    assert u_res.status_code == 200
    uid = u_res.json()["user_id"]
    assert u_res.json()["roles"] == ["geologist"]

    upd = client.put(f"/admin/users/{uid}/role", json={"role": "admin"}, headers=headers)
    assert upd.status_code == 200
    assert upd.json()["roles"] == ["admin"]

    logs = client.get("/admin/audit-logs?limit=20", headers=headers)
    assert logs.status_code == 200
    actions = {entry["action"] for entry in logs.json()}
    assert "USER_CREATED" in actions
    assert "USER_ROLE_UPDATED" in actions

    health = client.get("/admin/system-health", headers=headers)
    assert health.status_code == 200
    assert health.json()["counts"]["sites"] >= 1

    # Executive pack in json, html, csv
    for fmt in ("json", "html", "csv"):
        ep = client.get(f"/reporting/site/{ids['site_id']}/executive-pack?format={fmt}", headers=headers)
        assert ep.status_code == 200
        if fmt == "json":
            assert ep.json()["site"]["name"] == "Optimum Wave 3"
        elif fmt == "html":
            assert "Executive Mine Planning Pack" in ep.text
        else:
            assert "Section,Metric,Value" in ep.text
