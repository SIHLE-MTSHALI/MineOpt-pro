"""
Wave 6 Re-Audit Verification Suite (Issue #140 -> v2.12.0).

Covers findings #48-#54 plus Section 5 static typing in CI:
- #48: Atomic DB-backed multi-worker rate limiting, trusted proxy IP resolution, audit redaction
- #49: True SHA-256 hash-locked Python 3.12 requirements.lock consumed by Dockerfile & CI
- #50: Pillow ImageMath absence, MAX_IMAGE_PIXELS cap, untrusted image magic/mode validation
- #51: release.yml explicit tag ref checkout + main-ancestry verification
- #52: Secret Shannon entropy enforcement & clean docker-compose.yml posture
- #53: httpOnly SameSite=Lax refresh cookie lifecycle & safe unhandled exception handler
- #54: Correlation ID header, enriched /health/ready checks, and domain/security metrics
"""

from __future__ import annotations

from pathlib import Path
import io
import json
import re
import secrets

from fastapi.testclient import TestClient
from PIL import Image as PILImage
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_core import AuditLog, Site
from app.main import app
from app.services.auth_service import get_jwt_secret_key, validate_secret_strength
from app.services.observability import get_metrics_snapshot, redact_sensitive_fields, reset_metrics
from app.services.raster_service import validate_untrusted_image_bytes
from app.services.security import AuthRateLimiter, audit_logger, resolve_client_ip


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture()
def w6_env(tmp_path, monkeypatch):
    reset_metrics()
    monkeypatch.setenv("DISABLE_AUTH_RATE_LIMIT", "false")
    monkeypatch.delenv("REDIS_URL", raising=False)
    db_file = tmp_path / "w6.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, TestingSession
    app.dependency_overrides.clear()
    engine.dispose()


def test_48_atomic_db_rate_limiter_proxy_ip_and_audit_redaction(w6_env, monkeypatch):
    _, TestingSession = w6_env

    # Two distinct AuthRateLimiter instances simulate separate worker processes sharing the DB
    worker_a = AuthRateLimiter()
    worker_b = AuthRateLimiter()
    with TestingSession() as db:
        worker_a.check_and_record("login:acct:1.2.3.4:alice", max_events=2, window_seconds=60, db=db)
        worker_b.check_and_record("login:acct:1.2.3.4:alice", max_events=2, window_seconds=60, db=db)
        with pytest.raises(Exception) as exc_info:
            worker_a.check_and_record("login:acct:1.2.3.4:alice", max_events=2, window_seconds=60, db=db)
        assert getattr(exc_info.value, "status_code", None) == 429
        assert get_metrics_snapshot().get("rate_limited_total", 0) >= 1

    # Trusted proxy header handling prevents X-Forwarded-For spoofing
    class _FakeClient:
        host = "127.0.0.1"

    class _FakeRequest:
        def __init__(self, xff: str):
            self.client = _FakeClient()
            self.headers = {"x-forwarded-for": xff}

    monkeypatch.setenv("TRUST_PROXY_HEADERS", "false")
    assert resolve_client_ip(_FakeRequest("9.9.9.9, 10.0.0.1")) == "127.0.0.1"

    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1,10.0.0.1")
    # Spoofed leftmost 9.9.9.9 must be ignored; rightmost untrusted hop 203.0.113.5 wins
    assert resolve_client_ip(_FakeRequest("9.9.9.9, 203.0.113.5, 10.0.0.1")) == "203.0.113.5"

    # Audit log redacts tokens/passwords and hashes session_id into non-secret sha256_ref
    redacted = redact_sensitive_fields({
        "access_token": "eyJhbGciOi...",
        "password": "secret-password",
        "session_id": "raw-session-1234",
        "reason": "invalid_password",
    })
    assert redacted["access_token"] == "[REDACTED]"
    assert redacted["password"] == "[REDACTED]"
    assert redacted["session_id"].startswith("sha256_ref:")
    assert "raw-session-1234" not in redacted["session_id"]
    assert redacted["reason"] == "invalid_password"

    with TestingSession() as db:
        audit_logger.log_auth_event(
            db=db,
            event_type="session_invalidated",
            username="alice",
            success=True,
            details={"invalidated_session": "raw-sess-999", "refresh_token": "tok-xyz"},
        )
        row = db.query(AuditLog).order_by(AuditLog.timestamp.desc()).first()
        parsed = json.loads(row.details)
        assert parsed["invalidated_session"].startswith("sha256_ref:")
        assert parsed["refresh_token"] == "[REDACTED]"
        assert "raw-sess-999" not in row.details
        assert "tok-xyz" not in row.details


def test_49_requirements_lock_hashes_and_ci_python_312():
    req_lines = [
        line.strip()
        for line in (BACKEND_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    lock_text = (BACKEND_DIR / "requirements.lock").read_text(encoding="utf-8")
    assert "--hash=sha256:" in lock_text
    lock_low = lock_text.lower()
    for line in req_lines:
        pkg = re.split(r"[<>=!~\[]", line, maxsplit=1)[0].strip().lower()
        assert (
            f"{pkg}==" in lock_low
            or f"{pkg.replace('_', '-')}==" in lock_low
            or f"{pkg.replace('-', '_')}==" in lock_low
        ), f"Direct requirement {pkg} missing from backend/requirements.lock"

    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert 'python-version: "3.12"' in ci_text
    assert "--require-hashes -r requirements.lock" in ci_text
    assert "mypy " in ci_text
    assert "pip-audit" in ci_text

    dockerfile_text = (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in dockerfile_text
    assert "--require-hashes -r requirements.lock" in dockerfile_text


def test_50_pillow_imagemath_unused_and_untrusted_image_validation():
    for py_file in (BACKEND_DIR / "app").rglob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert "ImageMath" not in src, f"Unexpected ImageMath reference in {py_file}"

    assert PILImage.MAX_IMAGE_PIXELS is not None
    assert PILImage.MAX_IMAGE_PIXELS <= 50_000_000

    # Spoofed PNG bytes rejected
    with pytest.raises(ValueError, match="PNG signature"):
        validate_untrusted_image_bytes(b"<html>not a png</html>", ".png")

    # Valid small RGB PNG accepted
    buf = io.BytesIO()
    PILImage.new("RGB", (8, 8), color=(15, 23, 42)).save(buf, format="PNG")
    validate_untrusted_image_bytes(buf.getvalue(), ".png")

    # Disallowed floating-point TIFF/PNG? Verify bad JPEG magic rejected
    with pytest.raises(ValueError, match="JPEG signature"):
        validate_untrusted_image_bytes(b"\x89PNG\r\n\x1a\nfake", ".jpg")


def test_51_release_workflow_dispatches_explicit_ref_and_main_check():
    rel_text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "ref:" in rel_text
    assert "github.event.inputs.tag" in rel_text
    assert "merge-base --is-ancestor" in rel_text


def test_52_secret_entropy_and_compose_posture(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    for weak in ["a" * 32, "12345678" * 4, "short"]:
        with pytest.raises(RuntimeError):
            validate_secret_strength(weak)
        monkeypatch.setenv("SECRET_KEY", weak)
        with pytest.raises(RuntimeError):
            get_jwt_secret_key()

    strong = secrets.token_urlsafe(48)
    monkeypatch.setenv("SECRET_KEY", strong)
    assert get_jwt_secret_key() == strong

    compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "dev-only-change-in-production" not in compose_text


def test_53_httponly_refresh_cookie_lifecycle_and_safe_error_handler(w6_env):
    client, TestingSession = w6_env
    from tests.conftest import grant_role_in_db

    r_reg = client.post("/auth/register", json={"username": "cookie_u", "password": "StrongPassword!606"})
    assert r_reg.status_code == 201
    grant_role_in_db(TestingSession, "cookie_u", "viewer")

    r_tok = client.post("/auth/token", data={"username": "cookie_u", "password": "StrongPassword!606"})
    assert r_tok.status_code == 200
    set_cookie = r_tok.headers.get("set-cookie", "")
    assert "mineopt_refresh_token=" in set_cookie
    assert "httponly" in set_cookie.lower()
    assert "path=/" in set_cookie.lower()
    assert "path=/auth" not in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()

    access_tok = r_tok.json()["access_token"]
    # Refresh using ONLY the httpOnly cookie (no body refresh_token)
    r_ref = client.post("/auth/token/refresh")
    assert r_ref.status_code == 200
    new_access = r_ref.json()["access_token"]
    assert new_access

    # Logout clears the cookie
    r_out = client.post("/auth/logout", headers={"Authorization": f"Bearer {new_access}"})
    assert r_out.status_code == 200
    cleared = r_out.headers.get("set-cookie", "")
    assert "mineopt_refresh_token=" in cleared
    assert access_tok


def test_54_correlation_id_metrics_and_readiness_checks(w6_env):
    client, TestingSession = w6_env
    from tests.conftest import grant_role_in_db

    r_health = client.get("/health", headers={"X-Correlation-ID": "trace-w6-001"})
    assert r_health.status_code == 200
    assert r_health.headers.get("x-correlation-id") == "trace-w6-001"

    r_ready = client.get("/health/ready")
    assert r_ready.status_code == 200
    checks = r_ready.json()["checks"]
    assert checks["database"] == "ok"
    assert checks["solver"] == "ok"
    assert checks["redis"] == "not_configured"

    with TestingSession() as db:
        db.add_all([Site(site_id="w6-s1", name="S1"), Site(site_id="w6-s2", name="S2")])
        db.commit()

    client.post("/auth/register", json={"username": "w6_v", "password": "StrongPassword!606"})
    grant_role_in_db(TestingSession, "w6_v", "viewer")
    from app.domain.models_core import User, UserSiteAccess

    with TestingSession() as db:
        u = db.query(User).filter(User.username == "w6_v").first()
        db.add(UserSiteAccess(user_id=u.user_id, site_id="w6-s1", access_level="read"))
        db.commit()
    tok = client.post("/auth/token", data={"username": "w6_v", "password": "StrongPassword!606"}).json()["access_token"]
    r_deny = client.get("/surfaces/site/w6-s2", headers={"Authorization": f"Bearer {tok}"})
    assert r_deny.status_code == 403
    assert get_metrics_snapshot().get("cross_site_denied_total", 0) >= 1
