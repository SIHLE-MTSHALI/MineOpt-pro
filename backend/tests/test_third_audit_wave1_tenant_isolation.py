"""Third Deep Audit — Wave 1 (v2.13.0): Fail-Closed Model-Level Tenant Isolation tests.

Covers SEC-01, SEC-02, SEC-03, SEC-04, S-1 (raster paths), S-2 (flow from/to),
S-3 (batch boreholes, default_site_id, calendars list), and the SQLAlchemy
startup ownership graph + dynamic before_flush all-FK guard.
"""

import datetime
import json
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain import (
    Activity,
    BoreholeCollar,
    CADAnnotation,
    CADString,
    Calendar,
    FlowNetwork,
    FlowNode,
    PlanningHorizon,
    Resource,
    ScheduleVersion,
    Site,
    Surface,
    User,
    UserSiteAccess,
)
from app.main import app
from app.routers import raster_router
from app.services.auth_service import AuthService
from app.services.security import UserContext
from tests.conftest import grant_role_in_db
from app.services.tenant_guard import (
    bind_tenant_session,
    register_tenant_guard,
    unbind_tenant_session,
    verify_all_tables_mapped,
)


def _setup_env(tmp_path, monkeypatch):
    monkeypatch.setenv("RASTER_STORAGE_DIR", str(tmp_path / "rasters"))
    register_tenant_guard()
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            unbind_tenant_session(db)
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    db = TestingSessionLocal()
    site_a = Site(site_id="w1-site-a", name="Site A")
    site_b = Site(site_id="w1-site-b", name="Site B")
    db.add_all([site_a, site_b])

    user_a = User(
        user_id="w1-user-a",
        username="w1_planner_a",
        email="planner_a@example.com",
        password_hash=AuthService.get_password_hash("StrongPass123!"),
        is_active=True,
    )
    db.add(user_a)
    db.flush()
    db.add(UserSiteAccess(user_id=user_a.user_id, site_id=site_a.site_id))
    db.commit()
    grant_role_in_db(TestingSessionLocal, user_a.username, "planner")

    # Seed Site A and Site B entities.
    res_a = Resource(resource_id="res-a", site_id="w1-site-a", name="Res A", resource_type="Truck")
    res_b = Resource(resource_id="res-b", site_id="w1-site-b", name="Res B", resource_type="Truck")
    act_a = Activity(activity_id="act-a", site_id="w1-site-a", name="Mine A")
    act_b = Activity(activity_id="act-b", site_id="w1-site-b", name="Mine B")
    bh_b = BoreholeCollar(
        collar_id="bh-b",
        site_id="w1-site-b",
        hole_id="BH-B1",
        easting=10.0,
        northing=20.0,
        elevation=100.0,
    )
    hor_b = PlanningHorizon(
        horizon_id="hor-b",
        site_id="w1-site-b",
        name="Hor B",
        start_date=datetime.datetime(2026, 1, 1),
        end_date=datetime.datetime(2026, 12, 31),
    )
    cal_a = Calendar(calendar_id="cal-a", site_id="w1-site-a", name="Cal A")
    cal_b = Calendar(calendar_id="cal-b", site_id="w1-site-b", name="Cal B")
    sv_a = ScheduleVersion(version_id="sv-a", site_id="w1-site-a", name="SV A")
    net_a = FlowNetwork(network_id="net-a", site_id="w1-site-a", name="Net A")
    net_b = FlowNetwork(network_id="net-b", site_id="w1-site-b", name="Net B")
    node_a = FlowNode(node_id="node-a", network_id="net-a", name="N A", node_type="Source")
    node_b = FlowNode(node_id="node-b", network_id="net-b", name="N B", node_type="Stockpile")
    s_b1 = CADString(
        string_id="str-b1",
        site_id="w1-site-b",
        name="Poly B1",
        layer="PIT",
        string_type="pit_boundary",
        vertex_data=[[0, 0, 100], [10, 0, 100], [10, 10, 100], [0, 10, 100]],
        is_closed=True,
    )
    s_b2 = CADString(
        string_id="str-b2",
        site_id="w1-site-b",
        name="Poly B2",
        layer="PIT",
        string_type="pit_boundary",
        vertex_data=[[5, 0, 100], [15, 0, 100], [15, 10, 100], [5, 10, 100]],
        is_closed=True,
    )
    surf_b = Surface(
        surface_id="surf-b",
        site_id="w1-site-b",
        name="Topo B",
        surface_type="terrain",
    )
    ann_b = CADAnnotation(
        annotation_id="ann-b",
        site_id="w1-site-b",
        text="Secret B",
        x=1.0,
        y=2.0,
        z=100.0,
        linked_entity_type="resource",
        linked_entity_id="res-b",
    )
    db.add_all(
        [
            res_a,
            res_b,
            act_a,
            act_b,
            bh_b,
            hor_b,
            cal_a,
            cal_b,
            sv_a,
            net_a,
            net_b,
            node_a,
            node_b,
            s_b1,
            s_b2,
            surf_b,
            ann_b,
        ]
    )
    db.commit()
    db.close()

    # Seed Site-A and Site-B raster files on disk.
    rdir_a = raster_router.get_raster_storage_dir() / "w1-site-a"
    rdir_a.mkdir(parents=True, exist_ok=True)
    (rdir_a / "input.tif").write_bytes(b"II*\x00fake-tiff")
    rdir = raster_router.get_raster_storage_dir() / "w1-site-b"
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "secret.tif").write_bytes(b"II*\x00fake-tiff")

    # Authenticate as Site-A planner.
    login_resp = client.post(
        "/auth/token",
        data={"username": "w1_planner_a", "password": "StrongPass123!"},
    )
    assert login_resp.status_code == 200, login_resp.text
    token = login_resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    return client, TestingSessionLocal, headers


@pytest.fixture
def w1_env(tmp_path, monkeypatch):
    client, sf, headers = _setup_env(tmp_path, monkeypatch)
    yield client, sf, headers
    app.dependency_overrides.pop(get_db, None)


def test_ownership_graph_covers_all_tables():
    unmapped = verify_all_tables_mapped()
    assert unmapped == [], f"Unmapped ORM tables found: {unmapped}"


def test_sec01_json_suffix_content_types_blocked(w1_env):
    client, sf, headers = w1_env
    payload = {
        "site_id": "w1-site-b",
        "name": "audit-ct-probe",
        "resource_type": "Truck",
        "quantity": 1,
    }
    for ct in (
        "application/json",
        "application/merge-patch+json",
        "application/vnd.api+json",
        "application/json; charset=utf-8",
    ):
        resp = client.post(
            "/resources/",
            content=json.dumps(payload),
            headers={**headers, "Content-Type": ct},
        )
        assert resp.status_code == 403, f"{ct} returned {resp.status_code}: {resp.text}"

    # Malformed JSON on JSON media type must fail closed (400 or 422).
    bad = client.post(
        "/resources/",
        content=b"{not-json",
        headers={**headers, "Content-Type": "application/merge-patch+json"},
    )
    assert bad.status_code in (400, 422)

    db = sf()
    assert db.query(Resource).filter(Resource.name == "audit-ct-probe").count() == 0
    db.close()


def test_sec02_cad_string_aliases_blocked(w1_env):
    client, sf, headers = w1_env

    # Control: direct GET 403.
    assert client.get("/strings/str-b1", headers=headers).status_code == 403

    # Intersections query aliases.
    r_int = client.get(
        "/strings/intersections?string_id_1=str-b1&string_id_2=str-b2",
        headers=headers,
    )
    assert r_int.status_code == 403, r_int.text

    # Boolean cross-site read into own site.
    r_bool = client.post(
        "/strings/boolean",
        json={
            "site_id": "w1-site-a",
            "string_id_1": "str-b1",
            "string_id_2": "str-b2",
            "operation": "union",
        },
        headers=headers,
    )
    assert r_bool.status_code == 403, r_bool.text

    # Destructive merge on Site-B strings.
    r_merge = client.post(
        "/strings/merge",
        json={"string_id_1": "str-b1", "string_id_2": "str-b2"},
        headers=headers,
    )
    assert r_merge.status_code == 403, r_merge.text

    # Confirm both Site-B strings still exist untouched.
    db = sf()
    assert db.query(CADString).filter(CADString.string_id.in_(["str-b1", "str-b2"])).count() == 2
    assert db.query(CADString).filter(CADString.site_id == "w1-site-a").count() == 0
    db.close()


def test_sec03_annotation_entity_resource_and_unknown_type(w1_env):
    client, sf, headers = w1_env

    assert (
        client.get("/annotations/entity/resource/res-b", headers=headers).status_code == 403
    )
    assert (
        client.delete("/annotations/entity/resource/res-b", headers=headers).status_code == 403
    )
    # Unknown entity_type must fail closed (403 if foreign entity ID, 422 otherwise).
    assert (
        client.get("/annotations/entity/unregistered_type/res-b", headers=headers).status_code
        in (403, 422)
    )
    assert (
        client.get("/annotations/entity/unregistered_type/nonexistent", headers=headers).status_code
        == 422
    )

    db = sf()
    assert db.query(CADAnnotation).filter(CADAnnotation.annotation_id == "ann-b").count() == 1
    db.close()


def test_sec04_foreign_keys_and_siblings_blocked(w1_env):
    client, sf, headers = w1_env

    # 1. parent_horizon_id
    r1 = client.post(
        "/planning-horizons/",
        json={"site_id": "w1-site-a", "name": "H-A", "parent_horizon_id": "hor-b"},
        headers=headers,
    )
    assert r1.status_code == 403, r1.text

    # 2. activity_id on task
    r2 = client.post(
        "/schedule/versions/sv-a/tasks",
        json={"activity_id": "act-b", "planned_quantity": 100.0},
        headers=headers,
    )
    assert r2.status_code == 403, r2.text

    # 3. operating_resource_id on flow node
    r3 = client.post(
        "/flow/networks/net-a/nodes",
        json={
            "name": "Bad Node",
            "node_type": "Source",
            "operating_resource_id": "res-b",
        },
        headers=headers,
    )
    assert r3.status_code == 403, r3.text

    # 4. predecessor/successor_activity_id on precedence rule
    r4 = client.post(
        "/precedence/rules",
        json={
            "site_id": "w1-site-a",
            "name": "Bad Rule",
            "predecessor_activity_id": "act-b",
            "successor_activity_id": "act-a",
        },
        headers=headers,
    )
    assert r4.status_code == 403, r4.text

    # S-2: flow layout from/to aliases
    r5 = client.put(
        "/flow/networks/net-a/layout",
        json={"nodes": [], "arcs": [{"from": "node-a", "to": "node-b"}]},
        headers=headers,
    )
    assert r5.status_code == 403, r5.text

    # S-3: settings default_site_id
    r6 = client.put(
        "/settings/preferences",
        json={"default_site_id": "w1-site-b"},
        headers=headers,
    )
    assert r6.status_code == 403, r6.text

    # S-3: annotation batch/boreholes foreign borehole_id
    r_bh = client.post(
        "/annotations/batch/boreholes",
        json={
            "site_id": "w1-site-a",
            "boreholes": [{"hole_id": "BH-B1", "borehole_id": "bh-b", "x": 1, "y": 2, "z": 3}],
        },
        headers=headers,
    )
    assert r_bh.status_code == 403, r_bh.text

    # S-3: calendars list only returns authorized site
    r7 = client.get("/calendar/calendars", headers=headers)
    assert r7.status_code == 200
    cal_ids = {c["calendar_id"] for c in r7.json()}
    assert "cal-a" in cal_ids
    assert "cal-b" not in cal_ids

    # S-1: raster path endpoints block cross-site read & write
    assert (
        client.get("/raster/metadata?file_path=w1-site-b/secret.tif", headers=headers).status_code
        == 403
    )
    assert (
        client.post(
            "/raster/hillshade",
            json={
                "file_path": "w1-site-a/input.tif",
                "output_path": "w1-site-b/pwned.tif",
            },
            headers=headers,
        ).status_code
        == 403
    )


def test_model_level_before_flush_blocks_unmapped_fk_bypass(w1_env):
    """Directly verify tenant_guard blocks cross-site FK linkage even bypassing HTTP middleware."""
    _client, sf, _headers = w1_env
    db = sf()
    user_ctx = UserContext(
        user_id="w1-user-a",
        username="w1_planner_a",
        email="planner_a@example.com",
        roles=["planner"],
        site_access=["w1-site-a"],
        session_id="sess-test",
        token_exp=9999999999,
        is_admin=False,
    )
    bind_tenant_session(db, user_ctx)
    try:
        bad_str = CADString(
            string_id=str(uuid.uuid4()),
            site_id="w1-site-a",
            name="CrossSiteSurf",
            layer="PIT",
            string_type="pit_boundary",
            vertex_data=[[0, 0, 0], [1, 1, 0]],
            is_closed=False,
            surface_id="surf-b",
        )
        db.add(bad_str)
        with pytest.raises(HTTPException) as exc_info:
            db.flush()
        assert exc_info.value.status_code == 403
    finally:
        db.rollback()
        unbind_tenant_session(db)
        db.close()
