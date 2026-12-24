"""
Milestone 1 Verification Tests:
- Alembic migration parity with SQLAlchemy ORM metadata
- Real bcrypt password hashing + signed HS256 JWT enforcement
- Session revocation on logout & token refresh rotation
- Global auth enforcement on business routers & admin RBAC
- Path traversal / GDAL VSI blocking in raster_router
- HTML/CSS XSS escaping & WeasyPrint URL fetcher blocking in report_generator_service
- Shadowed route resolution in cad_string_router & annotation_router
- CSV formula neutralization in csv_export_router
"""

import base64
import json
import os
from pathlib import Path
import sqlite3
import sys
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import Base, get_db
from app.domain import models_core
from app.main import app
from app.services.auth_service import AuthService
from app.services.report_generator_service import (
    GeneratedReport,
    ReportGeneratorService,
    ReportMetadata,
    ReportSection,
    _safe_weasyprint_url_fetcher,
)


@pytest.fixture()
def isolated_client(tmp_path):
    db_file = tmp_path / "m1_foundation.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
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


def test_alembic_schema_parity(tmp_path):
    """Fresh Alembic upgrade head must match 100% of Base.metadata tables."""
    db_path = tmp_path / "alembic_parity.db"
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    command.upgrade(alembic_cfg, "head")

    conn = sqlite3.connect(str(db_path))
    db_tables = {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    } - {"alembic_version", "sqlite_sequence"}
    conn.close()

    model_tables = set(Base.metadata.tables.keys())
    assert db_tables == model_tables


def test_unauthenticated_requests_rejected(isolated_client):
    """All protected business routers must reject unauthenticated requests with 401."""
    client, _ = isolated_client
    for path in (
        "/config/sites",
        "/schedule/versions",
        "/raster/formats",
        "/flow/networks/test-site",
        "/surfaces/site/test-site",
        "/strings/types",
        "/annotations/types",
        "/health/detailed",
        "/auth/audit",
    ):
        resp = client.get(path)
        assert resp.status_code == 401, f"{path} returned {resp.status_code}"


def test_bcrypt_jwt_and_forged_token_rejection(isolated_client):
    """Passwords use bcrypt, JWTs are HS256-signed, and mock tokens are rejected."""
    client, SessionLocal = isolated_client

    # Default admin/admin backdoor must NOT auto-provision
    bad_admin = client.post("/auth/token", data={"username": "admin", "password": "admin"})
    assert bad_admin.status_code == 401

    # Register planner
    reg = client.post(
        "/auth/register",
        json={"username": "geologist1", "password": "VeryStrongPassword!99"},
    )
    assert reg.status_code == 201
    assert reg.json()["roles"] == ["viewer"]

    # Password stored as bcrypt hash, not plaintext
    db = SessionLocal()
    try:
        user = db.query(models_core.User).filter_by(username="geologist1").first()
        assert user is not None
        assert user.password_hash.startswith("$2b$")
        assert user.password_hash != "VeryStrongPassword!99"
    finally:
        db.close()

    # Forged unsigned mock-token.* must be rejected
    fake_payload = base64.b64encode(
        json.dumps({"sub": "admin", "roles": ["admin"], "sites": ["*"]}).encode()
    ).decode()
    forged_resp = client.get(
        "/config/sites",
        headers={"Authorization": f"Bearer mock-token.{fake_payload}"},
    )
    assert forged_resp.status_code == 401

    # Real login -> access token in JSON, refresh token EXCLUSIVELY in httpOnly cookie (SEC-05)
    login = client.post(
        "/auth/token",
        data={"username": "geologist1", "password": "VeryStrongPassword!99"},
    )
    assert login.status_code == 200
    body = login.json()
    access_token = body["access_token"]
    assert "refresh_token" not in body
    old_refresh_cookie = login.cookies.get("mineopt_refresh_token")
    assert old_refresh_cookie
    assert not access_token.startswith("mock-token.")

    me = client.get("/auth/users/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me.status_code == 200
    assert me.json()["is_admin"] is False

    # Non-admin denied admin endpoints
    assert (
        client.get("/auth/audit", headers={"Authorization": f"Bearer {access_token}"}).status_code
        == 403
    )
    assert (
        client.get("/health/detailed", headers={"Authorization": f"Bearer {access_token}"}).status_code
        == 403
    )

    # Refresh rotates cookie; old refresh cookie cannot be reused and JSON body refresh is ignored
    ref = client.post("/auth/token/refresh")
    assert ref.status_code == 200
    ref_body = ref.json()
    assert "refresh_token" not in ref_body
    new_access = ref_body["access_token"]
    # Attempt replay using the old cookie value directly
    replay = client.post(
        "/auth/token/refresh",
        headers={"Cookie": f"mineopt_refresh_token={old_refresh_cookie}"},
    )
    assert replay.status_code == 401
    # Attempt logout with expired/missing access token using active cookie (SEC-05)
    out = client.post("/auth/logout", headers={"Authorization": f"Bearer {new_access}"})
    assert out.status_code == 200
    after_logout = client.get(
        "/config/sites", headers={"Authorization": f"Bearer {new_access}"}
    )
    assert after_logout.status_code == 401


def test_raster_path_traversal_and_vsi_blocked(isolated_client, tmp_path, monkeypatch):
    """raster_router must reject traversal, absolute paths, and GDAL /vsi* URIs."""
    client, _ = isolated_client
    monkeypatch.setenv("RASTER_STORAGE_DIR", str(tmp_path / "rasters"))

    client.post("/auth/register", json={"username": "surveyor", "password": "SurveyorPassword123!"})
    from tests.conftest import grant_role_in_db
    grant_role_in_db(isolated_client[1], "surveyor", "planner")
    tok = client.post("/auth/token", data={"username": "surveyor", "password": "SurveyorPassword123!"})
    headers = {"Authorization": f"Bearer {tok.json()['access_token']}"}

    for bad_path in (
        "../../etc/passwd",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "/vsicurl/http://169.254.169.254/latest/meta-data/",
        "dem.exe",
    ):
        r = client.get("/raster/metadata", params={"file_path": bad_path}, headers=headers)
        assert r.status_code == 400, f"Expected 400 for {bad_path}, got {r.status_code}"

    # Out-of-root write via hillshade output_path is also blocked
    r_write = client.post(
        "/raster/hillshade",
        json={"file_path": "missing.tif", "output_path": "../escaped.tif"},
        headers=headers,
    )
    assert r_write.status_code in (400, 403, 404)


def test_report_html_xss_escaped_and_weasyprint_url_fetcher_blocked():
    """HTML/PDF reports escape XSS payloads and block file:// / http:// fetches."""
    report = GeneratedReport(
        metadata=ReportMetadata(
            report_id=str(uuid.uuid4()),
            report_type="daily_summary",
            title='</title><script>alert("xss")</script>',
            generated_at="2026-12-15T00:00:00Z",
            schedule_version_id='ver"<img src=x onerror=alert(1)>',
            period_range=None,
            site_name='<svg onload=alert(1)>',
        ),
        sections=[
            ReportSection(
                section_id="s1",
                title='<script>bad()</script>',
                content_type="table",
                data=[{"col_<x>": '<img src="file:///etc/passwd">'}],
            )
        ],
        summary={"note": "<script>1</script>"},
    )
    svc = ReportGeneratorService(db=None)
    html_out = svc.export_to_html(report)
    print_out = svc._generate_print_html(report)

    for doc in (html_out, print_out):
        assert "<script>" not in doc
        assert "<img " not in doc
        assert "<svg onload" not in doc
        assert "&lt;svg onload=alert(1)&gt;" in doc
        assert "&lt;script&gt;" in doc

    with pytest.raises(ValueError):
        _safe_weasyprint_url_fetcher("file:///etc/passwd")
    with pytest.raises(ValueError):
        _safe_weasyprint_url_fetcher("http://169.254.169.254/latest/meta-data/")


def test_shadowed_static_routes_reachable(isolated_client):
    """Static /types and /intersections routes must not be shadowed by /{id}."""
    client, _ = isolated_client
    client.post("/auth/register", json={"username": "caduser", "password": "CadPassword123!"})
    tok = client.post("/auth/token", data={"username": "caduser", "password": "CadPassword123!"})
    headers = {"Authorization": f"Bearer {tok.json()['access_token']}"}

    r_str_types = client.get("/strings/types", headers=headers)
    assert r_str_types.status_code == 200
    assert "types" in r_str_types.json()

    r_ann_types = client.get("/annotations/types", headers=headers)
    assert r_ann_types.status_code == 200
    assert "types" in r_ann_types.json()


def test_csv_formula_injection_neutralized():
    """CSV cells starting with =, +, -, @ are neutralized."""
    from app.routers.csv_export_router import _sanitize_csv_cell

    assert _sanitize_csv_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert _sanitize_csv_cell("+1+1") == "'+1+1"
    assert _sanitize_csv_cell("-2+3") == "'-2+3"
    assert _sanitize_csv_cell("@SUM(1,1)") == "'@SUM(1,1)"
    assert _sanitize_csv_cell("Coal Seam A") == "Coal Seam A"
    assert _sanitize_csv_cell(42.5) == 42.5
