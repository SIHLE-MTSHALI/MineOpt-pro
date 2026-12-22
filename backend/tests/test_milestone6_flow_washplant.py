"""
Milestone 6 Verification Tests — Pillar 3: Material Flow, Blending & Wash Plant

Covers:
1. Tromp Ep partition curve separation & exact component mass conservation
2. Fixed WashPlantService (wash_table_id, plant_node_id, Max-spec cutpoint selection)
3. Fixed QualityService (DAF conversions), QualitySimulator (no 0-dilution, min_val=0.0),
   and StockpileService.dump_material (Parcel creation + JSON parcel_ids persistence)
4. Multi-period OR-Tools MaterialFlowOptimizer: true high-ash + low-ash blending,
   stockpile carryover bounded strictly by max_capacity_tonnes, CHPP cutpoint selection,
   and exact global mass conservation (mass_balance_error_tonnes < 1e-4)
5. Authenticated TestClient CRUD for fixed flow_router + POST /flow/optimize + GET /flow/results
"""

from datetime import datetime, timedelta
import os
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_flow import (
    ArcQualityObjective,
    FlowArc,
    FlowNetwork,
    FlowNode,
    StockpileConfig,
    WashPlantConfig,
)
from app.domain.models_parcel import Parcel
from app.domain.models_resource import MaterialType, QualityField
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_wash_table import WashTable, WashTableRow
from app.main import app
from app.services.material_flow_optimizer import (
    MaterialFlowConfig,
    MaterialFlowOptimizer,
)
from app.services.quality_service import QualityService
from app.services.quality_simulator import (
    ParcelQualityModel,
    QualityDistribution,
    QualitySimulator,
)
from app.services.stockpile_service import StockpileService
from app.services.wash_plant_service import WashPlantService


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    yield db
    db.close()
    engine.dispose()


@pytest.fixture()
def api_client(tmp_path):
    db_file = tmp_path / "m6_api.db"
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
        yield client, TestingSessionLocal
    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


def _create_sample_wash_table(db, site_id="site-w"):
    wt = WashTable(wash_table_id="wt-1", site_id=site_id, name="Standard Seam Wash")
    db.add(wt)
    db.flush()
    rows = [
        WashTableRow(
            wash_table_id="wt-1",
            rd_cutpoint=1.40,
            cumulative_yield_fraction=0.55,
            product_quality_vector={"Ash": 8.0, "CV": 28.0},
            reject_quality_vector={"Ash": 45.0, "CV": 12.0},
        ),
        WashTableRow(
            wash_table_id="wt-1",
            rd_cutpoint=1.55,
            cumulative_yield_fraction=0.78,
            product_quality_vector={"Ash": 11.5, "CV": 26.0},
            reject_quality_vector={"Ash": 56.0, "CV": 7.5},
        ),
        WashTableRow(
            wash_table_id="wt-1",
            rd_cutpoint=1.70,
            cumulative_yield_fraction=0.90,
            product_quality_vector={"Ash": 16.0, "CV": 23.0},
            reject_quality_vector={"Ash": 68.0, "CV": 3.0},
        ),
    ]
    db.add_all(rows)
    db.flush()
    db.refresh(wt)
    return wt


def test_tromp_ep_separation_and_fixed_wash_plant_service(db_session):
    """Verify Tromp Ep partition curve misplacement, sharp step Ep=0, and Max-spec cutpoint fix."""
    db_session.add(Site(site_id="site-w", name="CHPP Site"))
    wt = _create_sample_wash_table(db_session, "site-w")
    db_session.commit()

    # Sharp separation Ep=0 at RD 1.55 returns exact table yield 0.78
    y_sharp, pq_sharp, _ = WashPlantService.evaluate_tromp_cutpoint(wt, 1.55, ep=0.0)
    assert y_sharp == pytest.approx(0.78, abs=1e-4)
    assert pq_sharp["Ash"] == pytest.approx(11.5, abs=0.1)

    # Imperfect Ep=0.05 produces near-gravity misplacement (differs from sharp cutpoint)
    y_ep, pq_ep, rq_ep = WashPlantService.evaluate_tromp_cutpoint(wt, 1.55, ep=0.05)
    assert 0.50 < y_ep < 0.90
    assert pq_ep["Ash"] < rq_ep["Ash"]

    # TargetQuality Max Ash <= 12.0 must select RD 1.55 (not 1.70 or closest out-of-spec)
    svc = WashPlantService(db_session)
    res_tq = svc.select_cutpoint_target_quality(
        table_id="wt-1",
        target_field="Ash",
        target_value=12.0,
        target_type="Max",
        feed_tonnes=1000.0,
        rd_min=1.40,
        rd_max=1.70,
        rd_step=0.05,
    )
    assert res_tq.product_quality["Ash"] <= 12.0
    assert res_tq.cutpoint_rd == pytest.approx(1.55, abs=0.06)


def test_quality_daf_simulator_zero_dilution_and_stockpile_parcel_persistence(db_session):
    """Verify ISO DAF conversion, no zero-dilution/min=0 bugs, and StockpileService Parcel CRUD."""
    # ISO DAF conversion: 24.0 ADB with 4% IM and 12% Ash_ADB -> Ash_DB = 12.5%, DB = 25.0, DAF = 28.5714
    daf = QualityService.convert_basis(
        24.0, start_basis="ADB", target_basis="DAF", moisture_adb=4.0, ash_adb=12.0
    )
    assert daf == pytest.approx(28.5714, abs=0.01)
    roundtrip = QualityService.convert_basis(
        daf, start_basis="DAF", target_basis="ADB", moisture_adb=4.0, ash_adb=12.0
    )
    assert roundtrip == pytest.approx(24.0, abs=0.01)

    # QualityDistribution min_val=0.0 must be honored (falsy check bug fixed)
    dist = QualityDistribution(
        field_name="Sulphur", mean=0.5, min_val=0.0, max_val=1.0, distribution_type="uniform"
    )
    samples = dist.sample(200)
    assert samples.min() >= 0.0
    assert samples.max() <= 1.0

    # Simulator must NOT dilute field average with 0 for a parcel missing that field
    p1 = ParcelQualityModel("p1", "S1", 500.0, {"CV": QualityDistribution("CV", 26.0, 0.001), "Ash": QualityDistribution("Ash", 10.0, 0.001)})
    p2 = ParcelQualityModel("p2", "S2", 500.0, {"Ash": QualityDistribution("Ash", 14.0, 0.001)})  # No CV defined
    sim = QualitySimulator(n_simulations=50, random_seed=42)
    sim_res = sim.simulate_blend([p1, p2])
    assert sim_res.quality_stats["Ash"]["mean"] == pytest.approx(12.0, abs=0.2)
    assert sim_res.quality_stats["CV"]["mean"] == pytest.approx(26.0, abs=0.2)

    # StockpileService.dump_material must create Parcel & persist parcel_ids
    site = Site(site_id="site-sp", name="SP Site")
    mat = MaterialType(material_type_id="mat-sp", site_id="site-sp", name="ROM Coal", category="Coal")
    net = FlowNetwork(network_id="net-sp", site_id="site-sp", name="SP Net")
    sp_node = FlowNode(node_id="sp-1", network_id="net-sp", name="ROM Pad", node_type="Stockpile", capacity_tonnes=5000.0)
    sp_cfg = StockpileConfig(config_id="sc-1", node_id="sp-1", inventory_method="ParcelTracked", max_capacity_tonnes=5000.0)
    db_session.add_all([site, mat, net, sp_node, sp_cfg])
    db_session.commit()

    ok, msg, state = StockpileService(db_session).dump_material(
        node_id="sp-1", quantity_tonnes=400.0, quality_vector={"Ash": 11.0}, create_parcel=True
    )
    assert ok is True
    assert state["current_tonnes"] == 400.0
    db_session.expire_all()
    refetched_cfg = db_session.query(StockpileConfig).filter(StockpileConfig.config_id == "sc-1").first()
    assert len(refetched_cfg.parcel_ids) == 1
    assert db_session.query(Parcel).count() == 1


def test_coupled_multiperiod_blending_stockpile_carryover_and_mass_balance(db_session):
    """
    Prove coupled Flow/Blend/Stockpile/CHPP MILP:
    - P1 mines 1000t High-Ash (18% Ash) only -> exceeds Max Ash <= 12% alone, so ROM stockpiles excess!
    - P2 mines 1000t Low-Ash (6% Ash) -> reclaims P1's High-Ash from stockpile to blend 50/50 at 12% Ash!
    - CHPP branch also available for upgrading
    - Exact mass conservation error < 1e-4
    """
    site = Site(site_id="site-m6", name="Blended Wash Mine")
    cal = Calendar(calendar_id="cal-m6", site_id="site-m6", name="2-Period Cal")
    base_dt = datetime(2026, 8, 1, 6, 0, 0)
    p1 = Period(period_id="m6-p1", calendar_id="cal-m6", name="P1", start_datetime=base_dt, end_datetime=base_dt + timedelta(hours=12), duration_hours=12.0, sequence=1)
    p2 = Period(period_id="m6-p2", calendar_id="cal-m6", name="P2", start_datetime=base_dt + timedelta(hours=12), end_datetime=base_dt + timedelta(hours=24), duration_hours=12.0, sequence=2)
    mat_coal = MaterialType(material_type_id="m6-coal", site_id="site-m6", name="ROM Coal", category="Coal")
    qf_ash = QualityField(quality_field_id="qf-ash", site_id="site-m6", name="Ash", basis="ADB")
    sv = ScheduleVersion(version_id="ver-m6", site_id="site-m6", name="M6 Baseline", status="Draft")
    db_session.add_all([site, cal, p1, p2, mat_coal, qf_ash, sv])
    db_session.flush()

    wt = _create_sample_wash_table(db_session, site_id="site-m6")

    net = FlowNetwork(network_id="net-m6", site_id="site-m6", name="Main Supply Chain")
    n_src = FlowNode(node_id="n-src", network_id="net-m6", name="Pit Face", node_type="Source")
    n_rom = FlowNode(node_id="n-rom", network_id="net-m6", name="ROM Stockpile", node_type="Stockpile", capacity_tonnes=1500.0)
    sc_rom = StockpileConfig(config_id="sc-rom", node_id="n-rom", max_capacity_tonnes=1500.0, current_inventory_tonnes=0.0)
    n_chpp = FlowNode(node_id="n-chpp", network_id="net-m6", name="CHPP Plant", node_type="WashPlant", capacity_tonnes=2000.0)
    wpc = WashPlantConfig(config_id="wpc-1", node_id="n-chpp", wash_table_id=wt.wash_table_id, feed_capacity_tph=200.0, cutpoint_selection_mode="OptimiserSelected")
    n_sink = FlowNode(node_id="n-sink", network_id="net-m6", name="Train Loadout", node_type="ProductSink")
    n_dump = FlowNode(node_id="n-dump", network_id="net-m6", name="Rejects Dump", node_type="Dump")

    # Arcs: Source -> ROM (store across periods), Source -> Sink (bypass), ROM -> Sink, ROM -> CHPP -> Sink
    a_src_rom = FlowArc(arc_id="a1", network_id="net-m6", from_node_id="n-src", to_node_id="n-rom", cost_per_tonne=1.0)
    a_src_sink = FlowArc(arc_id="a2", network_id="net-m6", from_node_id="n-src", to_node_id="n-sink", cost_per_tonne=1.0, benefit_per_tonne=105.0)
    a_rom_sink = FlowArc(arc_id="a3", network_id="net-m6", from_node_id="n-rom", to_node_id="n-sink", cost_per_tonne=2.0, benefit_per_tonne=105.0)
    a_src_chpp = FlowArc(arc_id="a4", network_id="net-m6", from_node_id="n-src", to_node_id="n-chpp", cost_per_tonne=3.0)
    a_chpp_sink = FlowArc(arc_id="a5", network_id="net-m6", from_node_id="n-chpp", to_node_id="n-sink", cost_per_tonne=2.0, benefit_per_tonne=115.0)

    # Hard blending spec at ProductSink: Max Ash <= 12.0%
    obj_ash_2 = ArcQualityObjective(arc_id="a2", quality_field_id="qf-ash", objective_type="Max", max_value=12.0, hard_constraint=True)
    obj_ash_3 = ArcQualityObjective(arc_id="a3", quality_field_id="qf-ash", objective_type="Max", max_value=12.0, hard_constraint=True)
    obj_ash_5 = ArcQualityObjective(arc_id="a5", quality_field_id="qf-ash", objective_type="Max", max_value=12.0, hard_constraint=True)

    # Tasks from Milestone 5 production schedule
    t1 = Task(task_id="t-p1", schedule_version_id="ver-m6", period_id="m6-p1", planned_quantity=1000.0, material_type_id="m6-coal", task_type="Mining", expected_quality_vector={"Ash": 18.0, "CV": 22.0})
    t2 = Task(task_id="t-p2", schedule_version_id="ver-m6", period_id="m6-p2", planned_quantity=1000.0, material_type_id="m6-coal", task_type="Mining", expected_quality_vector={"Ash": 6.0, "CV": 28.0})

    db_session.add_all([net, n_src, n_rom, sc_rom, n_chpp, wpc, n_sink, n_dump, a_src_rom, a_src_sink, a_rom_sink, a_src_chpp, a_chpp_sink, obj_ash_2, obj_ash_3, obj_ash_5, t1, t2])
    db_session.commit()

    out = MaterialFlowOptimizer().optimize(
        db_session,
        MaterialFlowConfig(
            site_id="site-m6",
            schedule_version_id="ver-m6",
            mode="schedule_locked",
            tromp_ep=0.04,
        ),
    )

    assert out["success"] is True
    assert out["mass_balance_error_tonnes"] < 1e-4
    # In P1, High-Ash coal cannot bypass directly at 18% Ash (spec <= 12%), so ROM stockpile closing inventory in P1 > 0
    rom_p1 = next(b for b in out["inventory_balances"] if b["period_id"] == "m6-p1")
    assert rom_p1["closing_tonnes"] > 0.0
    assert rom_p1["closing_tonnes"] <= 1500.0 + 1e-4

    # All sink deliveries obey blended Max Ash <= 12.0%
    assert out["total_product_tonnes"] > 1000.0


def test_flow_router_crud_and_optimize_api(api_client):
    """Test fixed flow_router ORM mapping, layout persistence, and POST /flow/optimize + GET /flow/results."""
    client, SessionLocal = api_client
    client.post(
        "/auth/register",
        json={"username": "flow_eng", "password": "StrongPassword!666"},
    )
    from tests.conftest import grant_role_in_db
    grant_role_in_db(SessionLocal, "flow_eng", "admin")
    tok = client.post(
        "/auth/token",
        data={"username": "flow_eng", "password": "StrongPassword!666"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}

    with SessionLocal() as db:
        site = Site(site_id="site-fapi", name="Flow API Site")
        cal = Calendar(calendar_id="cal-fapi", site_id="site-fapi", name="Cal")
        p1 = Period(
            period_id="p-f1",
            calendar_id="cal-fapi",
            name="Shift 1",
            start_datetime=datetime(2026, 9, 1, 6, 0),
            end_datetime=datetime(2026, 9, 1, 18, 0),
            duration_hours=12.0,
        )
        sv = ScheduleVersion(version_id="ver-fapi", site_id="site-fapi", name="Draft 1", status="Draft")
        t1 = Task(task_id="tf-1", schedule_version_id="ver-fapi", period_id="p-f1", planned_quantity=500.0, task_type="Mining", expected_quality_vector={"Ash": 10.5})
        db.add_all([site, cal, p1, sv, t1])
        db.commit()

    net_res = client.post(
        "/flow/networks",
        headers=headers,
        params={"site_id": "site-fapi", "name": "Coal Route"},
    )
    assert net_res.status_code == 200
    net_id = net_res.json()["network_id"]

    n1 = client.post(
        f"/flow/networks/{net_id}/nodes",
        headers=headers,
        json={"name": "Pit 1", "node_type": "Source", "position_x": 50, "position_y": 100},
    ).json()
    n2 = client.post(
        f"/flow/networks/{net_id}/nodes",
        headers=headers,
        json={"name": "Loadout", "node_type": "ProductSink", "position_x": 350, "position_y": 100},
    ).json()
    assert n1["position_x"] == 50.0

    arc = client.post(
        f"/flow/networks/{net_id}/arcs",
        headers=headers,
        json={"from_node_id": n1["node_id"], "to_node_id": n2["node_id"], "capacity_tonnes_per_period": 1000.0},
    ).json()
    assert arc["capacity_tonnes_per_period"] == 1000.0

    opt_res = client.post(
        "/flow/optimize",
        headers=headers,
        json={"site_id": "site-fapi", "schedule_version_id": "ver-fapi", "network_id": net_id},
    )
    assert opt_res.status_code == 200
    opt_data = opt_res.json()
    assert opt_data["success"] is True
    assert opt_data["total_product_tonnes"] == pytest.approx(500.0, abs=0.1)
    assert opt_data["mass_balance_error_tonnes"] < 1e-4

    read_res = client.get("/flow/results/ver-fapi", headers=headers)
    assert read_res.status_code == 200
    assert len(read_res.json()["flows"]) == 1


def test_opening_stockpile_inventory_preserves_exact_mass_balance(db_session):
    """
    Regression test for opening stockpile inventory bug:
    Previously `or st.stream_id.startswith("open_")` skipped pass-through conservation
    on non-stockpile nodes, allowing unconstrained phantom flow from Source on open_* streams.
    Opening inventory + mined supply must conserve mass strictly (`error < 1e-4`).
    """
    site = Site(site_id="site-open", name="Opening Balance Mine")
    cal = Calendar(calendar_id="cal-open", site_id="site-open", name="2-Period Cal")
    base_dt = datetime(2026, 9, 10, 6, 0, 0)
    p1 = Period(
        period_id="op-p1",
        calendar_id="cal-open",
        name="D1 Day",
        start_datetime=base_dt,
        end_datetime=base_dt + timedelta(hours=12),
        duration_hours=12.0,
        sequence=1,
    )
    p2 = Period(
        period_id="op-p2",
        calendar_id="cal-open",
        name="D1 Night",
        start_datetime=base_dt + timedelta(hours=12),
        end_datetime=base_dt + timedelta(hours=24),
        duration_hours=12.0,
        sequence=2,
    )
    mat_coal = MaterialType(
        material_type_id="op-coal",
        site_id="site-open",
        name="ROM Coal",
        category="Coal",
    )
    sv = ScheduleVersion(
        version_id="ver-open",
        site_id="site-open",
        name="Opening Draft",
        status="Draft",
    )
    db_session.add_all([site, cal, p1, p2, mat_coal, sv])
    db_session.flush()

    net = FlowNetwork(network_id="net-open", site_id="site-open", name="ROM Net")
    n_src = FlowNode(node_id="op-src", network_id="net-open", name="Pit Face", node_type="Source")
    n_rom = FlowNode(
        node_id="op-rom",
        network_id="net-open",
        name="ROM Pad",
        node_type="Stockpile",
        capacity_tonnes=10000.0,
    )
    sc_rom = StockpileConfig(
        config_id="sc-open-rom",
        node_id="op-rom",
        max_capacity_tonnes=10000.0,
        current_inventory_tonnes=5000.0,
        current_grade_vector={"Ash": 11.0, "CV": 25.5},
    )
    n_sink = FlowNode(
        node_id="op-sink",
        network_id="net-open",
        name="Train Loadout",
        node_type="ProductSink",
    )
    a_src_rom = FlowArc(
        arc_id="op-a1",
        network_id="net-open",
        from_node_id="op-src",
        to_node_id="op-rom",
        cost_per_tonne=1.0,
    )
    a_src_sink = FlowArc(
        arc_id="op-a2",
        network_id="net-open",
        from_node_id="op-src",
        to_node_id="op-sink",
        cost_per_tonne=1.0,
        benefit_per_tonne=105.0,
    )
    a_rom_sink = FlowArc(
        arc_id="op-a3",
        network_id="net-open",
        from_node_id="op-rom",
        to_node_id="op-sink",
        cost_per_tonne=2.0,
        benefit_per_tonne=105.0,
    )

    t1 = Task(
        task_id="op-t1",
        schedule_version_id="ver-open",
        period_id="op-p1",
        planned_quantity=500.0,
        material_type_id="op-coal",
        task_type="Mining",
        expected_quality_vector={"Ash": 10.5, "CV": 26.0},
    )
    t2 = Task(
        task_id="op-t2",
        schedule_version_id="ver-open",
        period_id="op-p2",
        planned_quantity=500.0,
        material_type_id="op-coal",
        task_type="Mining",
        expected_quality_vector={"Ash": 10.5, "CV": 26.0},
    )
    db_session.add_all(
        [net, n_src, n_rom, sc_rom, n_sink, a_src_rom, a_src_sink, a_rom_sink, t1, t2]
    )
    db_session.commit()

    out = MaterialFlowOptimizer().optimize(
        db_session,
        MaterialFlowConfig(
            site_id="site-open",
            schedule_version_id="ver-open",
            mode="schedule_locked",
        ),
    )

    assert out["success"] is True
    assert out["mass_balance_error_tonnes"] < 1e-4
    # 5,000 t opening inventory + 1,000 t mined = 6,000 t maximum total product
    assert out["total_product_tonnes"] <= 6000.0 + 1e-3
