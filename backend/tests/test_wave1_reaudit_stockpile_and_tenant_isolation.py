"""
Wave 1 Re-Audit Remediation Verification Suite (Issues #135 & #141 -> v2.7.0).

Covers:
- C-01: Stockpile state / capacity endpoints (no NameError on GET).
- #9:   Positive quantity checks & node.capacity_tonnes / target_tonnes fallbacks.
- #10:  Reclaim-aware closing quality arithmetic oracles (FIFO / LIFO / BlendedProportional).
- #11:  Tracked-parcel reclaim shortfall raises ValueError / HTTP 422 without partial mutation.
- #12:  Staged stockpile switching_rule enforcement (manual, period_end, quality_met, unknown).
- C-02.1: Two-site tenant isolation on direct ID endpoints across all Wave 1 routers.
- C-02.2: Two-site tenant isolation on all 4 multipart upload endpoints (plus Site A upload integrity).
- C-02.3: Two-site tenant isolation on nested & array JSON IDs (surface_ids, pit/design, wash_table_id).
- C-02.4: Two-site tenant isolation on all optional site_id list endpoints (zero Site B leakage).
- OpenAPI *_id path-parameter coverage guard for security.py.
- Issue #141 regressions: file_format_router.read_upload_bounded and report_generator_service.Task.
"""

from datetime import datetime, timedelta, timezone
import io
import json
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_demand import CustomerOrder, DemandSchedule
from app.domain.models_flow import (
    ArcQualityObjective,
    FlowArc,
    FlowNetwork,
    FlowNode,
    StockpileConfig,
)
from app.domain.models_parcel import Parcel
from app.domain.models_planning_horizon import HorizonTarget, PlanningHorizon
from app.domain.models_precedence import PrecedenceRule
from app.domain.models_resource import MaterialType, QualityField, Resource
from app.domain.models_schedule_results import FlowResult, InventoryBalance
from app.domain.models_scheduling import ScheduleVersion
from app.domain.models_shift_scheduling import (
    Crew,
    EquipmentUnit,
    FatigueRuleSet,
    LeaveAndMaintenanceWindow,
    Personnel,
    Qualification,
    RosterTemplate,
    ShiftAssignment,
)
from app.domain.models_staged_stockpile import BuildSpec, StagedPileState, StagedStockpileConfig
from app.domain.models_surface import CADAnnotation, Surface
from app.domain.models_surface_history import SurfaceComparison, SurfaceVersion
from app.domain.models_wash_table import WashTable
from app.main import app
from app.services.auth_service import AuthService
from app.services.security import _SUPPORTED_TENANT_ID_KEYS
from app.services.staged_stockpile_service import StagedStockpileService
from app.services.stockpile_service import StockpileService


@pytest.fixture
def wave1_env():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def _override_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db

    db = TestingSession()
    now = datetime.now(timezone.utc)

    # Roles
    admin_role = Role(name="admin", permissions=["ALL"])
    planner_role = Role(name="planner", permissions=["SITE_READ", "SCHEDULE_EDIT", "FLOW_EDIT", "GEOLOGY_EDIT", "SHIFT_EDIT"])
    db.add_all([admin_role, planner_role])
    db.flush()

    # Two isolated sites
    site_a = Site(site_id="site-a", name="Site A Colliery")
    site_b = Site(site_id="site-b", name="Site B Colliery")
    db.add_all([site_a, site_b])
    db.flush()

    # User scoped strictly to Site A
    user_a = User(
        user_id="user-a",
        username="planner_a",
        password_hash=AuthService.get_password_hash("PassA!123456"),
        is_active=True,
    )
    user_a.roles.append(planner_role)
    db.add(user_a)
    db.flush()
    db.add(UserSiteAccess(user_id=user_a.user_id, site_id=site_a.site_id, access_level="planner"))

    # Seed mirrored entities in Site A and Site B
    data = {}
    for tag, site in (("a", site_a), ("b", site_b)):
        sid = site.site_id
        cal = Calendar(calendar_id=f"cal-{tag}", site_id=sid, name=f"Cal {tag}", period_granularity_type="Month")
        p1 = Period(
            period_id=f"per-{tag}-1",
            calendar_id=cal.calendar_id,
            name=f"P1-{tag}",
            start_datetime=now,
            end_datetime=now + timedelta(days=30),
            duration_hours=720.0,
            sequence=1,
        )
        p2 = Period(
            period_id=f"per-{tag}-2",
            calendar_id=cal.calendar_id,
            name=f"P2-{tag}",
            start_datetime=now + timedelta(days=30),
            end_datetime=now + timedelta(days=60),
            duration_hours=720.0,
            sequence=2,
        )
        sv = ScheduleVersion(version_id=f"sched-{tag}", site_id=sid, name=f"Sched {tag}", status="Draft")
        res = Resource(resource_id=f"res-{tag}", site_id=sid, name=f"Excavator {tag}", resource_type="Excavator", base_rate=500.0)
        qf = QualityField(quality_field_id=f"qf-{tag}", site_id=sid, name=f"Ash_{tag}", units="%", basis="ADB", aggregation_rule="WeightedAverage")
        wt = WashTable(wash_table_id=f"wt-{tag}", site_id=sid, name=f"WT {tag}")

        net = FlowNetwork(network_id=f"net-{tag}", site_id=sid, name=f"Net {tag}")
        src = FlowNode(node_id=f"src-{tag}", network_id=net.network_id, node_type="Source", name=f"Source {tag}")
        sp = FlowNode(node_id=f"sp-{tag}", network_id=net.network_id, node_type="Stockpile", name=f"SP {tag}", capacity_tonnes=150.0)
        wp = FlowNode(node_id=f"wp-{tag}", network_id=net.network_id, node_type="WashPlant", name=f"WP {tag}")
        staged = FlowNode(node_id=f"stg-{tag}", network_id=net.network_id, node_type="StagedStockpile", name=f"Staged {tag}")
        arc = FlowArc(arc_id=f"arc-{tag}", network_id=net.network_id, from_node_id=src.node_id, to_node_id=sp.node_id)
        obj = ArcQualityObjective(objective_id=f"obj-{tag}", arc_id=arc.arc_id, quality_field_id=qf.quality_field_id, objective_type="Max", max_value=25.0)

        sp_cfg = StockpileConfig(
            config_id=f"spcfg-{tag}",
            node_id=sp.node_id,
            inventory_method="Aggregate",
            reclaim_method="FIFO",
            max_capacity_tonnes=None,  # Exercises node.capacity_tonnes fallback (#9)
            current_inventory_tonnes=0.0,
            current_grade_vector={},
        )
        stg_cfg = StagedStockpileConfig(
            config_id=f"stgcfg-{tag}",
            node_id=staged.node_id,
            number_of_piles=2,
            state_machine_enabled=True,
            default_pile_capacity_tonnes=None,  # Exercises target_tonnes fallback (#9)
        )

        surf = Surface(
            surface_id=f"surf-{tag}",
            site_id=sid,
            name=f"Terrain {tag}",
            surface_type="terrain",
            vertex_data=[[0, 0, 100], [100, 0, 100], [0, 100, 100]],
            triangle_data=[[0, 1, 2]],
            vertex_count=3,
            triangle_count=1,
        )
        sver1 = SurfaceVersion(version_id=f"sver-{tag}-1", surface_id=surf.surface_id, version_number=1, version_name=f"v1-{tag}", version_date=now)
        sver2 = SurfaceVersion(version_id=f"sver-{tag}-2", surface_id=surf.surface_id, version_number=2, version_name=f"v2-{tag}", version_date=now)
        scomp = SurfaceComparison(
            comparison_id=f"scomp-{tag}",
            base_version_id=sver1.version_id,
            compare_version_id=sver2.version_id,
            comparison_name=f"Comp {tag}",
        )
        ann = CADAnnotation(annotation_id=f"ann-{tag}", site_id=sid, text=f"Note {tag}", x=0, y=0, z=0)

        hor = PlanningHorizon(horizon_id=f"hor-{tag}", site_id=sid, name=f"H {tag}", granularity="Month", start_date=now, end_date=now + timedelta(days=90))
        ht = HorizonTarget(target_id=f"ht-{tag}", horizon_id=hor.horizon_id, period_label="M1", sequence=1, target_total_tonnes=1000.0)
        dem = DemandSchedule(demand_id=f"dem-{tag}", site_id=sid, product_id=f"prod-{tag}", product_name=f"Export {tag}", target_tonnes=500.0)
        ord_ = CustomerOrder(order_id=f"ord-{tag}", site_id=sid, customer_name=f"Cust {tag}", product_id=f"prod-{tag}", product_name=f"Export {tag}", order_tonnes=300.0, due_date=now + timedelta(days=30))
        rule = PrecedenceRule(rule_id=f"rule-{tag}", site_id=sid, rule_type="activity", name=f"Rule {tag}")

        tpl = RosterTemplate(template_id=f"tpl-{tag}", site_id=sid, name=f"Tpl {tag}", cycle_length_days=2, pattern_json=["Day", "Off"])
        fr = FatigueRuleSet(rule_set_id=f"fr-{tag}", site_id=sid, name=f"FR {tag}")
        qual = Qualification(qualification_id=f"qual-{tag}", site_id=sid, code=f"Q-{tag.upper()}", name=f"Qual {tag}")
        crew = Crew(crew_id=f"crew-{tag}", site_id=sid, name=f"Crew {tag}", roster_template_id=tpl.template_id)
        person = Personnel(personnel_id=f"per-emp-{tag}", site_id=sid, employee_code=f"E-{tag}", full_name=f"Emp {tag}", crew_id=crew.crew_id)
        unit = EquipmentUnit(unit_id=f"unit-{tag}", site_id=sid, resource_id=res.resource_id, unit_code=f"U-{tag}", name=f"Unit {tag}")
        win = LeaveAndMaintenanceWindow(window_id=f"win-{tag}", site_id=sid, target_type="personnel", target_id=person.personnel_id, start_datetime=now, end_datetime=now + timedelta(days=1))
        asn = ShiftAssignment(assignment_id=f"asn-{tag}", site_id=sid, period_id=p1.period_id, crew_id=crew.crew_id, equipment_unit_id=unit.unit_id, personnel_id=person.personnel_id)

        db.add_all([
            cal, p1, p2, sv, res, qf, wt,
            net, src, sp, wp, staged, arc, obj, sp_cfg, stg_cfg,
            surf, sver1, sver2, scomp, ann,
            hor, ht, dem, ord_, rule,
            tpl, fr, qual, crew, person, unit, win, asn,
        ])
        db.flush()
        data[tag] = {"site_id": sid}

    # Add BuildSpecs for staged stockpiles
    for tag in ("a", "b"):
        db.add(BuildSpec(
            spec_id=f"bspec-{tag}",
            staged_config_id=f"stgcfg-{tag}",
            build_name=f"Build {tag}",
            sequence=1,
            target_tonnes=100.0,
            switching_rule="manual",
            status="Active",
        ))
    db.commit()
    db.close()

    with TestClient(app) as client:
        r = client.post("/auth/token", data={"username": "planner_a", "password": "PassA!123456"})
        assert r.status_code == 200, r.text
        headers_a = {"Authorization": f"Bearer {r.json()['access_token']}"}
        yield client, TestingSession, headers_a

    app.dependency_overrides.clear()
    engine.dispose()


# =============================================================================
# Stockpile Fixes (C-01, #9, #10, #11, #12)
# =============================================================================

def test_c01_stockpile_state_and_capacity_endpoints(wave1_env):
    client, TestingSession, headers_a = wave1_env
    # Empty stockpile
    r = client.get("/stockpiles/sp-a", headers=headers_a)
    assert r.status_code == 200, r.text
    assert r.json()["current_tonnage"] == 0.0
    assert r.json()["capacity_tonnes"] == 150.0

    rc = client.get("/stockpiles/sp-a/capacity?additional=50", headers=headers_a)
    assert rc.status_code == 200, rc.text
    assert rc.json()["can_accept"] is True

    # Aggregate dump + read + reclaim
    rd = client.post(
        "/stockpiles/sp-a/dump",
        json={"quantity": 100.0, "quality": {"Ash": 18.0}},
        headers=headers_a,
    )
    assert rd.status_code == 200, rd.text
    assert client.get("/stockpiles/sp-a", headers=headers_a).json()["current_tonnage"] == pytest.approx(100.0)

    # Non-positive reclaim -> 422 (never 500)
    assert client.post("/stockpiles/sp-a/reclaim", json={"quantity": 0}, headers=headers_a).status_code == 422
    assert client.post("/stockpiles/sp-a/reclaim", json={"quantity": -5}, headers=headers_a).status_code == 422

    # Full deplete -> GET still 200
    rr = client.post("/stockpiles/sp-a/reclaim", json={"quantity": 100.0}, headers=headers_a)
    assert rr.status_code == 200, rr.text
    assert client.get("/stockpiles/sp-a", headers=headers_a).json()["current_tonnage"] == pytest.approx(0.0)

    # #9: node.capacity_tonnes (150t) enforced when config.max_capacity_tonnes is None
    rd_over = client.post(
        "/stockpiles/sp-a/dump",
        json={"quantity": 200.0, "quality": {"Ash": 15.0}},
        headers=headers_a,
    )
    assert rd_over.status_code == 400
    assert "capacity" in rd_over.json()["detail"].lower()


@pytest.mark.parametrize("method", ["FIFO", "LIFO", "BlendedProportional"])
def test_issue_11_parcel_reclaim_shortfall_raises_without_mutation(wave1_env, method):
    _, TestingSession, _ = wave1_env
    db = TestingSession()
    try:
        mt = MaterialType(material_type_id=f"mt-a-{method}", site_id="site-a", name=f"ROM Coal {method}", category="Ore")
        cfg = db.query(StockpileConfig).filter_by(node_id="sp-a").first()
        cfg.inventory_method = "ParcelTracked"
        cfg.reclaim_method = method
        cfg.current_inventory_tonnes = 100.0
        cfg.current_grade_vector = {"Ash": 15.0}
        db.add(mt)
        db.flush()
        parcel = Parcel(
            parcel_id=str(uuid.uuid4()),
            site_id="site-a",
            source_reference="stockpile:sp-a",
            material_type_id=mt.material_type_id,
            quantity_tonnes=40.0,  # Shortfall of 60t vs aggregate 100t
            quality_vector={"Ash": 15.0},
            status="Available",
        )
        cfg.parcel_ids = [parcel.parcel_id]
        db.add(parcel)
        db.commit()

        svc = StockpileService(db)
        with pytest.raises(ValueError, match="shortfall"):
            svc.reclaim_material("sp-a", 80.0, reclaim_method=method)

        db.expire_all()
        assert db.query(Parcel).filter_by(parcel_id=parcel.parcel_id).first().quantity_tonnes == pytest.approx(40.0)
        assert db.query(StockpileConfig).filter_by(node_id="sp-a").first().current_inventory_tonnes == pytest.approx(100.0)
    finally:
        db.close()


@pytest.mark.parametrize(
    "method,expected_ash",
    [
        ("FIFO", 10.0),               # 100t@20 reclaimed first -> 100t@10 remains
        ("LIFO", 20.0),               # 100t@10 reclaimed first -> 100t@20 remains
        ("BlendedProportional", 15.0),
    ],
)
def test_issue_10_period_balance_reclaim_aware_closing_quality(wave1_env, method, expected_ash):
    _, TestingSession, _ = wave1_env
    db = TestingSession()
    try:
        cfg = db.query(StockpileConfig).filter_by(node_id="sp-a").first()
        cfg.reclaim_method = method
        db.add(InventoryBalance(
            balance_id=str(uuid.uuid4()),
            schedule_version_id="sched-a",
            node_id="sp-a",
            period_id="per-a-1",
            opening_tonnes=0.0,
            additions_tonnes=100.0,
            reclaim_tonnes=0.0,
            closing_tonnes=100.0,
            closing_quality_vector={"Ash": 20.0},
        ))
        db.add(FlowResult(
            flow_result_id=str(uuid.uuid4()),
            schedule_version_id="sched-a",
            period_id="per-a-2",
            from_node_id="src-a",
            to_node_id="sp-a",
            tonnes=100.0,
            quality_vector={"Ash": 10.0},
        ))
        db.add(FlowResult(
            flow_result_id=str(uuid.uuid4()),
            schedule_version_id="sched-a",
            period_id="per-a-2",
            from_node_id="sp-a",
            to_node_id="wp-a",
            tonnes=100.0,
            quality_vector={"Ash": 0.0},
        ))
        db.commit()

        bal = StockpileService(db).calculate_period_balance("sched-a", "per-a-2", "sp-a")
        assert bal.opening_tonnes == pytest.approx(100.0)
        assert bal.additions_tonnes == pytest.approx(100.0)
        assert bal.reclaim_tonnes == pytest.approx(100.0)
        assert bal.closing_tonnes == pytest.approx(100.0)
        assert bal.closing_quality["Ash"] == pytest.approx(expected_ash, abs=1e-4)
    finally:
        db.close()


def test_issue_12_staged_stockpile_switching_rules_and_capacity_fallback(wave1_env):
    _, TestingSession, _ = wave1_env
    db = TestingSession()
    try:
        svc = StagedStockpileService(db)
        stg_cfg = db.query(StagedStockpileConfig).filter_by(node_id="stg-a").first()
        svc.initialize_pile_states(stg_cfg.config_id, 2)

        ps = db.query(StagedPileState).filter_by(staged_config_id=stg_cfg.config_id, pile_index=0).first()
        ps.state = "Building"
        ps.current_build_spec_id = "bspec-a"
        ps.current_tonnes = 0.0
        spec = db.query(BuildSpec).filter_by(spec_id="bspec-a").first()
        spec.switching_rule = "manual"
        spec.target_tonnes = 100.0
        spec.max_capacity_tonnes = None
        db.commit()

        # 1) manual stays Building even when target reached; capacity falls back to target_tonnes (100t)
        res_over = svc.accept_material("stg-a", 120.0, {"Ash": 12.0})
        assert not res_over.accepted  # Enforces target_tonnes fallback capacity!

        res_ok = svc.accept_material("stg-a", 100.0, {"Ash": 12.0})
        assert res_ok.accepted
        assert "manual" in res_ok.reason.lower()
        assert spec.status == "Active"
        assert ps.state == "Building"

        # 2) period_end stays open until planned_end_period_id
        spec.switching_rule = "period_end"
        spec.planned_end_period_id = "per-a-2"
        ps.current_tonnes = 90.0
        ps.state = "Building"
        db.commit()

        r_early = svc.accept_material("stg-a", 10.0, {"Ash": 12.0}, period_id="per-a-1")
        assert r_early.accepted and "end period" in r_early.reason.lower()
        assert spec.status == "Active"

        ps.current_tonnes = 99.0
        ps.state = "Building"
        db.commit()
        r_end = svc.accept_material("stg-a", 1.0, {"Ash": 12.0}, period_id="per-a-2")
        assert r_end.accepted
        assert spec.status == "Complete"
        assert ps.state == "Full"

        # 3) quality_met stays open when off-spec, transitions when on-spec
        spec.status = "Active"
        spec.switching_rule = "quality_met"
        spec.quality_targets = [{"field": "Ash", "type": "Max", "value": 14.0}]
        ps.state = "Building"
        ps.current_build_spec_id = "bspec-a"
        ps.current_tonnes = 90.0
        ps.current_quality_vector = {"Ash": 22.0}
        db.commit()
        r_off = svc.accept_material("stg-a", 10.0, {"Ash": 22.0})
        assert r_off.accepted and "quality" in r_off.reason.lower()
        assert spec.status == "Active"
        assert ps.state == "Building"

        ps.state = "Building"
        ps.current_tonnes = 90.0
        ps.current_quality_vector = {"Ash": 10.0}
        db.commit()
        r_on = svc.accept_material("stg-a", 10.0, {"Ash": 10.0})
        assert r_on.accepted
        assert spec.status == "Complete"
        assert ps.state == "Full"

        # 4) default tonnage_reached transitions to Full & Complete when target reached
        spec.status = "Active"
        spec.switching_rule = "tonnage_reached"
        spec.quality_targets = None
        ps.state = "Building"
        ps.current_build_spec_id = "bspec-a"
        ps.current_tonnes = 99.0
        db.commit()
        r_tr = svc.accept_material("stg-a", 1.0, {"Ash": 12.0})
        assert r_tr.accepted
        assert spec.status == "Complete"
        assert ps.state == "Full"

        # 5) unknown switching_rule stays open
        spec.status = "Active"
        spec.switching_rule = "future_custom_rule"
        spec.quality_targets = None
        ps.state = "Building"
        ps.current_build_spec_id = "bspec-a"
        ps.current_tonnes = 99.0
        db.commit()
        r_unk = svc.accept_material("stg-a", 1.0, {"Ash": 12.0})
        assert "unsupported" in r_unk.reason.lower()
        assert spec.status == "Active"
        assert ps.state == "Building"
    finally:
        db.close()


# =============================================================================
# Two-Site Tenant Isolation Matrix (C-02.1 – C-02.4)
# =============================================================================

@pytest.mark.parametrize(
    "method,url,payload",
    [
        ("GET", "/annotations/ann-b", None),
        ("PUT", "/annotations/ann-b", {"text": "hack"}),
        ("DELETE", "/annotations/ann-b", None),
        ("GET", "/annotations/entity/surface/surf-b", None),
        ("GET", "/planning-horizons/hor-b", None),
        ("DELETE", "/planning-horizons/hor-b", None),
        ("PUT", "/planning-horizons/targets/ht-b", {"target_total_tonnes": 1}),
        ("PUT", "/demand/schedule/dem-b", {"target_tonnes": 1}),
        ("DELETE", "/demand/schedule/dem-b", None),
        ("PUT", "/demand/orders/ord-b", {"order_tonnes": 1}),
        ("DELETE", "/demand/orders/ord-b", None),
        ("DELETE", "/precedence/rules/rule-b", None),
        ("DELETE", "/flow/objectives/obj-b", None),
        ("DELETE", "/staged-stockpiles/stg-b/build-specs/bspec-b", None),
        ("GET", "/surfaces/versions/sver-b-1", None),
        ("GET", "/surfaces/comparisons/scomp-b", None),
        ("GET", "/quality/fields/qf-b", None),
        ("DELETE", "/quality/fields/qf-b", None),
        ("GET", "/wash-plants/tables/wt-b", None),
        ("DELETE", "/wash-plants/tables/wt-b", None),
        ("PUT", "/shift-scheduling/assignments/asn-b/reassign", {"personnel_id": "per-emp-b"}),
    ],
)
def test_c02_1_direct_id_endpoints_block_cross_site(wave1_env, method, url, payload):
    client, _, headers_a = wave1_env
    fn = getattr(client, method.lower())
    r = fn(url, json=payload, headers=headers_a) if payload is not None else fn(url, headers=headers_a)
    assert r.status_code == 403, f"{method} {url} -> {r.status_code}: {r.text}"


def test_c02_2_multipart_endpoints_block_site_b_and_preserve_site_a_upload(wave1_env):
    client, _, headers_a = wave1_env
    csv_collar = b"hole_id,easting,northing,elevation,total_depth\nBH-T1,100,200,1500,50\n"
    xyz_surface = b"x,y,z\n0,0,100\n10,0,101\n0,10,102\n10,10,101\n"

    assert client.post(
        "/boreholes/import",
        data={"site_id": "site-b"},
        files={"collar_file": ("c.csv", io.BytesIO(csv_collar), "text/csv")},
        headers=headers_a,
    ).status_code == 403

    assert client.post(
        "/strings/import/file",
        data={"site_id": "site-b"},
        files={"file": ("s.str", io.BytesIO(b"1,0,0,0\n0,0,0,0\n"), "text/plain")},
        headers=headers_a,
    ).status_code == 403

    assert client.post(
        "/raster/upload",
        data={"site_id": "site-b"},
        files={"file": ("r.png", io.BytesIO(b"\x89PNG\r\n\x1a\n"), "image/png")},
        headers=headers_a,
    ).status_code == 403

    assert client.post(
        "/surfaces/import/file",
        data={"site_id": "site-b"},
        files={"file": ("s.csv", io.BytesIO(xyz_surface), "text/csv")},
        headers=headers_a,
    ).status_code == 403

    # Verify Starlette request.form() caching does NOT empty uploaded file bytes for authorized Site A!
    ok_surf = client.post(
        "/surfaces/import/file",
        data={"site_id": "site-a", "name": "UploadOK"},
        files={"file": ("ok.csv", io.BytesIO(xyz_surface), "text/csv")},
        headers=headers_a,
    )
    assert ok_surf.status_code == 200, ok_surf.text
    assert ok_surf.json()["vertex_count"] >= 3


def test_c02_3_nested_and_array_json_ids_block_cross_site(wave1_env):
    client, _, headers_a = wave1_env

    # Pit design referencing Site B surfaces while claiming site_id=site-a
    assert client.post(
        "/design/cut-fill-volume",
        json={"site_id": "site-a", "base_surface_id": "surf-b", "design_surface_id": "surf-a"},
        headers=headers_a,
    ).status_code == 403

    assert client.post(
        "/design/carve-pit",
        json={"site_id": "site-a", "base_surface_id": "surf-a", "pit_surface_id": "surf-b"},
        headers=headers_a,
    ).status_code == 403

    assert client.post(
        "/design/project-pit",
        json={
            "site_id": "site-a",
            "base_vertices": [[0, 0, 100], [50, 0, 100], [50, 50, 100]],
            "clip_to_surface_id": "surf-b",
        },
        headers=headers_a,
    ).status_code == 403

    # Array surface_ids containing Site B
    assert client.post(
        "/surface-tools/merge",
        json={"surface_ids": ["surf-a", "surf-b"], "output_name": "BadMerge"},
        headers=headers_a,
    ).status_code == 403

    # Wash table cross-site in generic & node CHPP circuit simulation
    assert client.post(
        "/flow/wash-plants/simulate-circuit",
        json={"feed_tonnes": 1000, "wash_table_id": "wt-b"},
        headers=headers_a,
    ).status_code == 403

    assert client.post(
        "/flow/wash-plants/wp-a/simulate-circuit",
        json={"feed_tonnes": 1000, "wash_table_id": "wt-b"},
        headers=headers_a,
    ).status_code == 403


@pytest.mark.parametrize(
    "url,marker_b",
    [
        ("/quality/fields", "qf-b"),
        ("/resources", "res-b"),
        ("/resources/maintenance", "res-b"),
        ("/config/resources/maintenance", "res-b"),
        ("/schedule/versions", "sched-b"),
        ("/stockpiles", "sp-b"),
        ("/wash-plants/nodes", "wp-b"),
        ("/shift-scheduling/roster-templates", "tpl-b"),
        ("/shift-scheduling/fatigue-rules", "fr-b"),
        ("/shift-scheduling/qualifications", "qual-b"),
        ("/shift-scheduling/crews", "crew-b"),
        ("/shift-scheduling/personnel", "per-emp-b"),
        ("/shift-scheduling/equipment-units", "unit-b"),
        ("/shift-scheduling/windows", "win-b"),
    ],
)
def test_c02_4_optional_site_list_endpoints_never_leak_site_b(wave1_env, url, marker_b):
    client, _, headers_a = wave1_env
    r = client.get(url, headers=headers_a)
    assert r.status_code == 200, f"GET {url} -> {r.status_code}: {r.text}"
    assert marker_b not in json.dumps(r.json()), f"Site B marker '{marker_b}' leaked from {url}!"

    r_denied = client.get(f"{url}?site_id=site-b", headers=headers_a)
    assert r_denied.status_code == 403, f"GET {url}?site_id=site-b -> {r_denied.status_code}"


def test_openapi_id_path_params_are_covered_by_security_guard():
    """Guardrail: every *_id path parameter in protected routes must be mapped in security.py."""
    allowlist = {"user_id", "session_id"}
    missing = set()
    for path, methods in app.openapi()["paths"].items():
        if path.startswith(("/auth", "/health", "/admin")):
            continue
        for op in methods.values():
            if not isinstance(op, dict):
                continue
            for p in op.get("parameters", []):
                if p.get("in") == "path":
                    name = p["name"]
                    if name.endswith("_id") and name not in allowlist and name not in _SUPPORTED_TENANT_ID_KEYS:
                        missing.add(f"{name} ({path})")
    assert not missing, f"Unmapped tenant path params in security.py: {sorted(missing)}"


def test_issue_141_regressions():
    from app.routers import file_format_router
    from app.services import report_generator_service
    import inspect

    assert callable(file_format_router.read_upload_bounded)
    src = inspect.getsource(report_generator_service)
    assert "ScheduledTask" not in src
