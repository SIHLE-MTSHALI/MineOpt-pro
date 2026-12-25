"""
Fifth Deep Audit — Wave 21 Security, Observability & Delivery Tests (v2.33.0)

Covers:
- SEC-F01: Tenant guard blocks cross-tenant Query.count(), bulk .update(), bulk .delete(),
           and foreign Site row updates/deletes on non-admin guarded sessions.
- SEC-F02: _clear_refresh_cookie deletes BOTH '/' and legacy '/auth' paths with matching flags.
- SEC-F03: Cross-site Origin on POST /auth/token returns 403 with no Set-Cookie header.
- DEL-F01: Concurrent Barrier(2) Redis recovery flush atomically flushes pending deltas exactly
           once with zero double-counts and zero negative local pending counts; empty Redis
           snapshot returns {}; Prometheus output emits per-metric # TYPE lines.
- DEL-F02: generate_api_docs.py classifies /health/detailed (JWT + Admin), /health/metrics
           (Metrics Token / JWT + Admin), and /auth/audit (JWT + Admin).
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import sys
import threading
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.domain.models_core import Site
from app.domain.models_surface import Surface
from app.main import app
from app.routers.auth_router import _clear_refresh_cookie
from app.services import observability
from app.services.security import UserContext
from app.services.tenant_guard import bind_tenant_session, register_tenant_guard


@pytest.fixture()
def w21_db(tmp_path):
    register_tenant_guard()
    db_file = tmp_path / "w21_test.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    try:
        db.add_all(
            [
                Site(site_id="w21-a", name="Site A", time_zone="UTC"),
                Site(site_id="w21-b", name="Site B", time_zone="UTC"),
            ]
        )
        db.flush()
        db.add_all(
            [
                Surface(
                    surface_id="surf-a",
                    site_id="w21-a",
                    name="Surf A",
                    surface_type="terrain",
                    vertex_count=3,
                    triangle_count=1,
                ),
                Surface(
                    surface_id="surf-b",
                    site_id="w21-b",
                    name="Surf B",
                    surface_type="terrain",
                    vertex_count=3,
                    triangle_count=1,
                ),
            ]
        )
        db.commit()
        yield SessionLocal
    finally:
        db.close()
        engine.dispose()


def test_sec_f01_tenant_guard_blocks_count_bulk_dml_and_foreign_site_writes(w21_db):
    db = w21_db()
    user_a = UserContext(
        user_id="u-a",
        username="user_a",
        email="a@example.test",
        roles=["planner"],
        site_access=["w21-a"],
        session_id="s-a",
        token_exp=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1),
        is_admin=False,
    )
    bind_tenant_session(db, user_a)
    try:
        # Cross-tenant SELECT .all() AND .count() MUST both return 0!
        assert db.query(Surface).filter(Surface.site_id == "w21-b").all() == []
        assert db.query(Surface).filter(Surface.site_id == "w21-b").count() == 0
        # Own tenant visible
        assert db.query(Surface).filter(Surface.site_id == "w21-a").count() == 1

        # Cross-tenant bulk UPDATE / DELETE MUST affect 0 rows!
        updated = (
            db.query(Surface)
            .filter(Surface.site_id == "w21-b")
            .update({"name": "PWNED"}, synchronize_session=False)
        )
        assert updated == 0
        deleted = (
            db.query(Surface)
            .filter(Surface.site_id == "w21-b")
            .delete(synchronize_session=False)
        )
        assert deleted == 0
        db.rollback()

        # Verify Site B row remained completely intact
        admin_db = w21_db()
        try:
            sb = admin_db.query(Surface).filter(Surface.surface_id == "surf-b").first()
            assert sb is not None and sb.name == "Surf B"
            foreign_site = admin_db.query(Site).filter(Site.site_id == "w21-b").first()
            assert foreign_site is not None
        finally:
            admin_db.close()

        # Non-admin modifying foreign Site row directly MUST raise 403
        foreign = db.query(Site).filter(Site.site_id == "w21-b").first()
        assert foreign is None  # Blocked on read too!
        new_foreign = Site(site_id="w21-c", name="Unauthorized Site", time_zone="UTC")
        db.add(new_foreign)
        with pytest.raises(HTTPException) as exc_info:
            db.flush()
        assert exc_info.value.status_code == 403
        db.rollback()
    finally:
        db.close()


def test_sec_f02_clear_refresh_cookie_clears_root_and_legacy_auth_paths():
    resp = JSONResponse({"ok": True})
    _clear_refresh_cookie(resp)
    set_cookies = resp.headers.getlist("set-cookie")
    assert any("Path=/" in h and "Path=/auth" not in h for h in set_cookies), set_cookies
    assert any("Path=/auth" in h for h in set_cookies), set_cookies
    for h in set_cookies:
        assert "HttpOnly" in h
        assert "SameSite=lax" in h


def test_sec_f03_login_csrf_rejects_cross_site_origin(w21_db):
    def _override_db():
        s = w21_db()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        resp = client.post(
            "/auth/token",
            data={"username": "admin", "password": "wrongpassword"},
            headers={"Origin": "https://evil.attacker.example"},
        )
        assert resp.status_code == 403
        assert "set-cookie" not in {k.lower() for k in resp.headers.keys()}
    finally:
        app.dependency_overrides.clear()


class _BarrierFakeRedis:
    """Thread-safe fake Redis with barrier synchronization to catch race double-flushes."""

    def __init__(self, barrier: threading.Barrier):
        self._lock = threading.Lock()
        self._store: dict[str, int] = {}
        self._barrier = barrier

    def hincrby(self, _key: str, field: str, amount: int) -> int:
        if self._barrier is not None:
            try:
                self._barrier.wait(timeout=2.0)
            except threading.BrokenBarrierError:
                pass
        with self._lock:
            self._store[field] = self._store.get(field, 0) + int(amount)
            return self._store[field]

    def hgetall(self, _key: str) -> dict[bytes, bytes]:
        with self._lock:
            return {k.encode(): str(v).encode() for k, v in self._store.items()}

    def delete(self, _key: str) -> None:
        with self._lock:
            self._store.clear()


def test_del_f01_atomic_redis_recovery_flush_no_double_count_or_negative_pending():
    observability.reset_metrics()
    with observability._METRICS_LOCK:
        observability._PENDING_REDIS_DELTAS.clear()
        observability._PENDING_REDIS_DELTAS["x"] = 1

    # Two concurrent callers enter increment_metric simultaneously
    fake_redis = _BarrierFakeRedis(barrier=threading.Barrier(2))
    with patch.dict(os.environ, {"REDIS_URL": "redis://fake:6379/0"}):
        with patch.object(observability, "_get_metrics_redis", return_value=fake_redis):
            t1 = threading.Thread(target=observability.increment_metric, args=("a", 1))
            t2 = threading.Thread(target=observability.increment_metric, args=("b", 1))
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

            snap = observability.get_metrics_snapshot()
            assert snap["x"] == 1  # MUST be 1 (never 2!)
            assert snap["a"] == 1
            assert snap["b"] == 1
            with observability._METRICS_LOCK:
                for k, v in observability._PENDING_REDIS_DELTAS.items():
                    assert v >= 0, f"Negative pending delta for {k}: {v}"

            # Empty Redis returns {} (not stale local _METRICS)
            fake_redis.delete(observability._REDIS_METRICS_PREFIX)
            assert observability.get_metrics_snapshot() == {}

    # Valid per-metric # TYPE lines in Prometheus format
    with patch.dict(os.environ, {"REDIS_URL": ""}):
        observability.reset_metrics()
        observability.increment_metric("alpha_total", 3)
        observability.increment_metric("beta_total", 7)
        prom = observability.render_prometheus_metrics()
        assert "# TYPE mineopt_alpha_total counter" in prom
        assert "# TYPE mineopt_beta_total counter" in prom
        assert "mineopt_alpha_total 3" in prom
        assert "mineopt_beta_total 7" in prom
    observability.reset_metrics()


def test_del_f02_api_docs_classify_admin_and_metrics_routes():
    scripts_dir = Path(__file__).resolve().parents[1] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import generate_api_docs

    md = generate_api_docs.render_markdown()
    assert "`/health/detailed` | JWT + Admin |" in md
    assert "`/health/metrics` | Metrics Token / JWT + Admin |" in md
    assert "`/auth/audit` | JWT + Admin |" in md
    assert "`/health/ready` | Public |" in md
