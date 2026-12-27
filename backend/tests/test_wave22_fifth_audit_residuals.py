"""
Wave 22 — Fifth Audit Residual Polish Regression Tests (v2.33.1)

Covers:
1. Repo hygiene: .gitignore excludes *.ratelimit.lock.
2. CAL-F12: Alembic migration d0e4f5a6b7c8 emits PostgreSQL EXCLUDE USING gist
   constraint SQL and is a clean no-op on SQLite; IntegrityError maps to HTTP 409.
3. DEL-F01: Redis Lua idempotent flush preserves batch_id across timeout-after-commit
   retries so deltas are applied exactly once with zero double-counting.
4. H-05 / H-06: Ear-clipped concave L-shaped downward pit shell has zero outside-floor
   vertices, upward floor normals, consistent wall winding, zero degenerate triangles,
   and materialize_pit_shell returns carved_from_surface_id + carved_surface_id.
5. SOL-MINOR: Safety-first fail-closed policy rejects undated qualifications in
   has_valid_qualification and solve_roster, rejects inverted windows, and enforces
   422 validation on POST /shift-scheduling/personnel/{id}/qualifications.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import pytest
from shapely.geometry import Point as ShapelyPoint, Polygon as ShapelyPolygon
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_resource import Resource
from app.domain.models_shift_scheduling import (
    EquipmentUnit,
    Personnel,
    PersonnelQualification,
    Qualification,
)
from app.main import app
from app.services import observability
from app.services.pit_design_service import PitDesignService
from app.services.pit_optimizer_service import PitOptimizerService
from app.services.security import UserContext, get_current_user
from app.services.shift_scheduling_service import ShiftSchedulingService
from app.services.surface_service import Point3D, SurfaceService, TINSurface, Triangle


@pytest.fixture()
def w22_db(tmp_path):
    db_file = tmp_path / "w22_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    try:
        db.add(Site(site_id="w22-site", name="W22 Test Site", time_zone="UTC"))
        db.commit()
        yield db
    finally:
        db.close()
        engine.dispose()


def _save_flat_topo(db, site_id="w22-site", x0=-50.0, y0=-50.0, x1=250.0, y1=250.0, z=100.0):
    xs = [x0 + i * 25.0 for i in range(int((x1 - x0) / 25.0) + 1)]
    ys = [y0 + j * 25.0 for j in range(int((y1 - y0) / 25.0) + 1)]
    verts = [Point3D(x=x, y=y, z=z) for y in ys for x in xs]
    nx = len(xs)
    tris = []
    for j in range(len(ys) - 1):
        for i in range(nx - 1):
            a = j * nx + i
            tris.append(Triangle(i=a, j=a + 1, k=a + nx + 1))
            tris.append(Triangle(i=a, j=a + nx + 1, k=a + nx))
    res = SurfaceService(db).save_surface(
        TINSurface(name="W22Topo", vertices=verts, triangles=tris, surface_type="terrain"),
        site_id,
    )
    return res if isinstance(res, str) else res["surface_id"]


def test_gitignore_excludes_ratelimit_lock():
    repo_root = Path(__file__).resolve().parents[2]
    gi = (repo_root / ".gitignore").read_text(encoding="utf-8")
    assert "*.ratelimit.lock" in gi.splitlines()


def test_cal_f12_pg_overlap_exclusion_migration_sql():
    repo_root = Path(__file__).resolve().parents[2]
    mig_path = (
        repo_root
        / "backend"
        / "migrations"
        / "versions"
        / "d0e4f5a6b7c8_wave22_pg_period_overlap_exclusion.py"
    )
    assert mig_path.exists()
    spec = importlib.util.spec_from_file_location("w22_mig", mig_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    executed: list[str] = []
    fake_bind = MagicMock()
    fake_bind.dialect.name = "postgresql"
    fake_bind.execute.return_value.scalar.return_value = None
    fake_bind.execute.return_value.fetchall.return_value = []
    with patch.object(mod.op, "get_bind", return_value=fake_bind), patch.object(
        mod.op, "execute", side_effect=lambda sql: executed.append(str(sql))
    ):
        mod.upgrade()
        assert any("btree_gist" in s for s in executed)
        assert any("EXCLUDE USING gist" in s and "excl_periods_no_overlap" in s for s in executed)
        executed.clear()
        mod.downgrade()
        assert any("DROP CONSTRAINT IF EXISTS excl_periods_no_overlap" in s for s in executed)

    # SQLite dialect is a clean no-op.
    executed.clear()
    fake_bind.dialect.name = "sqlite"
    with patch.object(mod.op, "get_bind", return_value=fake_bind), patch.object(
        mod.op, "execute", side_effect=lambda sql: executed.append(str(sql))
    ):
        mod.upgrade()
        mod.downgrade()
        assert executed == []


def test_cal_f12_create_period_integrity_error_returns_409(w22_db):
    cal = Calendar(
        calendar_id="w22-cal",
        site_id="w22-site",
        name="W22 Cal",
        period_granularity_type="Custom",
        default_period_hours=12.0,
        timezone="UTC",
    )
    w22_db.add(cal)
    w22_db.commit()

    def _override_db():
        yield w22_db

    def _override_user():
        return UserContext(
            user_id="u-w22",
            username="w22",
            email="w22@example.test",
            roles=["admin"],
            site_access=["w22-site"],
            session_id="s-w22",
            token_exp=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1),
            is_admin=True,
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        client = TestClient(app)
        with patch.object(
            w22_db, "commit", side_effect=IntegrityError("stmt", {}, Exception("excl_periods_no_overlap"))
        ):
            r = client.post(
                "/calendar/w22-cal/periods",
                json={
                    "name": "Concurrent",
                    "start_datetime": "2027-01-01T00:00:00",
                    "end_datetime": "2027-01-01T12:00:00",
                },
            )
        assert r.status_code == 409
        assert "overlap" in r.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()


def test_del_f01_redis_lua_flush_idempotent_on_timeout_after_commit():
    class _FakeLuaRedis:
        def __init__(self):
            self.hash_data: dict[str, int] = {}
            self.applied: set[str] = set()
            self.eval_calls: list[str] = []
            self.fail_after_commit_once = True

        def eval(self, script, numkeys, hash_key, applied_key, ttl_s, *pairs):
            self.eval_calls.append(applied_key)
            if applied_key in self.applied:
                return 0
            self.applied.add(applied_key)
            for i in range(0, len(pairs), 2):
                k = str(pairs[i])
                v = int(pairs[i + 1])
                self.hash_data[k] = self.hash_data.get(k, 0) + v
            if self.fail_after_commit_once:
                self.fail_after_commit_once = False
                raise TimeoutError("simulated timeout after Redis commit")
            return 1

        def hgetall(self, key):
            return dict(self.hash_data)

        def delete(self, key):
            self.hash_data.clear()
            self.applied.clear()

    fake = _FakeLuaRedis()
    observability.reset_metrics()
    with patch.object(observability, "_get_metrics_redis", return_value=fake), patch.dict(
        "os.environ", {"REDIS_URL": "redis://fake:6379/0"}
    ):
        observability._PENDING_REDIS_DELTAS["requests"] = 3
        # First flush commits inside Redis, then raises TimeoutError!
        assert observability._flush_pending_redis_deltas(fake) is False
        assert fake.hash_data == {"requests": 3}
        # Retry MUST send the exact same applied_key (batch_id) and NOT double-count.
        assert observability._flush_pending_redis_deltas(fake) is True
        assert len(fake.eval_calls) == 2
        assert fake.eval_calls[0] == fake.eval_calls[1]
        assert fake.hash_data == {"requests": 3}
    observability.reset_metrics()


def test_h05_concave_l_shaped_pit_floor_winding_and_materialize_metadata(w22_db):
    topo_id = _save_flat_topo(w22_db)
    # Concave L-shaped polygon where a centroid fan would leak triangles outside the polygon!
    l_shape = [
        [20.0, 20.0, 100.0],
        [140.0, 20.0, 100.0],
        [140.0, 60.0, 100.0],
        [60.0, 60.0, 100.0],
        [60.0, 140.0, 100.0],
        [20.0, 140.0, 100.0],
    ]
    pds = PitDesignService(w22_db)
    res = pds.project_pit_benches(
        site_id="w22-site",
        base_vertices=l_shape,
        direction="down",
        num_benches=1,
        bench_height_m=10.0,
        batter_angle_deg=60.0,
        berm_width_m=0.0,
        clip_to_surface_id=topo_id,
        carve_into_surface_id=topo_id,
    )
    audit = res["geometry_audit"]
    assert audit["degenerate_triangles"] == 0
    assert audit["floor_cap_upward_normals_ok"] is True
    assert audit["consistent_wall_winding"] is True

    tin = SurfaceService(w22_db).load_surface(res["surface_id"])
    floor_z = min(v.z for v in tin.vertices)
    floor_poly = ShapelyPolygon([(p[0], p[1]) for p in l_shape])
    for tri in tin.triangles:
        va, vb, vc = tin.vertices[tri.i], tin.vertices[tri.j], tin.vertices[tri.k]
        if max(va.z, vb.z, vc.z) <= floor_z + 1e-2:
            # Every floor-cap triangle centroid must lie strictly inside the concave L-shape.
            cx = (va.x + vb.x + vc.x) / 3.0
            cy = (va.y + vb.y + vc.y) / 3.0
            assert floor_poly.buffer(1e-3).contains(ShapelyPoint(cx, cy))
            # Normal must point strictly upward (nz > 0).
            nz = (vb.x - va.x) * (vc.y - va.y) - (vb.y - va.y) * (vc.x - va.x)
            assert nz > 0.0

    # materialize_pit_shell must expose both carved_from_surface_id and carved_surface_id.
    opt = PitOptimizerService(w22_db)
    mres = opt.materialize_pit_shell(
        site_id="w22-site",
        crest_vertices=[[20, 20, 100], [120, 20, 100], [120, 120, 100], [20, 120, 100]],
        rf=1.0,
        bench_height_m=10.0,
        num_benches=2,
        top_surface_id=topo_id,
    )
    assert mres["carved_from_surface_id"] == topo_id
    assert mres["carved_surface_id"] is not None
    assert mres["carved_surface_id"] == mres["pit_shell"]["carved_surface_id"]


def test_sol_minor_undated_qualifications_fail_closed_and_api_422(w22_db):
    start = dt.datetime(2027, 2, 1, 6, 0)
    end = start + dt.timedelta(hours=12)

    q = Qualification(qualification_id="q-w22", site_id="w22-site", code="EX-CERT", name="Excavator Cert")
    p_undated = Personnel(
        personnel_id="p-undated", site_id="w22-site", employee_code="E1", full_name="Undated Op"
    )
    p_dated = Personnel(
        personnel_id="p-dated", site_id="w22-site", employee_code="E2", full_name="Dated Op"
    )
    p_api = Personnel(
        personnel_id="p-api", site_id="w22-site", employee_code="E3", full_name="API Op"
    )
    cal = Calendar(
        calendar_id="cal-w22-s",
        site_id="w22-site",
        name="Shift Cal",
        period_granularity_type="Shift",
        default_period_hours=12.0,
        timezone="UTC",
    )
    per = Period(
        period_id="per-w22-1",
        calendar_id="cal-w22-s",
        name="S1",
        start_datetime=start,
        end_datetime=end,
        duration_hours=12.0,
        sequence=1,
        is_working_period=True,
    )
    res_eq = Resource(resource_id="res-ex", site_id="w22-site", name="EX1", resource_type="Excavator")
    eq = EquipmentUnit(
        unit_id="u-ex1",
        site_id="w22-site",
        resource_id="res-ex",
        unit_code="EX-01",
        name="Excavator 01",
        required_qualification_id="q-w22",
        min_operators_required=1,
        rated_hours_per_shift=11.5,
    )
    w22_db.add_all([q, p_undated, p_dated, p_api, cal, per, res_eq, eq])
    w22_db.flush()

    pq_undated = PersonnelQualification(
        personnel_id="p-undated",
        qualification_id="q-w22",
        issued_date=None,
        expiry_date=None,
        is_active=True,
    )
    pq_inverted = PersonnelQualification(
        personnel_id="p-api",
        qualification_id="q-w22",
        issued_date=start + dt.timedelta(days=5),
        expiry_date=start - dt.timedelta(days=5),
        is_active=True,
    )
    pq_valid = PersonnelQualification(
        personnel_id="p-dated",
        qualification_id="q-w22",
        issued_date=start - dt.timedelta(days=5),
        expiry_date=start + dt.timedelta(days=30),
        is_active=True,
    )
    # Keep pq_inverted unpersisted to test the helper directly without colliding with POST /qualifications below.
    w22_db.add_all([pq_undated, pq_valid])
    w22_db.commit()

    # Direct safety-first helper check.
    assert ShiftSchedulingService.has_valid_qualification([pq_undated], "q-w22", start, end) is False
    assert (
        ShiftSchedulingService.has_valid_qualification([pq_undated], "q-w22", start, end, allow_undated=True)
        is True
    )
    assert ShiftSchedulingService.has_valid_qualification([pq_inverted], "q-w22", start, end) is False
    assert ShiftSchedulingService.has_valid_qualification([pq_valid], "q-w22", start, end) is True

    # Solver only assigns the operator with a dated, valid certification.
    sol = ShiftSchedulingService().solve_roster(w22_db, "w22-site", "cal-w22-s")
    assigned_ids = {a["personnel_id"] for a in sol["assignments"]}
    assert assigned_ids == {"p-dated"}

    # HTTP validation rejects undated and inverted qualification payloads with 422.
    def _override_db():
        yield w22_db

    def _override_user():
        return UserContext(
            user_id="u-w22",
            username="w22",
            email="w22@example.test",
            roles=["admin"],
            site_access=["w22-site"],
            session_id="s-w22",
            token_exp=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1),
            is_admin=True,
        )

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        client = TestClient(app)
        r_undated = client.post(
            "/shift-scheduling/personnel/p-api/qualifications",
            json={"qualification_id": "q-w22"},
        )
        assert r_undated.status_code == 422

        r_inverted = client.post(
            "/shift-scheduling/personnel/p-api/qualifications",
            json={
                "qualification_id": "q-w22",
                "issued_date": "2027-06-01T00:00:00",
                "expiry_date": "2027-01-01T00:00:00",
            },
        )
        assert r_inverted.status_code == 422

        r_ok = client.post(
            "/shift-scheduling/personnel/p-api/qualifications",
            json={
                "qualification_id": "q-w22",
                "expiry_date": "2027-12-31T00:00:00",
            },
        )
        assert r_ok.status_code == 200
    finally:
        app.dependency_overrides.clear()
