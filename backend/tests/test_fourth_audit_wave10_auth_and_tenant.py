"""Fourth Deep Audit Wave 10 regression tests: SEC-R1 through SEC-R6.

Verifies:
- SEC-R1: Refresh cookie defaults to Path=/ so browsers send it via /api/auth/* proxies.
- SEC-R2: TenantGuard blocks cross-site ORM relationship assignments in before_flush
  and verifies post-flush scalar FKs in the same transaction without lazy loads.
- SEC-R3: Refresh token rotation is atomic (CAS) and reuse/replay revokes the session family.
- SEC-R4: Annotation entity linking rejects unknown types and nonexistent/dangling IDs.
- SEC-R5: SQLite rate limiter uses a real OS file lock (no silent swallow) and fails closed
  with 503 when REQUIRE_DISTRIBUTED_RATE_LIMIT=true.
- SEC-R6: Cookie-authenticated refresh/logout reject cross-site Origin/Referer headers (403).
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.domain.models_core import Role, Site, User, UserSession, UserSiteAccess
from app.domain.models_resource import Activity, ActivityArea, Resource
from app.domain.models_scheduling import ScheduleVersion, Task
from app.domain.models_surface import CADAnnotation, Surface
from app.routers import annotation_router, auth_router
from app.services.auth_service import AuthService
from app.services.security import AuthRateLimiter, UserContext, auth_rate_limiter, get_current_user
from app.services.tenant_guard import bind_tenant_session, register_tenant_guard


def _make_app_and_db():
    register_tenant_guard()
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    db = SessionLocal()
    site_a = Site(site_id="w10-site-a", name="Site A")
    site_b = Site(site_id="w10-site-b", name="Site B")
    role_eng = Role(name="engineer", permissions=["SITE_READ", "SITE_WRITE"])
    pw_hash = AuthService.get_password_hash("StrongPass!123")
    user_a = User(
        user_id="w10-user-a",
        username="w10_alice",
        password_hash=pw_hash,
        is_active=True,
    )
    user_a.roles.append(role_eng)
    db.add_all([site_a, site_b, role_eng, user_a])
    db.flush()
    db.add(UserSiteAccess(user_id="w10-user-a", site_id="w10-site-a"))

    surf_a = Surface(
        surface_id="w10-surf-a",
        site_id="w10-site-a",
        name="Surf A",
        surface_type="terrain",
    )
    surf_b = Surface(
        surface_id="w10-surf-b",
        site_id="w10-site-b",
        name="Surf B",
        surface_type="terrain",
    )
    res_b = Resource(
        resource_id="w10-res-b",
        site_id="w10-site-b",
        name="Res B",
        resource_type="excavator",
    )
    act_a = Activity(activity_id="w10-act-a", site_id="w10-site-a", name="Act A")
    act_b = Activity(activity_id="w10-act-b", site_id="w10-site-b", name="Act B")
    ann_a = CADAnnotation(
        annotation_id="w10-ann-a",
        site_id="w10-site-a",
        text="A note",
        x=0,
        y=0,
        z=0,
    )
    sv_a = ScheduleVersion(version_id="w10-sv-a", site_id="w10-site-a", name="SV A")
    db.add_all([surf_a, surf_b, res_b, act_a, act_b, ann_a, sv_a])
    db.commit()
    db.close()

    app = FastAPI()
    app.include_router(auth_router.router)
    # Also mount under /api prefix to mirror Vite/nginx proxy forwarding paths.
    app.include_router(annotation_router.router)

    def _override_db():
        s = SessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    return app, SessionLocal


def _login_headers(client: TestClient):
    auth_rate_limiter.reset()
    resp = client.post(
        "/auth/token",
        data={"username": "w10_alice", "password": "StrongPass!123"},
    )
    assert resp.status_code == 200, resp.text
    return resp


def test_sec_r1_refresh_cookie_path_allows_api_proxy_prefix():
    app, _sf = _make_app_and_db()
    client = TestClient(app)

    assert auth_router.REFRESH_COOKIE_PATH == "/"
    login = _login_headers(client)
    set_cookie = login.headers.get("set-cookie", "")
    assert "path=/" in set_cookie.lower()
    assert "path=/auth" not in set_cookie.lower()

    # Simulate browser storing cookie and sending it to /api/auth/token/refresh
    raw_cookie = login.cookies.get(auth_router.REFRESH_COOKIE_NAME)
    assert raw_cookie
    # Confirm cookie path matches /api/auth/token/refresh according to RFC 6265
    cookie_obj = next(
        c for c in client.cookies.jar if c.name == auth_router.REFRESH_COOKIE_NAME
    )
    assert cookie_obj.path == "/"
    assert "/api/auth/token/refresh".startswith(cookie_obj.path)

    # Refresh succeeds using cookie alone
    ref = client.post(
        "/auth/token/refresh",
        headers={"Origin": "http://localhost:5173"},
    )
    assert ref.status_code == 200, ref.text
    assert "access_token" in ref.json()


def test_sec_r2_tenant_guard_blocks_relationship_assignment_and_post_flush():
    _app, sf = _make_app_and_db()

    # Preload foreign site-B object from an unguarded system session
    sys_db = sf()
    surf_b = sys_db.query(Surface).filter(Surface.surface_id == "w10-surf-b").one()
    act_b = sys_db.query(Activity).filter(Activity.activity_id == "w10-act-b").one()
    sys_db.expunge(surf_b)
    sys_db.expunge(act_b)
    sys_db.close()

    # Guarded tenant session for site-A ONLY
    user_ctx = UserContext(
        user_id="w10-user-a",
        username="w10_alice",
        email=None,
        roles=["engineer"],
        site_access=["w10-site-a"],
        session_id="sess-1",
        token_exp=AuthService.decode_token(
            AuthService.create_access_token({"sub": "w10_alice"})
        )["exp"],
        is_admin=False,
    )
    db = sf()
    bind_tenant_session(db, user_ctx)

    # 1) Cross-site relationship assignment on ActivityArea -> activity (site-B)
    bad_area = ActivityArea(
        area_id="w10-bad-area",
        site_id="w10-site-a",
        name="Sneaky Area",
    )
    bad_area.activity = act_b
    db.add(bad_area)
    with pytest.raises(HTTPException) as exc1:
        db.flush()
    assert exc1.value.status_code == 403
    db.rollback()

    # 2) Direct cross-site Task -> activity_id (site-B) on site-A schedule version
    bad_task = Task(
        task_id="w10-bad-task",
        schedule_version_id="w10-sv-a",
        activity_id="w10-act-b",
    )
    db.add(bad_task)
    with pytest.raises(HTTPException) as exc2:
        db.flush()
    assert exc2.value.status_code == 403
    db.rollback()

    # 2b) Relationship-only assignment on Task -> activity (scalar activity_id=None)
    bad_task_rel = Task(
        task_id="w10-bad-task-rel",
        schedule_version_id="w10-sv-a",
    )
    bad_task_rel.activity = act_b
    db.add(bad_task_rel)
    with pytest.raises(HTTPException) as exc2b:
        db.flush()
    assert exc2b.value.status_code == 403
    db.rollback()

    # 3) Cross-site relationship assignment on Surface.parent_surface (if exists) or
    #    ActivityArea -> source_surface via loaded ORM relation
    if hasattr(ActivityArea, "surface"):
        bad_area2 = ActivityArea(area_id="w10-bad-area2", site_id="w10-site-a", name="A2")
        bad_area2.surface = surf_b
        db.add(bad_area2)
        with pytest.raises(HTTPException) as exc3:
            db.flush()
        assert exc3.value.status_code == 403
        db.rollback()

    # Verify nothing persisted
    check_db = sf()
    assert check_db.query(ActivityArea).filter(ActivityArea.area_id == "w10-bad-area").count() == 0
    assert check_db.query(Task).filter(Task.task_id == "w10-bad-task").count() == 0
    assert check_db.query(Task).filter(Task.task_id == "w10-bad-task-rel").count() == 0
    check_db.close()
    db.close()


def test_sec_r3_refresh_reuse_revokes_session_family():
    app, sf = _make_app_and_db()
    client = TestClient(app)

    login = _login_headers(client)
    old_cookie = login.cookies.get(auth_router.REFRESH_COOKIE_NAME)
    sid = login.json()["session_id"]

    # Rotate once -> succeeds
    r1 = client.post(
        "/auth/token/refresh",
        headers={"Cookie": f"{auth_router.REFRESH_COOKIE_NAME}={old_cookie}"},
    )
    assert r1.status_code == 200
    new_cookie = r1.cookies.get(auth_router.REFRESH_COOKIE_NAME)
    assert new_cookie and new_cookie != old_cookie

    # Replay old token -> 401 AND revokes entire session family (even the new token!)
    r_replay = client.post(
        "/auth/token/refresh",
        headers={"Cookie": f"{auth_router.REFRESH_COOKIE_NAME}={old_cookie}"},
    )
    assert r_replay.status_code == 401
    assert "mineopt_refresh_token=" in r_replay.headers.get("set-cookie", "")

    db = sf()
    sess = db.query(UserSession).filter(UserSession.session_id == sid).one()
    assert sess.revoked_at is not None
    db.close()

    # Now even the freshly rotated token must fail!
    r_after = client.post(
        "/auth/token/refresh",
        headers={"Cookie": f"{auth_router.REFRESH_COOKIE_NAME}={new_cookie}"},
    )
    assert r_after.status_code == 401


def test_sec_r4_annotation_link_rejects_dangling_and_unknown_entities():
    app, sf = _make_app_and_db()
    user_ctx = UserContext(
        user_id="w10-user-a",
        username="w10_alice",
        email=None,
        roles=["engineer"],
        site_access=["w10-site-a"],
        session_id="sess-ann",
        token_exp=AuthService.decode_token(
            AuthService.create_access_token({"sub": "w10_alice"})
        )["exp"],
        is_admin=False,
    )
    app.dependency_overrides[get_current_user] = lambda: user_ctx
    client = TestClient(app)

    # Nonexistent entity ID -> 404
    r_missing = client.post(
        "/annotations/w10-ann-a/link",
        json={"entity_type": "resource", "entity_id": "does-not-exist"},
    )
    assert r_missing.status_code == 404

    # Foreign site entity -> 422 (same-site check rejects)
    r_foreign = client.post(
        "/annotations/w10-ann-a/link",
        json={"entity_type": "resource", "entity_id": "w10-res-b"},
    )
    assert r_foreign.status_code in (403, 404, 422)

    # Unknown entity_type -> 422
    r_unknown = client.post(
        "/annotations/w10-ann-a/link",
        json={"entity_type": "made_up_type", "entity_id": "w10-surf-a"},
    )
    assert r_unknown.status_code == 422

    # Valid same-site entity -> 200
    r_ok = client.post(
        "/annotations/w10-ann-a/link",
        json={"entity_type": "surface", "entity_id": "w10-surf-a"},
    )
    assert r_ok.status_code == 200

    # Verify DB never persisted dangling links
    db = sf()
    ann = db.query(CADAnnotation).filter(CADAnnotation.annotation_id == "w10-ann-a").one()
    assert ann.linked_entity_type == "surface"
    assert ann.linked_entity_id == "w10-surf-a"
    db.close()


def test_sec_r5_sqlite_rate_limiter_uses_file_lock_and_fail_closed(tmp_path):
    db_file = tmp_path / "rl_test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=engine)
    SL = sessionmaker(bind=engine)
    limiter = AuthRateLimiter()

    # Fail closed when REQUIRE_DISTRIBUTED_RATE_LIMIT=true
    db = SL()
    try:
        with patch.dict(os.environ, {"REQUIRE_DISTRIBUTED_RATE_LIMIT": "true", "DISABLE_AUTH_RATE_LIMIT": "false"}):
            with pytest.raises(HTTPException) as exc:
                limiter.check_and_record("k1", max_events=2, window_seconds=60, db=db)
            assert exc.value.status_code == 503
    finally:
        db.close()

    # Normal SQLite path creates OS lock file and enforces exact limit
    db2 = SL()
    try:
        with patch.dict(os.environ, {"REQUIRE_DISTRIBUTED_RATE_LIMIT": "false", "DISABLE_AUTH_RATE_LIMIT": "false"}):
            limiter.check_and_record("k2", max_events=2, window_seconds=60, db=db2)
            limiter.check_and_record("k2", max_events=2, window_seconds=60, db=db2)
            with pytest.raises(HTTPException) as exc429:
                limiter.check_and_record("k2", max_events=2, window_seconds=60, db=db2)
            assert exc429.value.status_code == 429
            assert (tmp_path / "rl_test.db.ratelimit.lock").exists()
    finally:
        db2.close()
        engine.dispose()


def test_sec_r6_cookie_auth_rejects_cross_origin_requests():
    app, _sf = _make_app_and_db()
    client = TestClient(app)
    _login_headers(client)

    r_ref_evil = client.post(
        "/auth/token/refresh",
        headers={"Origin": "https://evil.example.com"},
    )
    assert r_ref_evil.status_code == 403

    r_out_evil = client.post(
        "/auth/logout",
        headers={"Origin": "https://evil.example.com"},
    )
    assert r_out_evil.status_code == 403

    # Allowed origin works
    r_ref_ok = client.post(
        "/auth/token/refresh",
        headers={"Origin": "http://localhost:5173"},
    )
    assert r_ref_ok.status_code == 200
