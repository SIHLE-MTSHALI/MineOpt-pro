"""
API Endpoint Tests — Authenticated Release Candidate Endpoints.
"""

import os
import sys
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from app.database import Base, get_db
from app.main import app


@pytest.fixture(scope="module")
def db_setup(tmp_path_factory):
    db_file = tmp_path_factory.mktemp("api_test_db") / "test_api.db"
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
    yield TestingSessionLocal
    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


@pytest.fixture(scope="module")
def client(db_setup):
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def auth_headers(client):
    username = f"planner_{uuid.uuid4().hex[:8]}"
    password = "StrongTestPassword123!"
    reg = client.post(
        "/auth/register",
        json={"username": username, "password": password, "email": f"{username}@example.com"},
    )
    assert reg.status_code == 201
    tok = client.post(
        "/auth/token",
        data={"username": username, "password": password},
    )
    assert tok.status_code == 200
    token = tok.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


class TestHealthCheck:
    def test_root_check(self, client):
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        from app.version import APP_VERSION
        assert data["version"] == APP_VERSION

    def test_liveness_check(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"


class TestConfigRouter:
    def test_get_sites(self, client, auth_headers):
        response = client.get("/config/sites", headers=auth_headers)
        assert response.status_code == 200
        assert isinstance(response.json(), list)

    def test_get_material_types(self, client, auth_headers):
        response = client.get("/config/material-types", headers=auth_headers)
        assert response.status_code == 200


class TestCalendarRouter:
    def test_get_calendars(self, client, auth_headers):
        response = client.get("/calendar/calendars", headers=auth_headers)
        assert response.status_code == 200
        assert isinstance(response.json(), list)


class TestScheduleRouter:
    def test_get_schedules(self, client, auth_headers):
        response = client.get("/schedule/versions", headers=auth_headers)
        assert response.status_code == 200
        assert isinstance(response.json(), list)


class TestOptimizationRouter:
    def test_get_optimization_status(self, client, auth_headers):
        response = client.get("/optimization/status/run-001", headers=auth_headers)
        assert response.status_code in (200, 404)


class TestQualityRouter:
    def test_get_quality_fields(self, client, auth_headers):
        response = client.get("/quality/fields", headers=auth_headers)
        assert response.status_code == 200
        assert isinstance(response.json(), (list, dict))

    def test_calculate_blend(self, client, auth_headers):
        payload = {
            "sources": [
                {"tonnes": 1000, "quality": {"CV": 22.0, "Ash": 12.0}},
                {"tonnes": 1000, "quality": {"CV": 24.0, "Ash": 10.0}},
            ]
        }
        response = client.post("/quality/calculate-blend", json=payload, headers=auth_headers)
        assert response.status_code in (200, 422)


class TestStockpileRouter:
    def test_get_stockpiles(self, client, auth_headers):
        response = client.get("/stockpiles", headers=auth_headers)
        assert response.status_code == 200
        assert isinstance(response.json(), list)


class TestReportingRouter:
    def test_get_report_types(self, client, auth_headers):
        response = client.get("/reporting/types", headers=auth_headers)
        assert response.status_code == 200
        assert "report_types" in response.json()


class TestErrorHandling:
    def test_invalid_endpoint(self, client, auth_headers):
        response = client.get("/invalid/endpoint/that/does/not/exist", headers=auth_headers)
        assert response.status_code == 404
