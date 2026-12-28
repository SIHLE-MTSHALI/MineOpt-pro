"""Sixth Deep Audit Wave 23 (v2.34.0) tests: PostgreSQL migration parity, preflights & runtime traps."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import pathlib
import subprocess
import sys
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
import sqlalchemy as sa
from sqlalchemy import text
from starlette.requests import Request


BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent
VERSIONS_DIR = BACKEND_DIR / "migrations" / "versions"


def _make_alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_no_sqlite_rowid_in_any_migration():
    """SIX-01: No migration file may use SQLite-only rowid in executable code/SQL strings."""
    import ast

    offenders = []
    for path in sorted(VERSIONS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=path.name)
        docstring_nodes = set()
        if tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant):
            docstring_nodes.add(tree.body[0].value)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                    docstring_nodes.add(node.body[0].value)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node not in docstring_nodes:
                if "rowid" in node.value.lower():
                    offenders.append(f"{path.name}:{node.lineno}: {node.value[:80]!r}")
            elif isinstance(node, ast.Name) and "rowid" in node.id.lower():
                offenders.append(f"{path.name}:{node.lineno}: {node.id}")
    assert not offenders, f"SQLite-only rowid found in migrations: {offenders}"


def test_offline_postgresql_upgrade_sql_contains_no_rowid():
    """SIX-01: Offline PostgreSQL SQL compilation succeeds cleanly without rowid."""
    env = os.environ.copy()
    env["DATABASE_URL"] = "postgresql+psycopg2://offline@localhost:5432/mineopt"
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"PG offline SQL failed:\n{proc.stderr}"
    assert "rowid" not in proc.stdout.lower()
    assert "uq_horizon_target_horizon_period" in proc.stdout
    assert "excl_periods_no_overlap" in proc.stdout
    assert "ck_periods_valid_bounds" in proc.stdout
    assert "TIMESTAMPTZ" in proc.stdout.upper() or "TIME ZONE" in proc.stdout.upper()


def test_database_url_normalization_for_sqlalchemy_21():
    """Ensure postgresql:// and postgres:// normalize to postgresql+psycopg2:// when psycopg v3 is absent."""
    from app.database import _normalize_db_url

    assert _normalize_db_url("postgres://offline@host/db").startswith("postgresql+psycopg2://")
    assert _normalize_db_url("postgresql://offline@host/db").startswith("postgresql+psycopg2://")
    assert _normalize_db_url("sqlite:///./test.db") == "sqlite:///./test.db"


def test_wave17_portable_dedupe_and_wave23_round_trip_sqlite(tmp_path, monkeypatch):
    """SIX-01/08/NEW-05/07/10: Upgrade with duplicate horizon_targets & full downgrade/upgrade round-trip."""
    db_path = tmp_path / "wave23_test.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    cfg = _make_alembic_cfg(db_url)

    command.upgrade(cfg, "f6a0d1e5b4c7")
    eng = sa.create_engine(db_url)
    site_id = str(uuid.uuid4())
    cal_id = str(uuid.uuid4())
    p1 = str(uuid.uuid4())
    h_id = str(uuid.uuid4())
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO sites (site_id, name, time_zone) VALUES (:s, 'Site', 'UTC')"),
            {"s": site_id},
        )
        conn.execute(
            text(
                "INSERT INTO calendars (calendar_id, site_id, name, is_default, fiscal_year_start_month, week_start_day, timezone) "
                "VALUES (:c, :s, 'Cal', 0, 1, 0, 'UTC')"
            ),
            {"c": cal_id, "s": site_id},
        )
        conn.execute(
            text(
                "INSERT INTO periods (period_id, calendar_id, name, start_datetime, end_datetime) "
                "VALUES (:p, :c, 'P1', :st, :en)"
            ),
            {"p": p1, "c": cal_id, "st": datetime(2026, 1, 1), "en": datetime(2026, 1, 2)},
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
            {"h": h_id, "p": p1},
        )

    monkeypatch.delenv("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", raising=False)
    monkeypatch.delenv("MINEOPT_MIGRATION_QUARANTINE", raising=False)
    monkeypatch.delenv("MINEOPT_MIGRATION_STRICT", raising=False)
    with pytest.raises(RuntimeError, match="horizon_targets"):
        command.upgrade(cfg, "head")

    monkeypatch.setenv("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", "true")
    command.upgrade(cfg, "head")
    with eng.connect() as conn:
        kept = conn.execute(
            text("SELECT target_id FROM horizon_targets WHERE target_id IN ('t-001', 't-002')")
        ).fetchall()
        assert [r[0] for r in kept] == ["t-002"]

        # Verify zero-duration period is blocked by ck_periods_valid_bounds
        with pytest.raises(sa.exc.IntegrityError):
            with eng.begin() as tx:
                tx.execute(
                    text(
                        "INSERT INTO periods (period_id, calendar_id, name, start_datetime, end_datetime) "
                        "VALUES ('p-zero', :c, 'Zero', :t, :t)"
                    ),
                    {"c": cal_id, "t": datetime(2026, 2, 1)},
                )

        # Verify new FK indexes exist
        insp = sa.inspect(eng)
        task_idxs = {i["name"] for i in insp.get_indexes("tasks")}
        assert "ix_tasks_schedule_version_id" in task_idxs
        assert "ix_tasks_period_id" in task_idxs
        surf_idxs = {i["name"] for i in insp.get_indexes("surfaces")}
        assert "ix_surfaces_site_id" in surf_idxs

        # Insert a NULL-horizon run request to verify Wave 16 downgrade safety (NEW-05)
        conn_id = str(uuid.uuid4())
    with eng.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO schedule_run_requests (request_id, site_id, schedule_type, "
                "horizon_start_period, horizon_end_period, run_initiated_by) "
                "VALUES (:rid, :s, 'fast_pass', NULL, NULL, 'tester')"
            ),
            {"rid": conn_id, "s": site_id},
        )

    eng.dispose()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


def test_wave17_preflight_rejects_invalid_leave_window(tmp_path, monkeypatch):
    """SIX-08: Wave 17 preflight fails cleanly with actionable error on inverted leave windows."""
    db_path = tmp_path / "wave17_dirty.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.delenv("MINEOPT_MIGRATION_QUARANTINE", raising=False)
    cfg = _make_alembic_cfg(db_url)

    command.upgrade(cfg, "a7b1c2d3e4f5")
    eng = sa.create_engine(db_url)
    site_id = str(uuid.uuid4())
    now = datetime(2026, 3, 1, 8, 0)
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO sites (site_id, name, time_zone) VALUES (:s, 'Site', 'UTC')"),
            {"s": site_id},
        )
        conn.execute(
            text(
                "INSERT INTO leave_maintenance_windows "
                "(window_id, site_id, target_type, target_id, start_datetime, end_datetime) "
                "VALUES ('bad-win-1', :s, 'personnel', 'p1', :st, :en)"
            ),
            {"s": site_id, "st": now, "en": now - timedelta(hours=2)},
        )
    eng.dispose()

    with pytest.raises(RuntimeError, match="bad-win-1"):
        command.upgrade(cfg, "b8c2d3e4f5a6")


def test_correlation_id_does_not_leak_after_request():
    """NEW-19: correlation_id_var must reset back to empty string after each HTTP request."""
    from app.main import app
    from app.services.observability import get_correlation_id

    client = TestClient(app)
    res = client.get("/health", headers={"X-Correlation-ID": "test-corr-id-12345"})
    assert res.status_code == 200
    assert res.headers["X-Correlation-ID"] == "test-corr-id-12345"
    assert get_correlation_id() == ""


def test_readiness_closes_redis_client_and_checks_auth_config(monkeypatch):
    """NEW-18 & NEW-20: /health/ready closes Redis client and reports auth_config status."""
    import sys as _sys
    import types
    from app.main import app

    closed = {"count": 0}

    class _FakeRedis:
        def ping(self):
            return True

        def close(self):
            closed["count"] += 1

    fake_mod = types.ModuleType("redis")
    fake_mod.from_url = lambda *a, **kw: _FakeRedis()
    monkeypatch.setitem(_sys.modules, "redis", fake_mod)
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")

    client = TestClient(app)
    res = client.get("/health/ready")
    assert res.status_code == 200
    data = res.json()
    assert data["checks"]["redis"] == "ok"
    assert data["checks"]["auth_config"] == "ok"
    assert closed["count"] == 1


def test_resolve_client_ip_supports_cidr(monkeypatch):
    """NEW-17: TRUSTED_PROXY_IPS supports CIDR ranges for Docker bridge networks."""
    from app.services.security import resolve_client_ip

    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1,172.16.0.0/12")

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(b"x-forwarded-for", b"203.0.113.42, 172.18.0.5")],
        "client": ("172.18.0.5", 12345),
        "scheme": "http",
        "server": ("testserver", 80),
    }
    req = Request(scope)
    assert resolve_client_ip(req) == "203.0.113.42"


def test_cookie_secure_flag_respects_explicit_override(monkeypatch):
    """NEW-20: Default Secure=True in production, explicit COOKIE_SECURE=false overrides for local HTTP Compose."""
    from app.routers.auth_router import _cookie_secure_flag

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    assert _cookie_secure_flag() is True

    monkeypatch.setenv("COOKIE_SECURE", "false")
    assert _cookie_secure_flag() is False

    monkeypatch.setenv("COOKIE_SECURE", "true")
    assert _cookie_secure_flag() is True


def test_requirements_lock_has_no_local_path_leaks_and_entrypoint_is_lf():
    """Sanitized requirements.lock and Unix LF docker-entrypoint.sh."""
    lock_txt = (BACKEND_DIR / "requirements.lock").read_text(encoding="utf-8")
    assert "--hash=sha256:" in lock_txt
    for forbidden in ("Sihle", "C:\\Users", "C:/Users", "scratch\\"):
        assert forbidden not in lock_txt, f"Local path leak in requirements.lock: {forbidden}"

    ep_bytes = (BACKEND_DIR / "docker-entrypoint.sh").read_bytes()
    assert b"\r" not in ep_bytes, "docker-entrypoint.sh must use LF line endings"
    assert b"exec uvicorn" in ep_bytes
    assert b"--with-lock" in ep_bytes
