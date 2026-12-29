"""Wave 39 (v2.50.0) — Container integrity (DEP-8-01..05/07), migration hygiene,
offline --sql downgrade (e1f5a6b7c8d9), CLI production safety, Nginx edge & release.yml.
"""

from __future__ import annotations

from datetime import datetime
import pathlib
import re
import subprocess
import sys
import uuid

from alembic import command
from alembic.config import Config
import pytest
import sqlalchemy as sa
from sqlalchemy import text

from app import cli, database
from app.version import APP_VERSION, _read_version


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"


def _make_alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_dep8_01_version_single_source_and_fail_loud(tmp_path):
    # Container layout (/app/VERSION)
    container_ver = tmp_path / "container" / "VERSION"
    container_ver.parent.mkdir(parents=True)
    container_ver.write_text("9.8.7\n", encoding="utf-8")
    assert _read_version(candidates=(container_ver,), env_override="") == "9.8.7"

    # Explicit env override works
    assert _read_version(candidates=(tmp_path / "missing",), env_override="3.4.5") == "3.4.5"

    # Missing/empty VERSION must raise RuntimeError (no silent 2.1.0 fallback)
    with pytest.raises(RuntimeError, match="VERSION file not found"):
        _read_version(candidates=(tmp_path / "missing",), env_override="")

    empty_ver = tmp_path / "empty_VERSION"
    empty_ver.write_text("   \n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="VERSION file not found"):
        _read_version(candidates=(empty_ver,), env_override="")

    # health_router must reuse single APP_VERSION object (no split-brain env override)
    from app.routers import health_router
    assert health_router.APP_VERSION == APP_VERSION

    # Backend Dockerfile copies repo VERSION from repo root context
    df = (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY VERSION /app/VERSION" in df
    assert "COPY backend/requirements.lock ." in df
    assert "timeout=5" in df
    assert "127.0.0.1:8000/health/ready" in df

    dev_compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "context: ." in dev_compose
    assert "dockerfile: backend/Dockerfile" in dev_compose


def test_dep8_02_dockerignore_completeness():
    root_di = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "!VERSION" in root_di
    assert "!backend/" in root_di
    assert "backend/.venv/" in root_di
    assert "backend/.hypothesis/" in root_di
    assert "backend/**/*.db*" in root_di
    assert "backend/**/.env*" in root_di

    fe_di = (REPO_ROOT / "frontend" / ".dockerignore").read_text(encoding="utf-8")
    for entry in ("node_modules/", "dist/", ".env*"):
        assert entry in fe_di

    be_di = (BACKEND_DIR / ".dockerignore").read_text(encoding="utf-8")
    for entry in (".venv/", "venv/", ".hypothesis/", ".mypy_cache/", ".ruff_cache/", "*.db*", ".env*"):
        assert entry in be_di


def test_dep8_03_entrypoint_postgres_url_encoding():
    ep_bytes = (BACKEND_DIR / "docker-entrypoint.sh").read_bytes()
    assert b"\r" not in ep_bytes
    ep = ep_bytes.decode("utf-8")
    m = re.search(r"DATABASE_URL=\"\$\(python -c '\n(.*?)\n'\)\"", ep, re.DOTALL)
    assert m, "Missing inline DATABASE_URL URL-encoding block"
    snippet = m.group(1)

    proc = subprocess.run(
        [sys.executable, "-c", snippet],
        env={
            "POSTGRES_HOST": "postgres",
            "POSTGRES_PORT": "5432",
            "POSTGRES_USER": "mine@opt",
            "POSTGRES_PASSWORD": "p@ss:word/a#b?c%20!",
            "POSTGRES_DB": "mineopt_pro",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert (
        proc.stdout.strip()
        == "postgresql://mine%40opt:p%40ss%3Aword%2Fa%23b%3Fc%2520%21@postgres:5432/mineopt_pro"
    )

    # IPv6 host bracket handling
    proc_v6 = subprocess.run(
        [sys.executable, "-c", snippet],
        env={"POSTGRES_HOST": "::1", "POSTGRES_PASSWORD": "pw"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc_v6.stdout.strip() == "postgresql://mineopt:pw@[::1]:5432/mineopt_pro"


def test_dep8_05_database_url_normalization_and_validation():
    assert database._normalize_db_url("  POSTGRES://u:p@h:5432/db  ").startswith("postgresql")
    assert database._normalize_db_url("  SQLITE:///tmp/a.db  ") == "SQLITE:///tmp/a.db"

    with pytest.raises(RuntimeError, match="PostgreSQL DATABASE_URL"):
        database.validate_database_config(env="production", db_url="   ")
    with pytest.raises(RuntimeError, match="PostgreSQL DATABASE_URL"):
        database.validate_database_config(env="production", db_url="sqlite:///foo.db")
    with pytest.raises(RuntimeError, match="PostgreSQL DATABASE_URL"):
        database.validate_database_config(env="production", db_url="mysql://u:p@h/db")
    database.validate_database_config(env="production", db_url="postgresql://u:p@h/db")
    database.validate_database_config(env="production", db_url="postgres://u:p@h/db")

    db_src = (BACKEND_DIR / "app" / "database.py").read_text(encoding="utf-8")
    assert 'DB_POOL_SIZE", 5' in db_src
    assert 'DB_MAX_OVERFLOW", 10' in db_src
    assert 'DB_POOL_RECYCLE", 1800' in db_src


def test_dep8_04_quarantine_and_strict_false_aliases_removed(tmp_path, monkeypatch):
    # Wave 16 ignores MINEOPT_MIGRATION_STRICT=false
    db16 = tmp_path / "w16_alias.db"
    url16 = f"sqlite:///{db16.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url16)
    monkeypatch.setenv("MINEOPT_MIGRATION_STRICT", "false")
    monkeypatch.delenv("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", raising=False)
    cfg16 = _make_alembic_cfg(url16)
    command.upgrade(cfg16, "f6a0d1e5b4c7")
    eng = sa.create_engine(url16)
    sid = str(uuid.uuid4())
    with eng.begin() as conn:
        conn.execute(text("INSERT INTO sites (site_id, name, time_zone) VALUES (:s, 'S', 'UTC')"), {"s": sid})
        conn.execute(
            text(
                "INSERT INTO demand_schedules (demand_id, site_id, product_id, product_name, period_id, min_tonnes, max_tonnes) "
                "VALUES ('d-orphan', :s, 'p1', 'Coal', 'missing-p', 1.0, 2.0)"
            ),
            {"s": sid},
        )
    eng.dispose()
    with pytest.raises(RuntimeError, match="MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true"):
        command.upgrade(cfg16, "a7b1c2d3e4f5")

    # Wave 17 ignores MINEOPT_MIGRATION_QUARANTINE=true and MINEOPT_MIGRATION_STRICT=false
    db17 = tmp_path / "w17_alias.db"
    url17 = f"sqlite:///{db17.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url17)
    monkeypatch.setenv("MINEOPT_MIGRATION_QUARANTINE", "true")
    monkeypatch.setenv("MINEOPT_MIGRATION_STRICT", "false")
    monkeypatch.delenv("MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE", raising=False)
    cfg17 = _make_alembic_cfg(url17)
    command.upgrade(cfg17, "a7b1c2d3e4f5")
    eng2 = sa.create_engine(url17)
    with eng2.begin() as conn:
        conn.execute(text("INSERT INTO sites (site_id, name, time_zone) VALUES (:s, 'S2', 'UTC')"), {"s": sid})
        conn.execute(
            text(
                "INSERT INTO calendars (calendar_id, site_id, name, is_default, fiscal_year_start_month, week_start_day, timezone) "
                "VALUES ('c1', :s, 'Cal', 1, 1, 0, 'UTC')"
            ),
            {"s": sid},
        )
        conn.execute(
            text(
                "INSERT INTO periods (period_id, calendar_id, name, start_datetime, end_datetime) "
                "VALUES ('p1', 'c1', 'P1', :st, :en)"
            ),
            {"st": datetime(2026, 1, 1), "en": datetime(2026, 2, 1)},
        )
        conn.execute(
            text(
                "INSERT INTO planning_horizons (horizon_id, site_id, name, granularity, start_date, end_date) "
                "VALUES ('h1', :s, 'H1', 'month', :st, :en)"
            ),
            {"s": sid, "st": datetime(2026, 1, 1), "en": datetime(2026, 12, 31)},
        )
        conn.execute(
            text(
                "INSERT INTO horizon_targets (target_id, horizon_id, period_id, target_ore_tonnes) "
                "VALUES ('t1', 'h1', 'p1', 10.0), ('t2', 'h1', 'p1', 20.0)"
            )
        )
    eng2.dispose()
    with pytest.raises(RuntimeError, match="MINEOPT_MIGRATION_ALLOW_DESTRUCTIVE=true"):
        command.upgrade(cfg17, "b8c2d3e4f5a6")


def test_wave23_offline_sql_downgrade_emits_drops(monkeypatch, capsys):
    pg_url = "postgresql://mineopt:pw@127.0.0.1:5432/mineopt_pro"
    monkeypatch.setenv("DATABASE_URL", pg_url)
    cfg = _make_alembic_cfg(pg_url)
    command.downgrade(cfg, "e1f5a6b7c8d9:d0e4f5a6b7c8", sql=True)
    out = capsys.readouterr().out
    assert "DROP INDEX ix_tasks_schedule_version_id" in out
    assert "DROP INDEX ix_surfaces_site_id" in out
    assert "ck_periods_valid_bounds" in out


def test_cli_production_guards_and_password_policy(monkeypatch):
    from unittest.mock import patch

    monkeypatch.setenv("ENVIRONMENT", "production")
    with patch.object(cli.Base.metadata, "create_all") as mock_create_all:
        cli._ensure_dev_schema()
    mock_create_all.assert_not_called()

    cli_src = (BACKEND_DIR / "app" / "cli.py").read_text(encoding="utf-8")
    assert 'isolation_level="AUTOCOMMIT"' in cli_src
    assert "--password-stdin" in cli_src

    import argparse
    ns_short = argparse.Namespace(password="short", password_stdin=False)
    with pytest.raises(ValueError, match="at least 8 characters"):
        cli._resolve_admin_password(ns_short)


def test_nginx_and_release_ci_wave39_hardening():
    nginx = (REPO_ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert "server_tokens off;" in nginx
    assert "application/json" in nginx
    assert "image/svg+xml" in nginx
    assert "map $http_upgrade $connection_upgrade" in nginx
    assert "map $http_x_forwarded_proto $forwarded_proto" in nginx
    assert 'proxy_set_header X-Forwarded-Proto $forwarded_proto;' in nginx
    assert 'Cache-Control "no-cache" always;' in nginx
    # No server-level add_header duplicating onto /api/
    before_loc = nginx.split("location /health", 1)[0]
    assert "add_header" not in before_loc

    rel = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert '"container-smoke"' in rel
    assert "$MANIFEST_DIR/VERSION" in rel
    assert 'check-runs?per_page=100' in rel
    assert "($ids | length) != 4" in rel

    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "container-smoke:" in ci
    assert "docker compose build" in ci
    assert "weasyprint" in ci
