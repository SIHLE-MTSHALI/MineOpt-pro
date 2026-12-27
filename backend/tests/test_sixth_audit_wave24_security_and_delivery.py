"""Sixth Deep Audit Wave 24 (v2.35.0) tests: tenant_guard, auth CSRF/throttling, observability, release trust & docs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pathlib
from unittest.mock import MagicMock, patch
import uuid

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import delete, insert, select, update
from sqlalchemy.orm import aliased

from app.database import SessionLocal
from app.domain.models_core import Role, Site, User, UserSiteAccess
from app.domain.models_surface import Surface, SurfaceProperty
from app.main import app
from app.services import observability
from app.services.auth_service import AuthService
from app.services.security import UserContext, auth_rate_limiter
from app.services.tenant_guard import bind_tenant_session, unbind_tenant_session


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


def _make_site_user_ctx(db):
    sid_a = f"w24-site-a-{uuid.uuid4().hex[:6]}"
    sid_b = f"w24-site-b-{uuid.uuid4().hex[:6]}"
    db.add(Site(site_id=sid_a, name="W24 Site A"))
    db.add(Site(site_id=sid_b, name="W24 Site B"))
    surf_a = Surface(surface_id=f"w24-sa-{uuid.uuid4().hex[:6]}", site_id=sid_a, name="Surf A", surface_type="terrain")
    surf_b = Surface(surface_id=f"w24-sb-{uuid.uuid4().hex[:6]}", site_id=sid_b, name="Surf B", surface_type="terrain")
    db.add_all([surf_a, surf_b])
    db.flush()
    prop_a = SurfaceProperty(property_id=f"w24-pa-{uuid.uuid4().hex[:6]}", surface_id=surf_a.surface_id, property_name="z", property_value=1.0)
    prop_b = SurfaceProperty(property_id=f"w24-pb-{uuid.uuid4().hex[:6]}", surface_id=surf_b.surface_id, property_name="z", property_value=2.0)
    db.add_all([prop_a, prop_b])
    db.commit()
    ctx = UserContext(
        user_id=f"w24-u-{uuid.uuid4().hex[:6]}",
        username="w24_user",
        email=None,
        session_id="w24-sess",
        roles=["planner"],
        site_access=[sid_a],
        token_exp=datetime.now(timezone.utc) + timedelta(hours=1),
        is_admin=False,
    )
    return sid_a, sid_b, surf_a.surface_id, surf_b.surface_id, prop_a.property_id, prop_b.property_id, ctx


def test_six10_bulk_update_set_ownership_rejected():
    """SIX-10: Own-row bulk UPDATE reassigning site_id or parent FK to foreign site is rejected with 403."""
    db = SessionLocal()
    try:
        sid_a, sid_b, surf_a, surf_b, prop_a, _prop_b, ctx = _make_site_user_ctx(db)
        bind_tenant_session(db, ctx)

        with pytest.raises(HTTPException) as exc1:
            db.execute(update(Surface).where(Surface.surface_id == surf_a).values(site_id=sid_b))
        assert exc1.value.status_code == 403

        with pytest.raises(HTTPException) as exc2:
            db.execute(update(SurfaceProperty).where(SurfaceProperty.property_id == prop_a).values(surface_id=surf_b))
        assert exc2.value.status_code == 403

        # Same-site bulk UPDATE remains allowed.
        res = db.execute(update(Surface).where(Surface.surface_id == surf_a).values(name="Surf A Renamed"))
        assert res.rowcount == 1
        db.rollback()
    finally:
        unbind_tenant_session(db)
        db.close()


def test_new01_02_03_04_tenant_insert_core_select_and_alias_guards():
    """NEW-01..04: Core insert(), bulk_insert_mappings(), top-level Core select(Table), nested UPDATE subquery & Alias."""
    db = SessionLocal()
    try:
        sid_a, sid_b, surf_a, surf_b, _prop_a, _prop_b, ctx = _make_site_user_ctx(db)
        bind_tenant_session(db, ctx)

        # NEW-01: Core insert() into foreign site rejected
        with pytest.raises(HTTPException) as exc_ins:
            db.execute(
                insert(Surface.__table__).values(
                    surface_id=f"w24-bad-{uuid.uuid4().hex[:6]}",
                    site_id=sid_b,
                    name="Bad",
                    surface_type="terrain",
                )
            )
        assert exc_ins.value.status_code == 403

        # NEW-01: bulk_insert_mappings() into foreign site rejected
        with pytest.raises(HTTPException) as exc_bulk:
            db.bulk_insert_mappings(
                Surface,
                [
                    {
                        "surface_id": f"w24-bk-{uuid.uuid4().hex[:6]}",
                        "site_id": sid_b,
                        "name": "Foreign Bulk",
                        "surface_type": "terrain",
                    }
                ],
            )
        assert exc_bulk.value.status_code == 403

        # NEW-02: Top-level Core select(Table) is filtered to authorized site only
        core_rows = db.execute(select(Surface.__table__.c.surface_id)).fetchall()
        core_ids = {r[0] for r in core_rows}
        assert surf_a in core_ids
        assert surf_b not in core_ids

        # NEW-04: Alias subquery is tenant-filtered
        s_alias = Surface.__table__.alias("sa")
        subq = select(s_alias.c.surface_id).where(s_alias.c.surface_id == surf_b)
        alias_rows = db.execute(select(Surface.__table__.c.surface_id).where(Surface.__table__.c.surface_id.in_(subq))).fetchall()
        assert alias_rows == []

        # NEW-03: Nested subquery inside bulk DELETE cannot see foreign rows
        sub_del = select(SurfaceProperty.__table__.c.surface_id).where(
            SurfaceProperty.__table__.c.surface_id == surf_b
        )
        del_res = db.execute(
            delete(Surface.__table__).where(Surface.__table__.c.surface_id.in_(sub_del))
        )
        assert del_res.rowcount == 0
        db.rollback()
    finally:
        unbind_tenant_session(db)
        db.close()


def test_auth_csrf_cookieless_and_no_global_username_lockout():
    """Auth low items: origin check before cookie/rate-limit, no Set-Cookie on cookie-less, no cross-IP lockout."""
    auth_rate_limiter.reset()
    client = TestClient(app)

    # Cross-origin cookie-less refresh -> 403 with zero Set-Cookie headers
    r1 = client.post("/auth/token/refresh", headers={"Origin": "https://evil.example"})
    assert r1.status_code == 403
    assert "set-cookie" not in {k.lower() for k in r1.headers.keys()}

    # Same-origin cookie-less refresh -> 401 with zero Set-Cookie headers
    r2 = client.post("/auth/token/refresh", headers={"Origin": "http://testserver"})
    assert r2.status_code == 401
    assert "set-cookie" not in {k.lower() for k in r2.headers.keys()}

    # Cross-origin cookie-less logout -> 403 with zero Set-Cookie headers
    r3 = client.post("/auth/logout", headers={"Origin": "https://evil.example"})
    assert r3.status_code == 403
    assert "set-cookie" not in {k.lower() for k in r3.headers.keys()}

    # Same-origin cookie-less logout -> 200 with zero Set-Cookie headers
    r4 = client.post("/auth/logout", headers={"Origin": "http://testserver"})
    assert r4.status_code == 200
    assert "set-cookie" not in {k.lower() for k in r4.headers.keys()}

    # No cross-IP global username lockout DoS
    db = SessionLocal()
    uname = f"w24login_{uuid.uuid4().hex[:6]}"
    pw = "Correct!Password2026"
    try:
        user = User(
            username=uname,
            display_name=uname,
            password_hash=AuthService.get_password_hash(pw),
            is_active=True,
        )
        role = db.query(Role).filter(Role.name == "viewer").first()
        if not role:
            role = Role(name="viewer", permissions=[])
            db.add(role)
            db.flush()
        user.roles.append(role)
        db.add(user)
        db.commit()
    finally:
        db.close()

    # Simulate 25 failed attempts from attacker IPs
    for i in range(25):
        auth_rate_limiter.check_and_record(f"login:acct:198.51.100.{i}:{uname}", max_events=100, window_seconds=300)

    # Legitimate user from fresh IP still logs in cleanly
    r_ok = client.post("/auth/token", data={"username": uname, "password": pw})
    assert r_ok.status_code == 200


def test_six24_observability_no_double_count_on_commit_then_timeout(monkeypatch):
    """SIX-24: Direct increment_metric and get_metrics_snapshot survive commit-then-timeout with exact counts."""
    observability.reset_metrics()
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")

    class _CommitThenTimeoutRedis:
        def __init__(self):
            self.hashes = {}
            self.applied = set()
            self.fail_next_eval = False

        def ping(self):
            return True

        def eval(self, _script, _numkeys, hash_key, marker_key, _ttl, *args):
            # Simulate atomic Lua commit on Redis side
            if marker_key not in self.applied:
                self.applied.add(marker_key)
                h = self.hashes.setdefault(hash_key, {})
                for i in range(0, len(args), 2):
                    field = str(args[i])
                    h[field] = h.get(field, 0) + int(args[i + 1])
            if self.fail_next_eval:
                self.fail_next_eval = False
                raise TimeoutError("simulated timeout after commit")
            return 1

        def hgetall(self, hash_key):
            return dict(self.hashes.get(hash_key, {}))

        def delete(self, *keys):
            for k in keys:
                self.hashes.pop(k, None)
                self.applied.discard(k)

        def keys(self, _pattern):
            return list(self.applied)

    fake = _CommitThenTimeoutRedis()
    monkeypatch.setattr(observability, "_get_metrics_redis", lambda: fake)

    # Case 1: direct increment_metric commits on Redis then times out -> retry must NOT double-count!
    fake.fail_next_eval = True
    observability.increment_metric("requests", 1)
    snap = observability.get_metrics_snapshot()
    assert snap["requests"] == 1
    assert fake.hashes["mineopt:metrics"]["requests"] == 1

    # Case 2: buffered batch commits on Redis during get_metrics_snapshot() then times out -> must NOT return 2x!
    observability.reset_metrics()
    with observability._METRICS_LOCK:
        observability._PENDING_REDIS_DELTAS["jobs"] = 3
        observability._METRICS["jobs"] = 3
    fake.fail_next_eval = True
    snap2 = observability.get_metrics_snapshot()
    assert snap2["jobs"] == 3
    assert fake.hashes["mineopt:metrics"]["jobs"] == 3
    # Next snapshot retries with exact same batch_id -> still 3!
    snap3 = observability.get_metrics_snapshot()
    assert snap3["jobs"] == 3


def test_api_docs_generator_auth_classification():
    """Low: /health/ is Public and /auth/users/me is JWT (User Scope)."""
    import sys
    sys.path.insert(0, str(REPO_ROOT / "backend" / "scripts"))
    import generate_api_docs

    md = generate_api_docs.render_markdown()
    assert "| `GET` | `/health/` | Public |" in md
    assert "/health/live" not in md
    assert "| `GET` | `/auth/users/me` | JWT (User Scope) |" in md
    assert "| `POST` | `/auth/logout` | Public / Optional JWT |" in md


def test_release_workflow_slurp_ci_binding_and_oidc_attestation():
    """SIX-25: Release workflow slurps paginated check-runs, binds ci.yml & postgres-migrations, and runs OIDC attestation."""
    wf = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "id-token: write" in wf
    assert "attestations: write" in wf
    assert "jq -rs" in wf
    assert "actions/workflows/ci.yml/runs" in wf
    assert "postgres-migrations" in wf
    assert "actions/attest-build-provenance@" in wf
