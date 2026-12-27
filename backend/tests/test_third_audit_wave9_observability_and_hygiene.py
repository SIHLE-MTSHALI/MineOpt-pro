"""Third Deep Audit — Wave 9 (v2.21.0): CI/Release Provenance, Base Compose Posture,
Multi-Worker Observability, Prometheus /health/metrics & Version Hygiene (SEC-08).
"""

import json
from pathlib import Path
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.services.observability import increment_metric, render_prometheus_metrics, reset_metrics
from app.version import APP_VERSION

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def w9_client(tmp_path):
    db_file = tmp_path / "w9.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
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


def test_sec08_ci_release_compose_and_version_hygiene():
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "ruff==" in ci_text
    assert "mypy==" in ci_text
    assert "pip-audit==" in ci_text
    assert "uv==0.14.0" in ci_text
    assert "uv pip compile" in ci_text

    rel_text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "contents: read" in rel_text
    assert "check-runs" in rel_text
    assert "Required ci.yml workflow and check runs" in rel_text

    compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "POSTGRES_PASSWORD:-" not in compose_text
    assert 'ALLOW_PUBLIC_REGISTRATION: "false"' in compose_text
    assert "POSTGRES_PASSWORD:?" in compose_text
    assert "SECRET_KEY:?" in compose_text

    pkg = json.loads((REPO_ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert pkg["version"] == APP_VERSION


def test_prometheus_metrics_endpoint_admin_gated(w9_client):
    client, TestingSessionLocal = w9_client
    reset_metrics()
    increment_metric("solver_infeasible_total", 2)

    # Unauthenticated -> 401
    assert client.get("/health/metrics").status_code == 401

    # Non-admin -> 403
    client.post("/auth/register", json={"username": "w9user", "password": "StrongPassword!123"})
    tok = client.post("/auth/token", data={"username": "w9user", "password": "StrongPassword!123"}).json()["access_token"]
    assert client.get("/health/metrics", headers={"Authorization": f"Bearer {tok}"}).status_code == 403

    # Admin -> 200 Prometheus text format
    from tests.conftest import grant_role_in_db

    grant_role_in_db(TestingSessionLocal, "w9user", "admin")
    tok_adm = client.post("/auth/token", data={"username": "w9user", "password": "StrongPassword!123"}).json()["access_token"]
    resp = client.get("/health/metrics", headers={"Authorization": f"Bearer {tok_adm}"})
    assert resp.status_code == 200
    assert "text/plain" in resp.headers.get("content-type", "")
    assert "mineopt_solver_infeasible_total 2" in resp.text
    assert "mineopt_solver_infeasible_total 2" in render_prometheus_metrics()
