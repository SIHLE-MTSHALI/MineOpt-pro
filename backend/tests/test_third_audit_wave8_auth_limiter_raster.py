"""Third Deep Audit — Wave 8 (v2.20.0): Cookie-only Refresh & Expired-Access Logout
(SEC-05), Atomic DB Rate Limiter & Redis Retry Cooldown (SEC-06 / DEL-01), and
Staging-First Raster Validation with Unified 50M/16384/16 Limits (SEC-07).
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading
import time
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.domain.models_core import AuthRateLimitEvent, Site
from app.main import app
from app.services.raster_service import (
    RasterService,
    _MAX_IMAGE_DIM,
    _MAX_IMAGE_PIXELS,
    validate_untrusted_image_bytes,
)
from app.services.security import AuthRateLimiter


@pytest.fixture
def w8_client(tmp_path):
    db_file = tmp_path / "w8.db"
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


def test_sec05_cookie_only_refresh_and_expired_access_logout(w8_client):
    client, _ = w8_client
    reg = client.post("/auth/register", json={"username": "w8user1", "password": "StrongPassword!123"})
    assert reg.status_code == 201

    login = client.post("/auth/token", data={"username": "w8user1", "password": "StrongPassword!123"})
    assert login.status_code == 200
    assert "refresh_token" not in login.json()
    cookie_val = login.cookies.get("mineopt_refresh_token")
    assert cookie_val

    # JSON-body refresh fallback MUST be rejected without cookie
    client_no_cookie = TestClient(app)
    no_cookie_ref = client_no_cookie.post("/auth/token/refresh", json={"refresh_token": cookie_val})
    assert no_cookie_ref.status_code == 401
    # Sixth Audit Wave 24: cookie-less refresh must return 401 without emitting Set-Cookie deletion headers.
    assert "set-cookie" not in {k.lower() for k in no_cookie_ref.headers.keys()}

    # Expired/invalid access token logout with valid cookie MUST still revoke the session & clear cookie!
    out = client.post(
        "/auth/logout",
        headers={"Authorization": "Bearer expired.invalid.jwt"},
    )
    assert out.status_code == 200
    assert "mineopt_refresh_token=" in out.headers.get("set-cookie", "")

    # Reusing the revoked cookie MUST fail with 401
    after = client.post(
        "/auth/token/refresh",
        headers={"Cookie": f"mineopt_refresh_token={cookie_val}"},
    )
    assert after.status_code == 401


def test_sec06_del01_redis_retry_cooldown_atomic_db_and_global_prune(tmp_path, monkeypatch):
    rl = AuthRateLimiter()
    monkeypatch.setenv("DISABLE_AUTH_RATE_LIMIT", "false")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6399/0")

    # Redis connection failure MUST set a retry cooldown instead of permanent None caching
    assert rl._get_redis() is None
    assert rl._redis_next_retry_at > time.monotonic()

    db_file = tmp_path / "rl.db"
    engine = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False, "timeout": 10}
    )
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    # Seed stale row under a different key -> periodic global prune removes it!
    with SessionLocal() as db:
        db.add(
            AuthRateLimitEvent(
                rate_key="stale:old",
                created_at=datetime.now(timezone.utc) - timedelta(hours=3),
            )
        )
        db.commit()

    # Concurrent threads hammering check_and_record with max_events=3 MUST allow at most 3
    monkeypatch.delenv("REDIS_URL", raising=False)
    allowed = []
    rejected = []
    lock = threading.Lock()

    def worker():
        with SessionLocal() as s:
            try:
                rl.check_and_record("ip:10.0.0.1", max_events=3, window_seconds=60, db=s)
                with lock:
                    allowed.append(1)
            except Exception:
                with lock:
                    rejected.append(1)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(allowed) == 3
    assert len(rejected) == 5

    # Stale row from unrelated key was pruned globally
    with SessionLocal() as db:
        assert db.query(AuthRateLimitEvent).filter_by(rate_key="stale:old").count() == 0
    engine.dispose()


def test_sec07_raster_limits_and_staging_cleanup(tmp_path):
    assert _MAX_IMAGE_DIM == 16384
    assert _MAX_IMAGE_PIXELS == 50_000_000

    # Disallowed extension rejected upfront
    with pytest.raises(ValueError, match="Unsupported raster extension"):
        validate_untrusted_image_bytes(b"hello", ".exe")

    # Bad TIFF magic rejected upfront
    with pytest.raises(ValueError, match="TIFF signature"):
        validate_untrusted_image_bytes(b"NOTATIFF1234", ".tif")

    # Invalid raster payload leaves ZERO persisted files in storage_root/<site_id>/
    db_file = tmp_path / "r.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        db.add(Site(site_id="w8-s", name="S"))
        db.commit()
        svc = RasterService(db)
        with pytest.raises((ValueError, Exception)):
            svc.ingest_raster_overlay(
                db=db,
                site_id="w8-s",
                storage_root=tmp_path / "rasters",
                filename="evil.tif",
                raw_bytes=b"II*\x00CORRUPTED_TRUNCATED_BYTES",
            )
    site_dir = tmp_path / "rasters" / "w8-s"
    assert not site_dir.exists() or list(site_dir.iterdir()) == []
    engine.dispose()
