"""Fourth Deep Audit Wave 15 (v2.27.0) tests: DEL-R1, DEL-R3, DEL-R4, DEL-R5."""

from __future__ import annotations

import pathlib
import re
import uuid

from fastapi.testclient import TestClient
import pytest

from app.database import SessionLocal
from app.domain import models_core
from app.main import app
from app.services import observability as obs
from app.services.auth_service import AuthService
from app.services.security import session_manager


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
RELEASE_YML = REPO_ROOT / ".github" / "workflows" / "release.yml"


class _FakeRedisHash:
    """Minimal in-memory Redis client for outage/recovery & reset tests."""

    def __init__(self, fail_hincrby: bool = False):
        self.data: dict[str, dict[bytes, bytes]] = {}
        self.fail_hincrby = fail_hincrby
        self.deleted_keys: list[str] = []

    def hincrby(self, key: str, field: str, amount: int) -> int:
        if self.fail_hincrby:
            raise ConnectionError("Simulated Redis write failure")
        bucket = self.data.setdefault(key, {})
        fk = field.encode("utf-8")
        cur = int(bucket.get(fk, b"0"))
        nxt = cur + int(amount)
        bucket[fk] = str(nxt).encode("utf-8")
        return nxt

    def hgetall(self, key: str) -> dict[bytes, bytes]:
        return dict(self.data.get(key, {}))

    def delete(self, key: str) -> int:
        self.deleted_keys.append(key)
        return 1 if self.data.pop(key, None) is not None else 0


class _ApiPrefixStripMiddleware:
    """Simulates a reverse proxy mounting the backend at /api/... and stripping /api."""

    def __init__(self, asgi_app, prefix: str = "/api"):
        self.asgi_app = asgi_app
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            if path == self.prefix or path.startswith(self.prefix + "/"):
                new_scope = dict(scope)
                new_scope["path"] = path[len(self.prefix) :] or "/"
                raw_path = scope.get("raw_path")
                if isinstance(raw_path, bytes) and raw_path.startswith(self.prefix.encode("ascii")):
                    new_scope["raw_path"] = raw_path[len(self.prefix) :] or b"/"
                await self.asgi_app(new_scope, receive, send)
                return
        await self.asgi_app(scope, receive, send)


def test_del_r1_ci_lock_check_is_semantic():
    text = CI_YML.read_text(encoding="utf-8")
    assert "--python-platform x86_64-unknown-linux-gnu" in text
    assert "assert cur == comp" in text
    assert "only_in_lock" in text
    assert "only_in_compiled" in text
    assert "version_mismatches" in text


def test_del_r3_workflows_pin_shas_and_least_privilege():
    sha_re = re.compile(r"uses:\s+[^@\s]+@[0-9a-f]{40}(\s+#\s*v\d+)?\s*$")
    for wf in (CI_YML, RELEASE_YML):
        text = wf.read_text(encoding="utf-8")
        assert re.search(r"^permissions:\s*$", text, re.MULTILINE), f"{wf.name} missing top-level permissions:"
        uses_lines = [line.strip() for line in text.splitlines() if line.strip().startswith(("uses:", "- uses:"))]
        assert uses_lines, f"{wf.name} had no uses: lines"
        for line in uses_lines:
            cleaned = line[2:].strip() if line.startswith("- ") else line
            assert sha_re.match(cleaned), f"Unpinned action in {wf.name}: {line}"


def test_del_r4_redis_outage_buffers_and_flushes_deltas(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://fake-unit-test:6379/0")
    fake_redis = _FakeRedisHash()
    monkeypatch.setattr(obs, "_get_metrics_redis", lambda: fake_redis)
    obs.reset_metrics()
    assert fake_redis.deleted_keys == [obs._REDIS_METRICS_PREFIX]

    # Redis goes down -> increments are buffered locally instead of dropped.
    monkeypatch.setattr(obs, "_get_metrics_redis", lambda: None)
    assert obs.increment_metric("outage_events", 3) == 3
    assert obs.increment_metric("outage_events", 2) == 5
    assert obs.get_metrics_snapshot()["outage_events"] == 5

    # Redis recovers -> buffered +5 flushes before +1 so total in Redis == 6.
    monkeypatch.setattr(obs, "_get_metrics_redis", lambda: fake_redis)
    assert obs.increment_metric("outage_events", 1) == 6
    assert int(fake_redis.data[obs._REDIS_METRICS_PREFIX][b"outage_events"]) == 6
    assert obs.get_metrics_snapshot()["outage_events"] == 6

    # Write failure mid-flight keeps new delta buffered until next recovery.
    fake_redis.fail_hincrby = True
    obs.increment_metric("outage_events", 4)
    fake_redis.fail_hincrby = False
    snap = obs.get_metrics_snapshot()
    assert snap["outage_events"] == 10
    assert int(fake_redis.data[obs._REDIS_METRICS_PREFIX][b"outage_events"]) == 10

    # reset_metrics clears in-process, pending buffer, and Redis hash.
    obs.reset_metrics()
    assert obs.get_metrics_snapshot() == {}
    assert obs._PENDING_REDIS_DELTAS == {}
    assert obs._REDIS_METRICS_PREFIX not in fake_redis.data


def _make_user_and_token(role: str) -> tuple[str, str]:
    db = SessionLocal()
    try:
        uid = f"w15-{role}-{uuid.uuid4().hex[:8]}"
        uname = f"w15_{role}_{uuid.uuid4().hex[:6]}"
        u = models_core.User(
            user_id=uid,
            username=uname,
            email=f"{uname}@example.com",
            password_hash=AuthService.get_password_hash("StrongPass!123"),
            is_active=True,
        )
        db.add(u)
        db.flush()
        db_role = db.query(models_core.Role).filter(models_core.Role.name == role).first()
        if db_role is None:
            db_role = models_core.Role(role_id=f"role-{uuid.uuid4().hex[:6]}", name=role, permissions=[])
            db.add(db_role)
            db.flush()
        u.roles.append(db_role)
        db.commit()
        sess = session_manager.create_session(db, user_id=uid, ip_address="127.0.0.1", user_agent="pytest")
        tok = AuthService.create_access_token(
            {"sub": uname, "user_id": uid, "roles": [role], "session_id": sess.session_id}
        )
        return uname, tok
    finally:
        db.close()


def test_del_r4_health_metrics_scraper_token_and_admin_jwt(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("METRICS_SCRAPE_TOKEN", "scrape-secret-wave15-token")
    obs.reset_metrics()
    obs.increment_metric("scraper_check_total", 7)

    client = TestClient(app)
    assert client.get("/health/metrics").status_code == 401
    assert client.get("/health/metrics", headers={"X-Metrics-Token": "wrong-token"}).status_code == 401

    r_hdr = client.get("/health/metrics", headers={"X-Metrics-Token": "scrape-secret-wave15-token"})
    assert r_hdr.status_code == 200
    assert "mineopt_scraper_check_total 7" in r_hdr.text

    r_bearer = client.get("/health/metrics", headers={"Authorization": "Bearer scrape-secret-wave15-token"})
    assert r_bearer.status_code == 200
    assert "mineopt_scraper_check_total 7" in r_bearer.text

    _, viewer_tok = _make_user_and_token("viewer")
    assert client.get("/health/metrics", headers={"Authorization": f"Bearer {viewer_tok}"}).status_code == 403

    _, admin_tok = _make_user_and_token("admin")
    r_adm = client.get("/health/metrics", headers={"Authorization": f"Bearer {admin_tok}"})
    assert r_adm.status_code == 200
    assert "mineopt_scraper_check_total 7" in r_adm.text


@pytest.mark.parametrize("proxy_prefix", ["/api"])
def test_del_r5_reverse_proxy_prefixed_cookie_auth_flow(proxy_prefix):
    db = SessionLocal()
    uname = f"proxy_{uuid.uuid4().hex[:8]}"
    pw = "ProxyStrongPass!987"
    try:
        uid = f"u-{uuid.uuid4().hex[:8]}"
        db.add(
            models_core.User(
                user_id=uid,
                username=uname,
                email=f"{uname}@example.com",
                password_hash=AuthService.get_password_hash(pw),
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()

    proxied_app = _ApiPrefixStripMiddleware(app, prefix=proxy_prefix)
    client = TestClient(proxied_app)

    login = client.post(
        f"{proxy_prefix}/auth/token",
        data={"username": uname, "password": pw},
    )
    assert login.status_code == 200, login.text
    set_cookie_header = login.headers.get("set-cookie", "")
    assert "mineopt_refresh_token=" in set_cookie_header
    assert "path=/" in set_cookie_header.lower()
    old_cookie = client.cookies.get("mineopt_refresh_token")
    assert old_cookie

    refreshed = client.post(f"{proxy_prefix}/auth/token/refresh")
    assert refreshed.status_code == 200, refreshed.text
    new_cookie = client.cookies.get("mineopt_refresh_token")
    assert new_cookie and new_cookie != old_cookie

    logged_out = client.post(f"{proxy_prefix}/auth/logout")
    assert logged_out.status_code == 200, logged_out.text

    # Replay of the revoked refresh token MUST fail with 401.
    replay = client.post(
        f"{proxy_prefix}/auth/token/refresh",
        headers={"Cookie": f"mineopt_refresh_token={new_cookie}"},
    )
    assert replay.status_code == 401
