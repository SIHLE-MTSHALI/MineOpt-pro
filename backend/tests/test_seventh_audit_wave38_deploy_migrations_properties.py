"""Wave 38 (v2.49.0) — Deploy hardening, strict migrations, provenance binding,
Hypothesis property tests, and 500-block 4D Playback / EOP benchmark.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import math
import pathlib
import re
import subprocess
import sys
import time
from typing import Any
import uuid

from alembic import command
from alembic.config import Config
from hypothesis import given, settings, strategies as st
import numpy as np
from pydantic import ValidationError
import pytest
from shapely.geometry import Polygon
import sqlalchemy as sa
from sqlalchemy import text

from app.database import SessionLocal
from app.domain.models_calendar import Calendar, Period
from app.domain.models_core import Site
from app.domain.models_resource import ActivityArea, MaterialType, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.schemas.base import FiniteBaseModel
from app.services.budget_service import _compute_irr_detailed
from app.services.cad_string_service import CADStringService
from app.services.pit_design_service import PitDesignService
from app.services.playback_4d_service import Playback4DService
from app.services.surface_service import SurfaceService


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"


def _make_alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _extract_entrypoint_redis_script() -> str:
    ep = (BACKEND_DIR / "docker-entrypoint.sh").read_text(encoding="utf-8")
    m = re.search(r"REDIS_URL=\"\$\(python -c '\n(.*?)\n'\)\"", ep, re.DOTALL)
    assert m, "Could not locate inline REDIS_URL password injection Python snippet"
    return m.group(1)


# ---------------------------------------------------------------------------
# DEP-7-01..04: Container, Compose & Nginx Hardening
# ---------------------------------------------------------------------------


def test_dep7_compose_dev_and_prod_overlays():
    dev = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    prod = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")

    # Dev defaults to development, forwards REDIS_PASSWORD, maps frontend to 127.0.0.1:3000:8080
    assert "ENVIRONMENT: ${ENVIRONMENT:-development}" in dev
    assert "REDIS_PASSWORD: ${REDIS_PASSWORD:-}" in dev
    assert 'REDISCLI_AUTH=\\"$$REDIS_PASSWORD\\" redis-cli ping' in dev
    assert "redis-cli -a" not in dev
    assert '"127.0.0.1:3000:8080"' in dev
    assert "10.0.0.0/8,192.168.0.0/16" not in dev

    # Preserved security invariants
    assert "POSTGRES_PASSWORD:?" in dev
    assert "SECRET_KEY:?" in dev
    assert "POSTGRES_PASSWORD:-" not in dev
    assert 'ALLOW_PUBLIC_REGISTRATION: "false"' in dev
    assert "dev-only-change-in-production" not in dev

    # Prod overlay clears published ports via !reset [], enforces HTTPS/cookie/Redis/CORS/proxy
    assert prod.count("ports: !reset []") == 3
    assert 'ENVIRONMENT: production' in prod
    assert 'COOKIE_SECURE: "true"' in prod
    assert "CORS_ORIGINS: ${CORS_ORIGINS:?" in prod
    assert "TRUSTED_PROXY_IPS: ${TRUSTED_PROXY_IPS:-172.28.0.10}" in prod
    assert 'TRUST_PROXY_HEADERS: "true"' in prod
    assert prod.count("REDIS_PASSWORD: ${REDIS_PASSWORD:?") >= 2
    assert "SECRET_KEY: ${SECRET_KEY:?" in prod
    assert "alembic upgrade head" not in prod
    assert 'command: ["uvicorn", "app.main:app"' in prod


def test_dep7_entrypoint_lf_exec_and_redis_password_injection():
    ep_bytes = (BACKEND_DIR / "docker-entrypoint.sh").read_bytes()
    assert b"\r" not in ep_bytes, "docker-entrypoint.sh must use Unix LF line endings"
    ep = ep_bytes.decode("utf-8")
    assert "export RUN_MIGRATIONS_ON_STARTUP=false" in ep
    assert 'if [ "$#" -gt 0 ]; then' in ep
    assert 'exec "$@"' in ep
    assert "python -m app.cli migrate --with-lock" in ep

    snippet = _extract_entrypoint_redis_script()
    cases = [
        ("redis://redis:6379/0", "p@ss:w/rd#1?", "redis://:p%40ss%3Aw%2Frd%231%3F@redis:6379/0"),
        ("rediss://default@cache.local:6380/2", "s3cret!", "rediss://default:s3cret%21@cache.local:6380/2"),
        ("redis://:already@redis:6379/0", "other", "redis://:already@redis:6379/0"),
        ("redis://[::1]:6379/0", "pw", "redis://:pw@[::1]:6379/0"),
    ]
    for url, pw, expected in cases:
        proc = subprocess.run(
            [sys.executable, "-c", snippet],
            env={"REDIS_URL": url, "REDIS_PASSWORD": pw},
            capture_output=True,
            text=True,
            check=True,
        )
        assert proc.stdout.strip() == expected


def test_dep7_frontend_dockerfile_and_nginx_edge_hardening():
    dockerfile = (REPO_ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    nginx = (REPO_ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")

    assert "FROM nginxinc/nginx-unprivileged:1.28-alpine" in dockerfile
    assert "FROM nginx:alpine" not in dockerfile
    assert "EXPOSE 8080" in dockerfile
    assert "http://127.0.0.1:8080/health" in dockerfile

    assert "listen 8080;" in nginx
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in nginx
    assert "$proxy_add_x_forwarded_for" not in nginx
    assert nginx.count("frame-src 'self' blob:;") >= 3


# ---------------------------------------------------------------------------
# DEP-7-06: Cryptographic Workflow-Run Binding & Opt-In Signed Tags
# ---------------------------------------------------------------------------


def test_dep7_06_release_workflow_binding_and_signed_tags():
    wf = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "REQUIRE_SIGNED_TAGS: ${{ vars.REQUIRE_SIGNED_TAGS || 'false' }}" in wf
    assert 'select(.path == ".github/workflows/ci.yml")' in wf
    assert 'select(.event == "push" or .event == "workflow_dispatch")' in wf
    assert "actions/runs/$CI_RUN_ID/attempts/$CI_RUN_ATTEMPT/jobs" in wf
    assert '"ci_workflow_run_id": "${CI_RUN_ID}"' not in wf  # built safely via jq -n
    assert "ci_workflow_run_id: $ci_workflow_run_id" in wf
    assert "ci_workflow_run_attempt: $ci_workflow_run_attempt" in wf
    assert "ci_workflow_event: $ci_workflow_event" in wf
    assert "ci_job_ids: $ci_job_ids" in wf
    assert "tag_signature_verified: $tag_signature_verified" in wf
    assert "tag_verification_method: $tag_verification_method" in wf
    assert "jq -n" in wf
    assert '--arg sha "$TARGET_SHA"' in wf
    assert "repos/$REPO/git/tags/$TAG_OBJ_SHA" in wf
    assert "REQUIRE_SIGNED_TAGS=true but tag $TAG is not cryptographically verified" in wf

    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "Validate Docker Compose dev and production overlays" in ci
    assert "host_ip" in ci
    assert "MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true alembic upgrade head" in ci
    assert 'grep -q "horizon_targets"' in ci


def test_run_migrations_on_startup_false_honored_in_development(monkeypatch):
    from unittest.mock import patch
    from app import main as app_main

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("RUN_MIGRATIONS_ON_STARTUP", "false")
    with patch("alembic.command.upgrade") as mock_upgrade:
        app_main._run_database_setup()
    mock_upgrade.assert_not_called()


def test_wave16_downgrade_offline_sql_safe(monkeypatch, capsys):
    pg_url = "postgresql://mineopt:pass@127.0.0.1:5432/mineopt_pro"
    monkeypatch.setenv("DATABASE_URL", pg_url)
    cfg = _make_alembic_cfg(pg_url)
    command.downgrade(cfg, "a7b1c2d3e4f5:f6a0d1e5b4c7", sql=True)
    out = capsys.readouterr().out
    assert "ALTER TABLE schedule_run_requests" in out
    assert "demand_fulfillments" in out
    assert "demand_schedules" in out


def test_dep7_05_docs_runbook_and_security_policy():
    runbook = (REPO_ROOT / "docs" / "OPERATIONS_RUNBOOK.md").read_text(encoding="utf-8")
    security = (REPO_ROOT / "SECURITY.md").read_text(encoding="utf-8")

    assert "docker-compose.prod.yml" in runbook
    assert "pg_dump" in runbook
    assert "pg_restore" in runbook
    assert "MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true" in runbook
    assert "REQUIRE_SIGNED_TAGS=true" in runbook

    assert "Path=/" in security
    assert "Path=/auth" not in security
    assert "X-Forwarded-For" in security
    assert "REQUIRE_SIGNED_TAGS=true" in security


# ---------------------------------------------------------------------------
# SIX-08: Fail-Closed Non-Destructive Migrations by Default
# ---------------------------------------------------------------------------


def test_six08_wave16_fails_closed_on_orphans_by_default(tmp_path, monkeypatch):
    db_path = tmp_path / "w16_strict.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.delenv("MINEOPT_MIGRATION_STRICT", raising=False)
    monkeypatch.delenv("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", raising=False)
    cfg = _make_alembic_cfg(db_url)

    command.upgrade(cfg, "f6a0d1e5b4c7")
    eng = sa.create_engine(db_url)
    site_id = str(uuid.uuid4())
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO sites (site_id, name, time_zone) VALUES (:s, 'W16 Site', 'UTC')"),
            {"s": site_id},
        )
        conn.execute(
            text(
                "INSERT INTO demand_schedules (demand_id, site_id, product_id, product_name, period_id, min_tonnes, max_tonnes) "
                "VALUES ('dem-orphan-1', :s, 'prod-1', 'Thermal Coal', 'missing-period-id', 10.0, 20.0)"
            ),
            {"s": site_id},
        )
    eng.dispose()

    with pytest.raises(RuntimeError, match="dem-orphan-1"):
        command.upgrade(cfg, "a7b1c2d3e4f5")

    monkeypatch.setenv("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", "true")
    command.upgrade(cfg, "a7b1c2d3e4f5")

    eng2 = sa.create_engine(db_url)
    with eng2.connect() as conn:
        pid = conn.execute(
            text("SELECT period_id FROM demand_schedules WHERE demand_id = 'dem-orphan-1'")
        ).scalar()
        assert pid is None
    eng2.dispose()


def test_six08_wave17_fails_closed_on_duplicate_horizon_targets(tmp_path, monkeypatch):
    db_path = tmp_path / "w17_dup.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.delenv("MINEOPT_MIGRATION_STRICT", raising=False)
    monkeypatch.delenv("MINEOPT_MIGRATION_QUARANTINE", raising=False)
    monkeypatch.delenv("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", raising=False)
    cfg = _make_alembic_cfg(db_url)

    command.upgrade(cfg, "a7b1c2d3e4f5")
    eng = sa.create_engine(db_url)
    site_id = str(uuid.uuid4())
    cal_id = str(uuid.uuid4())
    p_id = str(uuid.uuid4())
    h_id = str(uuid.uuid4())
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO sites (site_id, name, time_zone) VALUES (:s, 'W17 Site', 'UTC')"),
            {"s": site_id},
        )
        conn.execute(
            text(
                "INSERT INTO calendars (calendar_id, site_id, name, is_default, fiscal_year_start_month, week_start_day, timezone) "
                "VALUES (:c, :s, 'Cal', 1, 1, 0, 'UTC')"
            ),
            {"c": cal_id, "s": site_id},
        )
        conn.execute(
            text(
                "INSERT INTO periods (period_id, calendar_id, name, start_datetime, end_datetime) "
                "VALUES (:p, :c, 'P1', :st, :en)"
            ),
            {"p": p_id, "c": cal_id, "st": datetime(2026, 1, 1), "en": datetime(2026, 2, 1)},
        )
        conn.execute(
            text(
                "INSERT INTO planning_horizons (horizon_id, site_id, name, granularity, start_date, end_date) "
                "VALUES (:h, :s, 'H1', 'month', :st, :en)"
            ),
            {"h": h_id, "s": site_id, "st": datetime(2026, 1, 1), "en": datetime(2026, 12, 31)},
        )
        conn.execute(
            text(
                "INSERT INTO horizon_targets (target_id, horizon_id, period_id, target_ore_tonnes) "
                "VALUES ('t-001', :h, :p, 100.0), ('t-002', :h, :p, 200.0)"
            ),
            {"h": h_id, "p": p_id},
        )
    eng.dispose()

    with pytest.raises(RuntimeError, match="horizon_targets"):
        command.upgrade(cfg, "b8c2d3e4f5a6")

    monkeypatch.setenv("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", "true")
    command.upgrade(cfg, "b8c2d3e4f5a6")

    eng2 = sa.create_engine(db_url)
    with eng2.connect() as conn:
        rows = conn.execute(
            text("SELECT target_id FROM horizon_targets WHERE target_id IN ('t-001', 't-002')")
        ).fetchall()
        assert [r[0] for r in rows] == ["t-002"]
    eng2.dispose()


# ---------------------------------------------------------------------------
# Hypothesis Property Tests
# ---------------------------------------------------------------------------


class _NestedFinitePayload(FiniteBaseModel):
    data: dict[str, Any]


@settings(max_examples=40, deadline=None)
@given(
    bad_val=st.sampled_from([float("nan"), float("inf"), float("-inf")]),
    depth=st.integers(min_value=0, max_value=3),
    key=st.text(alphabet="abcxyz", min_size=1, max_size=6),
)
def test_prop_finite_base_model_rejects_nested_non_finite(bad_val: float, depth: int, key: str):
    nested: Any = bad_val
    for i in range(depth):
        nested = [nested] if (i % 2 == 0) else {f"k{i}": nested}
    with pytest.raises(ValidationError):
        _NestedFinitePayload(data={key: nested})


@settings(max_examples=40, deadline=None)
@given(
    a=st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False),
    b=st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False),
)
def test_prop_finite_base_model_accepts_finite(a: float, b: float):
    m = _NestedFinitePayload(data={"a": a, "nested": [b, {"x": a + b}]})
    assert m.data["a"] == a


@settings(max_examples=40, deadline=None)
@given(
    r1=st.floats(min_value=-0.25, max_value=1.0, allow_nan=False, allow_infinity=False),
    gap=st.floats(min_value=0.02, max_value=0.5, allow_nan=False, allow_infinity=False),
    scale=st.floats(min_value=10.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
)
def test_prop_irr_exact_quadratic_root(r1: float, gap: float, scale: float):
    r2 = r1 + gap
    y1 = 1.0 + r1
    y2 = 1.0 + r2
    cashflows = [-scale, scale * (y1 + y2), -scale * y1 * y2]
    irr_pct, status = _compute_irr_detailed(cashflows, periods_per_year=1.0)
    assert irr_pct is not None
    assert status in ("converged", "multiple_roots")
    r = irr_pct / 100.0
    npv = sum(cf / ((1.0 + r) ** i) for i, cf in enumerate(cashflows))
    assert abs(npv) <= 1e-4 * scale, f"Residual NPV {npv} too large for cashflows={cashflows}, r={r}"


@settings(max_examples=40, deadline=None)
@given(
    width=st.floats(min_value=20.0, max_value=200.0, allow_nan=False, allow_infinity=False),
    height=st.floats(min_value=20.0, max_value=200.0, allow_nan=False, allow_infinity=False),
    hx1=st.floats(min_value=0.1, max_value=0.45, allow_nan=False, allow_infinity=False),
    hy1=st.floats(min_value=0.1, max_value=0.45, allow_nan=False, allow_infinity=False),
    hw=st.floats(min_value=0.1, max_value=0.4, allow_nan=False, allow_infinity=False),
    hh=st.floats(min_value=0.1, max_value=0.4, allow_nan=False, allow_infinity=False),
)
def test_prop_net_polygon_area_invariants_with_overlapping_holes(
    width: float, height: float, hx1: float, hy1: float, hw: float, hh: float
):
    outer = [(0.0, 0.0, 0.0), (width, 0.0, 0.0), (width, height, 0.0), (0.0, height, 0.0)]
    x0, y0 = width * hx1, height * hy1
    x1, y1 = x0 + width * hw, y0 + height * hh
    hole1 = [(x0, y0, 0.0), (x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0)]
    # Distinct second hole partially overlapping hole1 (shifted by 40% of width/height)
    dx, dy = (x1 - x0) * 0.4, (y1 - y0) * 0.4
    hole2 = [(x0 + dx, y0 + dy, 0.0), (x1 + dx, y0 + dy, 0.0), (x1 + dx, y1 + dy, 0.0), (x0 + dx, y1 + dy, 0.0)]

    gross1, ha1, net1 = CADStringService._net_polygon_areas(outer, [hole1])
    gross2, ha2, net2 = CADStringService._net_polygon_areas(outer, [hole1, hole2])

    p_out = Polygon([(p[0], p[1]) for p in outer])
    p_h1 = Polygon([(p[0], p[1]) for p in hole1])
    p_h2 = Polygon([(p[0], p[1]) for p in hole2])
    expected_net2 = p_out.difference(p_h1.union(p_h2)).area

    assert 0.0 <= net1 <= gross1 + 1e-9
    assert 0.0 <= net2 <= net1 + 1e-9
    assert math.isclose(gross1, width * height, rel_tol=1e-9)
    assert math.isclose(net2, expected_net2, abs_tol=1e-6)
    assert math.isclose(ha1, p_out.intersection(p_h1).area, abs_tol=1e-6)
    assert math.isclose(ha2, gross2 - expected_net2, abs_tol=1e-6)
    # Double-subtraction would strictly underestimate net2 whenever hole1 & hole2 overlap
    naive_double = gross2 - p_out.intersection(p_h1).area - p_out.intersection(p_h2).area
    assert net2 > naive_double + 1e-6


@settings(max_examples=40, deadline=None)
@given(
    w=st.floats(min_value=40.0, max_value=120.0, allow_nan=False, allow_infinity=False),
    h=st.floats(min_value=40.0, max_value=120.0, allow_nan=False, allow_infinity=False),
    cut_fx=st.floats(min_value=0.25, max_value=0.75, allow_nan=False, allow_infinity=False),
    cut_fy=st.floats(min_value=0.25, max_value=0.75, allow_nan=False, allow_infinity=False),
)
def test_prop_cdt_floor_cap_watertight_on_concave_l_polygons(
    w: float, h: float, cut_fx: float, cut_fy: float
):
    cx, cy = w * cut_fx, h * cut_fy
    ring_3d = [
        (0.0, 0.0, 80.0),
        (w, 0.0, 80.0),
        (w, cy, 80.0),
        (cx, cy, 80.0),
        (cx, h, 80.0),
        (0.0, h, 80.0),
    ]
    extra_verts, tris = PitDesignService._tessellate_floor_terrain_conforming(ring_3d)
    all_verts = list(ring_3d) + extra_verts
    tri_area = 0.0
    for i0, i1, i2 in tris:
        ax, ay = all_verts[i0][0], all_verts[i0][1]
        bx, by = all_verts[i1][0], all_verts[i1][1]
        cx_, cy_ = all_verts[i2][0], all_verts[i2][1]
        tri_area += 0.5 * abs((bx - ax) * (cy_ - ay) - (cx_ - ax) * (by - ay))

    expected_area = Polygon([(p[0], p[1]) for p in ring_3d]).area
    assert expected_area > 0.0
    assert (tri_area / expected_area) >= 0.999
    # Verify manifold watertightness: no undirected edge appears more than twice
    edge_counts: dict[tuple[int, int], int] = {}
    for i0, i1, i2 in tris:
        for a, b in ((i0, i1), (i1, i2), (i2, i0)):
            ek = (a, b) if a < b else (b, a)
            edge_counts[ek] = edge_counts.get(ek, 0) + 1
    assert all(c in (1, 2) for c in edge_counts.values()), f"Non-manifold edges: {edge_counts}"


# ---------------------------------------------------------------------------
# 500-Block 4D Playback & EOP Performance Benchmark
# ---------------------------------------------------------------------------


def test_benchmark_500_block_playback_4d_and_eop_surface():
    with SessionLocal() as db:
        sfx = uuid.uuid4().hex[:6]
        site = Site(site_id=f"w38-bm-{sfx}", name="Benchmark 500 Mine")
        db.add(site)
        db.flush()

        surf_svc = SurfaceService(db)
        xs = np.linspace(0.0, 500.0, 26)
        ys = np.linspace(0.0, 400.0, 21)
        grid = np.full((len(ys), len(xs)), 100.0, dtype=float)
        tin = surf_svc.create_tin_from_grid(
            grid, x_origin=0.0, y_origin=0.0, cell_size=20.0, name="BenchTopo", surface_type="terrain"
        )
        surf_svc.save_surface(tin, site.site_id, source_type="survey", source_reference="bm.xyz")

        cal = Calendar(site_id=site.site_id, name="Monthly", is_default=True)
        db.add(cal)
        db.flush()
        periods = []
        base_dt = datetime(2026, 1, 1)
        for i in range(4):
            p = Period(
                calendar_id=cal.calendar_id,
                name=f"M{i + 1}",
                start_datetime=base_dt + timedelta(days=30 * i),
                end_datetime=base_dt + timedelta(days=30 * (i + 1)),
                duration_hours=720.0,
                working_hours=600.0,
                is_working_period=True,
            )
            periods.append(p)
        db.add_all(periods)
        db.flush()

        mt_coal = MaterialType(site_id=site.site_id, name="Thermal Coal", category="Coal")
        res = Resource(site_id=site.site_id, name="EX-BM", resource_type="Excavator", base_rate=1000.0)
        sv = ScheduleVersion(site_id=site.site_id, name="BM 500", status="Draft")
        db.add_all([mt_coal, res, sv])
        db.flush()

        areas = []
        tasks = []
        for row in range(20):
            for col in range(25):
                idx = row * 25 + col
                x0 = 10.0 + col * 18.0
                y0 = 10.0 + row * 18.0
                area = ActivityArea(
                    site_id=site.site_id,
                    name=f"B-{idx:03d}",
                    bench_level="B100",
                    elevation_rl=100.0,
                    geometry={
                        "polygon": [[x0, y0], [x0 + 16.0, y0], [x0 + 16.0, y0 + 16.0], [x0, y0 + 16.0]],
                        "top_rl": 100.0,
                        "bottom_rl": 88.0,
                    },
                    slice_states=[{"slice_index": 0, "tonnes": 1000.0, "is_coal": True}],
                )
                areas.append(area)
        db.add_all(areas)
        db.flush()

        for idx, area in enumerate(areas):
            p_idx = idx % 4
            qty = 1000.0 if (idx % 2 == 0) else 500.0
            tasks.append(
                Task(
                    schedule_version_id=sv.version_id,
                    activity_area_id=area.area_id,
                    period_id=periods[p_idx].period_id,
                    resource_id=res.resource_id,
                    material_type_id=mt_coal.material_type_id,
                    planned_quantity=qty,
                    status="Scheduled",
                    kpi_tags={"is_coal": True, "slice_index": 0},
                )
            )
        db.add_all(tasks)
        db.commit()

        pb_svc = Playback4DService(db)
        t0 = time.perf_counter()
        pb = pb_svc.build_playback_4d(sv.version_id)
        t1 = time.perf_counter()
        assert len(pb["areas"]) == 500
        assert len(pb["period_frames"]) == 4

        eop = pb_svc.build_eop_surface(sv.version_id, periods[3].period_id)
        t2 = time.perf_counter()

        pb_elapsed = t1 - t0
        eop_elapsed = t2 - t1
        assert pb_elapsed < 15.0, f"500-block playback_4d too slow: {pb_elapsed:.2f}s"
        assert eop_elapsed < 25.0, f"500-block build_eop_surface too slow: {eop_elapsed:.2f}s"
        assert len(eop["vertices"]) > 0 and len(eop["triangles"]) > 0
        # Verify exact mined fraction for even (1.0) vs odd (0.5) blocks at final period
        final_states = pb["period_frames"][3]["area_states"]
        assert math.isclose(final_states[areas[0].area_id]["mined_fraction"], 1.0, abs_tol=1e-4)
        assert math.isclose(final_states[areas[1].area_id]["mined_fraction"], 0.5, abs_tol=1e-4)
        assert math.isclose(final_states[areas[1].area_id]["current_top_rl"], 94.0, abs_tol=1e-3)
