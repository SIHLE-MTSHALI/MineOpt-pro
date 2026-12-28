"""Wave 32 (v2.43.0) — Tenant Guard Hardening (SEC-7-03 + 9 bypasses) & Global Finite-Number Schema Boundary."""

from datetime import datetime, timedelta
import uuid

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy import delete, insert, select, text, union_all, update
from sqlalchemy.orm import aliased

from app.database import SessionLocal
from app.domain.models_budget import MineBudgetScenario
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_flow import FlowNetwork, FlowNode, StockpileConfig
from app.domain.models_resource import ActivityArea, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_staged_stockpile import BuildSpec, StagedPileState, StagedStockpileConfig
from app.main import app
from app.schemas.base import FiniteBaseModel
from app.services.auth_service import AuthService
from app.services.security import UserContext, session_manager
from app.services.staged_stockpile_service import StagedStockpileService
from app.services.stockpile_service import StockpileService
from app.services.tenant_guard import bind_tenant_session, register_tenant_guard


def _seed_two_sites(db):
    suffix = uuid.uuid4().hex[:6]
    s1 = Site(site_id=f"w32-a-{suffix}", name="Site A")
    s2 = Site(site_id=f"w32-b-{suffix}", name="Site B")
    db.add_all([s1, s2])
    db.flush()

    a1 = ActivityArea(site_id=s1.site_id, name="Area A", bench_level="B100", elevation_rl=100.0)
    a2 = ActivityArea(site_id=s2.site_id, name="Area B", bench_level="B100", elevation_rl=100.0)
    r1 = Resource(site_id=s1.site_id, name="EX-A", resource_type="Excavator", base_rate=100.0)
    r2 = Resource(site_id=s2.site_id, name="EX-B", resource_type="Excavator", base_rate=100.0)
    c1 = Calendar(site_id=s1.site_id, name="Cal A", is_default=True)
    c2 = Calendar(site_id=s2.site_id, name="Cal B", is_default=True)
    n1 = FlowNetwork(site_id=s1.site_id, name="Net A")
    n2 = FlowNetwork(site_id=s2.site_id, name="Net B")
    db.add_all([a1, a2, r1, r2, c1, c2, n1, n2])
    db.flush()

    t0 = datetime(2026, 1, 1)
    p1 = Period(calendar_id=c1.calendar_id, name="Q1-A", start_datetime=t0, end_datetime=t0 + timedelta(days=90), duration_hours=2160.0)
    p2 = Period(calendar_id=c2.calendar_id, name="Q1-B", start_datetime=t0, end_datetime=t0 + timedelta(days=90), duration_hours=2160.0)
    v1 = ScheduleVersion(site_id=s1.site_id, name="V-A", status="Draft")
    v2 = ScheduleVersion(site_id=s2.site_id, name="V-B", status="Draft")
    sp_node = FlowNode(network_id=n1.network_id, name="SP-A", node_type="Stockpile", capacity_tonnes=5000.0)
    ssp_node = FlowNode(network_id=n1.network_id, name="SSP-A", node_type="StagedStockpile", capacity_tonnes=5000.0)
    db.add_all([p1, p2, v1, v2, sp_node, ssp_node])
    db.flush()

    sp_cfg = StockpileConfig(node_id=sp_node.node_id, inventory_method="Aggregate", max_capacity_tonnes=5000.0, current_inventory_tonnes=100.0, current_grade_vector={"Ash": 14.0}, current_quality_coverage={"Ash": 1.0})
    ssp_cfg = StagedStockpileConfig(node_id=ssp_node.node_id, number_of_piles=2, default_pile_capacity_tonnes=2000.0)
    db.add_all([sp_cfg, ssp_cfg])
    db.flush()

    pile0 = StagedPileState(staged_config_id=ssp_cfg.config_id, pile_index=0, pile_name="Pile 0", state="Empty", current_tonnes=0.0, current_quality_vector={})
    spec0 = BuildSpec(staged_config_id=ssp_cfg.config_id, build_name="Spec 0", sequence=1, target_tonnes=1000.0, max_capacity_tonnes=1500.0, status="Pending")
    db.add_all([pile0, spec0])
    db.flush()

    sc1 = MineBudgetScenario(site_id=s1.site_id, name="Bud A", schedule_version_id=v1.version_id)
    db.add(sc1)
    db.commit()
    return {
        "s1": s1.site_id, "s2": s2.site_id,
        "a1": a1.area_id, "a2": a2.area_id,
        "r1": r1.resource_id, "r2": r2.resource_id,
        "p1": p1.period_id, "p2": p2.period_id,
        "v1": v1.version_id, "v2": v2.version_id,
        "sp_node": sp_node.node_id,
        "ssp_node": ssp_node.node_id,
        "sc1": sc1.scenario_id,
    }


def _make_user_ctx(site_id: str) -> UserContext:
    return UserContext(
        user_id=f"u-{uuid.uuid4().hex[:6]}",
        username="tenant_user",
        email="tenant@example.com",
        roles=["planner"],
        site_access=[site_id],
        is_admin=False,
        session_id="sess-test",
        token_exp=9999999999,
    )


def _make_auth_headers(db, site_id: str, role_name: str = "planner"):
    uid = f"w32-{uuid.uuid4().hex[:6]}"
    uname = f"w32_{uuid.uuid4().hex[:6]}"
    u = User(user_id=uid, username=uname, email=f"{uname}@example.com", password_hash=AuthService.get_password_hash("StrongPass!123"), is_active=True)
    db.add(u)
    db.flush()
    role = db.query(Role).filter(Role.name == role_name).first()
    if not role:
        role = Role(name=role_name)
        db.add(role)
        db.flush()
    u.roles.append(role)
    db.add(UserSiteAccess(user_id=uid, site_id=site_id, access_level=role_name))
    db.commit()
    sess = session_manager.create_session(db, user_id=uid, ip_address="127.0.0.1", user_agent="pytest")
    tok = AuthService.create_access_token({"sub": uname, "user_id": uid, "roles": [role_name], "session_id": sess.session_id})
    return {"Authorization": f"Bearer {tok}"}


def test_tenant_guard_raw_sql_compound_join_and_mixed_core():
    register_tenant_guard()
    with SessionLocal() as db:
        ids = _seed_two_sites(db)
        bind_tenant_session(db, _make_user_ctx(ids["s1"]))

        # 1. Raw text() blocked on arbitrary SQL, allowed on SELECT 1
        assert db.execute(text("SELECT 1")).scalar() == 1
        with pytest.raises(HTTPException) as exc:
            db.execute(text("SELECT site_id FROM activity_areas")).fetchall()
        assert exc.value.status_code == 403

        # 2. CompoundSelect (UNION ALL) must NOT crash and MUST isolate Site B
        aa_t = ActivityArea.__table__
        u_stmt = union_all(
            select(aa_t.c.area_id, aa_t.c.site_id),
            select(aa_t.c.area_id, aa_t.c.site_id),
        )
        rows = db.execute(u_stmt).fetchall()
        assert rows and all(r[1] == ids["s1"] for r in rows)

        # 3. Core Join & nested Alias(Alias(Table)) isolate Site B
        al1 = aa_t.alias("a1")
        al2 = al1.alias("a2")
        j_rows = db.execute(select(al2.c.site_id).select_from(al2)).fetchall()
        assert j_rows and all(r[0] == ids["s1"] for r in j_rows)

        # 4. Mixed ORM + Core Table join isolates Site B
        res_t = Resource.__table__
        mix_rows = (
            db.execute(
                select(ActivityArea.site_id, res_t.c.site_id).join(
                    res_t, res_t.c.resource_id == res_t.c.resource_id
                )
            ).fetchall()
        )
        assert mix_rows and all(r[0] == ids["s1"] and r[1] == ids["s1"] for r in mix_rows)


def test_tenant_guard_dml_secondary_fk_bulk_and_from_select():
    register_tenant_guard()
    with SessionLocal() as db:
        ids = _seed_two_sites(db)
        bind_tenant_session(db, _make_user_ctx(ids["s1"]))

        # 1. Core INSERT with Site A version_id (primary FK) but Site B activity_area_id (secondary FK) -> 403
        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(Task.__table__).values(
                    task_id=str(uuid.uuid4()),
                    schedule_version_id=ids["v1"],
                    activity_area_id=ids["a2"],
                    resource_id=ids["r1"],
                    period_id=ids["p1"],
                    planned_quantity=10.0,
                )
            )
        assert exc.value.status_code == 403

        # 2. Core UPDATE with secondary FK pointing to Site B -> 403
        with pytest.raises(HTTPException) as exc:
            db.execute(
                update(Task.__table__)
                .where(Task.__table__.c.schedule_version_id == ids["v1"])
                .values(activity_area_id=ids["a2"])
            )
        assert exc.value.status_code == 403

        # 3. INSERT ... SELECT into sites -> 403
        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(Site.__table__).from_select(
                    ["site_id", "name"],
                    select(ActivityArea.__table__.c.area_id, ActivityArea.__table__.c.name),
                )
            )
        assert exc.value.status_code == 403

        # 4. INSERT ... SELECT projecting literal foreign site_id -> 403
        from sqlalchemy import literal
        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(ActivityArea.__table__).from_select(
                    ["area_id", "site_id", "name"],
                    select(literal(str(uuid.uuid4())), literal(ids["s2"]), literal("Evil")),
                )
            )
        assert exc.value.status_code == 403

        # 5. bulk_update_mappings targeting Site B row -> 403
        with pytest.raises(HTTPException) as exc:
            db.bulk_update_mappings(ActivityArea, [{"area_id": ids["a2"], "name": "Hacked"}])
        assert exc.value.status_code == 403

        # 6. bulk_insert_mappings with Site B secondary FK -> 403
        with pytest.raises(HTTPException) as exc:
            db.bulk_insert_mappings(
                Task,
                [{
                    "task_id": str(uuid.uuid4()),
                    "schedule_version_id": ids["v1"],
                    "activity_area_id": ids["a2"],
                    "resource_id": ids["r1"],
                    "period_id": ids["p1"],
                    "planned_quantity": 10.0,
                }],
            )
        assert exc.value.status_code == 403

        # 7. bulk_save_objects with Site B row -> 403
        with pytest.raises(HTTPException) as exc:
            db.bulk_save_objects([ActivityArea(site_id=ids["s2"], name="CrossSite")])
        assert exc.value.status_code == 403

        # 8. Core DELETE does not touch Site B
        db.execute(delete(ActivityArea.__table__).where(ActivityArea.__table__.c.area_id == ids["a2"]))
        db.flush()

    with SessionLocal() as db:
        assert db.query(ActivityArea).filter(ActivityArea.area_id == ids["a2"]).first() is not None


def test_tenant_guard_round1_critical_bypasses():
    from decimal import Decimal
    from sqlalchemy import bindparam, column, literal, table

    register_tenant_guard()
    with SessionLocal() as db:
        ids = _seed_two_sites(db)
        bind_tenant_session(db, _make_user_ctx(ids["s1"]))

        # TG-01: Subquery named "sites" must NOT spoof INSERT ... SELECT ownership
        evil_sq = (
            select(
                literal(str(uuid.uuid4())).label("area_id"),
                literal(ids["s2"]).label("site_id"),
                literal("Spoofed").label("name"),
            )
            .subquery("sites")
        )
        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(ActivityArea.__table__).from_select(
                    ["area_id", "site_id", "name"],
                    select(evil_sq.c.area_id, evil_sq.c.site_id, evil_sq.c.name),
                )
            )
        assert exc.value.status_code == 403

        # TG-02: INSERT ... SELECT projecting foreign secondary FK literal -> 403
        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(Task.__table__).from_select(
                    ["task_id", "schedule_version_id", "activity_area_id", "resource_id", "period_id", "planned_quantity"],
                    select(
                        literal(str(uuid.uuid4())),
                        ScheduleVersion.__table__.c.version_id,
                        literal(ids["a2"]),
                        literal(ids["r1"]),
                        literal(ids["p1"]),
                        literal(10.0),
                    ).select_from(ScheduleVersion.__table__),
                )
            )
        assert exc.value.status_code == 403

        # TG-04: select(text(...)) and TableClause blocked -> 403
        with pytest.raises(HTTPException) as exc:
            db.execute(select(text("*")).select_from(text("activity_areas"))).fetchall()
        assert exc.value.status_code == 403
        fake_tbl = table("activity_areas", column("site_id"))
        with pytest.raises(HTTPException) as exc:
            db.execute(select(fake_tbl.c.site_id)).fetchall()
        assert exc.value.status_code == 403

        # TG-05: Scalar subquery inside UPDATE must NOT leak Site B bench_level into Site A
        aa = ActivityArea.__table__
        db.execute(
            update(aa)
            .where(aa.c.area_id == ids["a1"])
            .values(bench_level=select(aa.c.bench_level).where(aa.c.area_id == ids["a2"]).scalar_subquery())
        )
        db.flush()
        db.expire_all()
        assert db.query(ActivityArea).filter(ActivityArea.area_id == ids["a1"]).first().bench_level is None

        # TG-06: Named bindparam("x") on secondary FK -> 403
        with pytest.raises(HTTPException) as exc:
            db.execute(
                update(Task.__table__)
                .where(Task.__table__.c.schedule_version_id == ids["v1"])
                .values(activity_area_id=bindparam("x")),
                {"x": ids["a2"]},
            )
        assert exc.value.status_code == 403

        # TG-07: bulk_save_objects attempting to overwrite foreign PK with Site A site_id -> 403
        with pytest.raises(HTTPException) as exc:
            db.bulk_save_objects([ActivityArea(area_id=ids["a2"], site_id=ids["s1"], name="Stolen")])
        assert exc.value.status_code == 403

        # TG-08: UPDATE targeting Alias(Table) reassigning site_id -> 403
        aa_al = aa.alias("aa_al")
        with pytest.raises(HTTPException) as exc:
            db.execute(update(aa_al).values(site_id=ids["s2"]))
        assert exc.value.status_code == 403

        # TG-09: bulk_update_mappings nulling indirect ownership FK -> 403
        t_ok = Task(
            task_id=str(uuid.uuid4()),
            schedule_version_id=ids["v1"],
            activity_area_id=ids["a1"],
            resource_id=ids["r1"],
            period_id=ids["p1"],
            planned_quantity=5.0,
        )
        db.add(t_ok)
        db.flush()
        with pytest.raises(HTTPException) as exc:
            db.bulk_update_mappings(Task, [{"task_id": t_ok.task_id, "schedule_version_id": None}])
        assert exc.value.status_code == 403

    # SCH-02: Decimal NaN and cyclic container rejected cleanly (no RecursionError)
    class M(FiniteBaseModel):
        extra: dict = {}

    with pytest.raises(ValidationError):
        M(extra={"d": Decimal("NaN")})
    cyc: dict = {}
    cyc["self"] = cyc
    with pytest.raises(ValidationError):
        M(extra=cyc)

    # STK-01 / STK-02 / STK-04: capacity query, create_balance_record, and OverflowError
    with SessionLocal() as db:
        ids2 = _seed_two_sites(db)
        headers = _make_auth_headers(db, ids2["s1"], "planner")
        sp_svc = StockpileService(db)
        with pytest.raises(ValueError):
            sp_svc.create_balance_record(ids2["v1"], ids2["p1"], ids2["sp_node"], float("nan"), 0.0, 0.0, {})
        with pytest.raises(ValueError):
            sp_svc.dump_material(ids2["sp_node"], 10**400, {"Ash": 14.0})
        with pytest.raises(ValueError):
            StagedStockpileService(db).reclaim_material("missing-node", float("nan"))
    client = TestClient(app)
    for bad_q in ("NaN", "Infinity", "-100"):
        r = client.get(f"/stockpiles/{ids2['sp_node']}/capacity?additional={bad_q}", headers=headers)
        assert r.status_code == 422, f"additional={bad_q} -> {r.status_code}: {r.text}"
    r_set = client.put(
        f"/settings/site/{ids2['s1']}",
        content='{"default_quality_basis_preferences": {"cv": NaN}}',
        headers={**headers, "Content-Type": "application/json"},
    )
    assert r_set.status_code == 422, r_set.text


def test_tenant_guard_round2_critical_fixes():
    from sqlalchemy import bindparam, literal, literal_column
    from app.services.tenant_guard import tenant_bypass

    register_tenant_guard()
    with SessionLocal() as db:
        ids = _seed_two_sites(db)
        bind_tenant_session(db, _make_user_ctx(ids["s1"]))

        # 1. Post-order replacement_traverse: double-nested scalar subquery inside outer tenant SELECT
        aa = ActivityArea.__table__
        outer_stmt = select(
            aa.c.area_id,
            aa.c.site_id,
            select(aa.c.name).where(aa.c.area_id == ids["a2"]).scalar_subquery().label("leaked"),
        )
        rows = db.execute(outer_stmt).fetchall()
        assert rows and all(r[1] == ids["s1"] and r[2] is None for r in rows), rows

        # 2. db_only=True blocks mutating site_id on persistent identity_map row from Site B -> Site A
        with tenant_bypass(db):
            victim = db.query(ActivityArea).filter(ActivityArea.area_id == ids["a2"]).first()
        victim.site_id = ids["s1"]
        with pytest.raises(HTTPException) as exc:
            db.flush()
        assert exc.value.status_code == 403
        db.rollback()

    with SessionLocal() as db:
        ids = _seed_two_sites(db)
        bind_tenant_session(db, _make_user_ctx(ids["s1"]))

        # 3. INSERT ... SELECT named bindparam override on owner & secondary FK
        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(ActivityArea.__table__).from_select(
                    ["area_id", "site_id", "name"],
                    select(literal(str(uuid.uuid4())), bindparam("s", value=ids["s1"]), literal("Sneaky")),
                ),
                {"s": ids["s2"]},
            )
        assert exc.value.status_code == 403

        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(Task.__table__).from_select(
                    ["task_id", "schedule_version_id", "activity_area_id", "resource_id", "period_id", "planned_quantity"],
                    select(
                        literal(str(uuid.uuid4())),
                        ScheduleVersion.__table__.c.version_id,
                        literal(ids["a1"]),
                        bindparam("rid"),
                        literal(ids["p1"]),
                        literal(10.0),
                    ).select_from(ScheduleVersion.__table__),
                ),
                {"rid": ids["r2"]},
            )
        assert exc.value.status_code == 403

        # 4. literal_column() SQL injection blocked
        with pytest.raises(HTTPException) as exc:
            db.execute(select(literal_column("(SELECT name FROM activity_areas)"))).fetchall()
        assert exc.value.status_code == 403

        # 5. Executemany INSERT where row 2 omits site_id blocked
        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(ActivityArea.__table__),
                [
                    {"area_id": str(uuid.uuid4()), "site_id": ids["s1"], "name": "OK"},
                    {"area_id": str(uuid.uuid4()), "name": "MissingSite"},
                ],
            )
        assert exc.value.status_code == 403

        # 6. create_balance_record arithmetic overflow to inf -> ValueError
        with pytest.raises(ValueError):
            StockpileService(db).create_balance_record(ids["v1"], ids["p1"], ids["sp_node"], 1e308, 1e308, 0.0, {})


def test_tenant_guard_round3_fixes():
    from sqlalchemy import bindparam, literal
    from app.domain.models_core import AuditLog
    from app.services.tenant_guard import tenant_bypass

    register_tenant_guard()
    with SessionLocal() as db:
        ids = _seed_two_sites(db)
        bind_tenant_session(db, _make_user_ctx(ids["s1"]))
        aa = ActivityArea.__table__
        tasks = Task.__table__

        # 1. Shared scalar subquery used twice in UNION ALL must filter BOTH branches
        shared_sq = select(aa.c.name).where(aa.c.area_id == ids["a2"]).scalar_subquery()
        u = union_all(
            select(literal("b1").label("b"), shared_sq.label("n")),
            select(literal("b2").label("b"), shared_sq.label("n")),
        )
        u_rows = db.execute(u).fetchall()
        assert len(u_rows) == 2 and all(r[1] is None for r in u_rows), u_rows

        # 2. Alias(Join) fails closed (403) instead of dropping outer alias
        with pytest.raises(HTTPException) as exc:
            db.execute(select(aa.join(tasks, tasks.c.activity_area_id == aa.c.area_id).alias("ja"))).fetchall()
        assert exc.value.status_code == 403

        # 3. Column objects in insert().from_select() do not crash with TypeError
        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(aa).from_select(
                    [aa.c.area_id, aa.c.site_id, aa.c.name],
                    select(literal(str(uuid.uuid4())), literal(ids["s2"]), literal("X")),
                )
            )
        assert exc.value.status_code == 403

        # 4. .values([row1, row2]) multi_values inconsistently omitting site_id fails closed
        with pytest.raises(HTTPException) as exc:
            db.execute(
                insert(aa).values([
                    {"area_id": str(uuid.uuid4()), "site_id": ids["s1"], "name": "OK"},
                    {"area_id": str(uuid.uuid4()), "name": "Missing"},
                ])
            )
        assert exc.value.status_code == 403

        # 5. GLOBAL_TABLES INSERT filters nested scalar subquery
        aud_id = str(uuid.uuid4())
        db.execute(
            insert(AuditLog.__table__).values(
                log_id=aud_id,
                username="tenant_user",
                action="test",
                resource_type="test",
                resource_id="res-1",
                details=select(aa.c.name).where(aa.c.area_id == ids["a2"]).scalar_subquery(),
            )
        )
        db.flush()
        with tenant_bypass(db):
            aud = db.query(AuditLog).filter(AuditLog.log_id == aud_id).first()
            assert aud is not None and aud.details is None

        # 6. Auto-keyed literal NULL on nullable FK with non-empty parameters does not false-positive
        t_ok = Task(
            task_id=str(uuid.uuid4()),
            schedule_version_id=ids["v1"],
            activity_area_id=ids["a1"],
            resource_id=ids["r1"],
            period_id=ids["p1"],
            planned_quantity=5.0,
        )
        db.add(t_ok)
        db.flush()
        db.execute(
            update(tasks).where(tasks.c.task_id == bindparam("tid")).values(activity_area_id=None),
            {"tid": t_ok.task_id},
        )
        db.flush()

    # 7. Dirty foreign row must NOT autoflush during bulk_update_mappings tenant_bypass
    with SessionLocal() as db:
        ids = _seed_two_sites(db)
        bind_tenant_session(db, _make_user_ctx(ids["s1"]))
        with tenant_bypass(db):
            victim = db.query(ActivityArea).filter(ActivityArea.area_id == ids["a2"]).first()
        victim.site_id = ids["s1"]
        with pytest.raises(HTTPException) as exc:
            db.bulk_update_mappings(ActivityArea, [{"area_id": ids["a2"], "name": "Bypassed"}])
        assert exc.value.status_code == 403
        db.rollback()
    with SessionLocal() as db:
        row = db.query(ActivityArea).filter(ActivityArea.area_id == ids["a2"]).first()
        assert row.site_id == ids["s2"] and row.name == "Area B"


def test_finite_base_model_rejects_nested_any_nan_and_inf():
    class Sample(FiniteBaseModel):
        val: float = 1.0
        extra: dict = {}

    for bad in [
        {"val": float("nan")},
        {"val": float("inf")},
        {"val": float("-inf")},
        {"extra": {"nested": [1, {"x": float("nan")}]}},
        {"extra": {"capex": float("inf")}},
    ]:
        with pytest.raises(ValidationError):
            Sample(**bad)
    assert Sample(val=2.5, extra={"ok": [1, 2.0, None, True]}).val == 2.5


def test_stockpile_and_staged_stockpile_reject_nan_inf_without_mutation():
    with SessionLocal() as db:
        ids = _seed_two_sites(db)
        headers = _make_auth_headers(db, ids["s1"], "planner")
        sp_svc = StockpileService(db)
        ssp_svc = StagedStockpileService(db)

        for bad_qty in (float("nan"), float("inf"), float("-inf"), 0.0, -5.0):
            with pytest.raises(ValueError):
                sp_svc.dump_material(ids["sp_node"], bad_qty, {"Ash": 14.0})
            with pytest.raises(ValueError):
                sp_svc.reclaim_material(ids["sp_node"], bad_qty)
            with pytest.raises(ValueError):
                ssp_svc.accept_material(ids["ssp_node"], bad_qty, {"Ash": 14.0})

        with pytest.raises(ValueError):
            sp_svc.dump_material(ids["sp_node"], 50.0, {"Ash": float("nan")})
        with pytest.raises(ValueError):
            ssp_svc.accept_material(ids["ssp_node"], 50.0, {"Ash": float("inf")})

        # Pile 0 and BuildSpec 0 MUST remain untouched (Empty / Pending)
        db.expire_all()
        pile = db.query(StagedPileState).filter(StagedPileState.staged_config_id == db.query(StagedStockpileConfig).filter_by(node_id=ids["ssp_node"]).first().config_id).first()
        spec = db.query(BuildSpec).filter(BuildSpec.staged_config_id == pile.staged_config_id).first()
        assert pile.state == "Empty" and pile.current_tonnes == 0.0
        assert spec.status == "Pending"

    client = TestClient(app)
    # Raw JSON NaN / Infinity rejected with 422 across routers (incl. lower-bound-only Field(ge=0))
    for url, raw in [
        (f"/stockpiles/{ids['sp_node']}/dump", '{"quantity": NaN, "quality": {"Ash": 14}}'),
        (f"/stockpiles/{ids['sp_node']}/dump", '{"quantity": Infinity, "quality": {"Ash": 14}}'),
        (f"/stockpiles/{ids['sp_node']}/dump", '{"quantity": 100, "quality": {"Ash": NaN}}'),
        (f"/staged-stockpiles/{ids['ssp_node']}/accept", '{"quantity_tonnes": Infinity, "quality_vector": {"Ash": 12}}'),
        (f"/budget/scenarios/{ids['sc1']}", '{"waste_mining_cost_per_bcm": Infinity}'),
    ]:
        method = client.put if "/budget/scenarios/" in url else client.post
        resp = method(url, content=raw, headers={**headers, "Content-Type": "application/json"})
        assert resp.status_code == 422, f"{url} returned {resp.status_code}: {resp.text}"
