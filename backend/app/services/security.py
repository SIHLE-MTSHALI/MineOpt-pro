"""
Security, RBAC, DB-backed Session Management, and Persistent Audit Logging.
"""

from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple
import uuid

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain import models_core
from .auth_service import AuthService, REFRESH_TOKEN_EXPIRE_DAYS
from .observability import increment_metric, record_domain_event, redact_sensitive_fields

logger = logging.getLogger(__name__)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class UserContext:
    """Authenticated user context populated from verified JWT + DB."""

    user_id: str
    username: str
    email: Optional[str]
    roles: List[str]
    site_access: List[str]
    session_id: str
    token_exp: datetime
    is_admin: bool = False


class SessionManager:
    """Database-backed session lifecycle manager (multi-worker safe)."""

    def __init__(self, max_sessions_per_user: int = 5):
        self.max_sessions = max_sessions_per_user

    def create_session(
        self,
        db: Session,
        user_id: str,
        ip_address: str = "",
        user_agent: str = "",
        refresh_token_jti: Optional[str] = None,
    ) -> models_core.UserSession:
        """Create a new DB-persisted session, revoking oldest if limit exceeded."""
        active = (
            db.query(models_core.UserSession)
            .filter(
                models_core.UserSession.user_id == user_id,
                models_core.UserSession.revoked_at.is_(None),
            )
            .order_by(models_core.UserSession.created_at.asc())
            .all()
        )
        now = _utcnow()
        while len(active) >= self.max_sessions:
            oldest = active.pop(0)
            oldest.revoked_at = now

        session = models_core.UserSession(
            session_id=str(uuid.uuid4()),
            user_id=user_id,
            refresh_token_jti=refresh_token_jti,
            ip_address=ip_address,
            user_agent=user_agent[:255] if user_agent else "",
            created_at=now,
            last_activity_at=now,
            expires_at=now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS),
        )
        db.add(session)
        db.commit()
        db.refresh(session)
        return session

    def validate_session(
        self, db: Session, session_id: str
    ) -> Optional[models_core.UserSession]:
        """Verify session exists, is not revoked, and has not expired."""
        if not session_id:
            return None
        session = (
            db.query(models_core.UserSession)
            .filter(models_core.UserSession.session_id == session_id)
            .first()
        )
        if not session or session.revoked_at is not None:
            return None
        now = _utcnow()
        exp = _as_utc(session.expires_at)
        if exp is None or exp <= now:
            return None
        session.last_activity_at = now
        db.commit()
        return session

    def invalidate_session(self, db: Session, session_id: str) -> None:
        """Revoke a specific session."""
        session = (
            db.query(models_core.UserSession)
            .filter(models_core.UserSession.session_id == session_id)
            .first()
        )
        if session and session.revoked_at is None:
            session.revoked_at = _utcnow()
            db.commit()

    def invalidate_user_sessions(self, db: Session, user_id: str) -> None:
        """Revoke all active sessions for a user."""
        now = _utcnow()
        (
            db.query(models_core.UserSession)
            .filter(
                models_core.UserSession.user_id == user_id,
                models_core.UserSession.revoked_at.is_(None),
            )
            .update({"revoked_at": now}, synchronize_session=False)
        )
        db.commit()

    def get_user_sessions(
        self, db: Session, user_id: str
    ) -> List[models_core.UserSession]:
        """List active non-expired sessions for a user."""
        now = _utcnow()
        sessions = (
            db.query(models_core.UserSession)
            .filter(
                models_core.UserSession.user_id == user_id,
                models_core.UserSession.revoked_at.is_(None),
            )
            .order_by(models_core.UserSession.created_at.desc())
            .all()
        )
        valid: List[models_core.UserSession] = []
        for s in sessions:
            exp = _as_utc(s.expires_at)
            if exp is not None and exp > now:
                valid.append(s)
        return valid


session_manager = SessionManager()


class AuditLogger:
    """Database-backed audit logger."""

    def log(
        self,
        db: Session,
        user_id: Optional[str],
        username: str,
        action: str,
        resource_type: str,
        resource_id: str,
        site_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        ip_address: Optional[str] = None,
        success: bool = True,
    ) -> None:
        entry = models_core.AuditLog(
            timestamp=_utcnow(),
            user_id=user_id,
            username=username,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            site_id=site_id,
            ip_address=ip_address,
            success=success,
            details=json.dumps(redact_sensitive_fields(details)),
        )
        db.add(entry)
        db.commit()

    def log_auth_event(
        self,
        db: Session,
        event_type: str,
        username: str,
        success: bool,
        ip_address: Optional[str] = None,
        user_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.log(
            db=db,
            user_id=user_id,
            username=username,
            action=event_type,
            resource_type="authentication",
            resource_id=event_type,
            details=details,
            ip_address=ip_address,
            success=success,
        )

    def get_entries(
        self,
        db: Session,
        user_id: Optional[str] = None,
        site_id: Optional[str] = None,
        action: Optional[str] = None,
        resource_type: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        query = db.query(models_core.AuditLog)
        if user_id:
            query = query.filter(models_core.AuditLog.user_id == user_id)
        if site_id:
            query = query.filter(models_core.AuditLog.site_id == site_id)
        if action:
            query = query.filter(models_core.AuditLog.action == action)
        if resource_type:
            query = query.filter(models_core.AuditLog.resource_type == resource_type)
        rows = (
            query.order_by(models_core.AuditLog.timestamp.desc())
            .limit(min(limit, 500))
            .all()
        )
        return [
            {
                "log_id": r.log_id,
                "timestamp": r.timestamp.isoformat() if r.timestamp else None,
                "user_id": r.user_id,
                "username": r.username,
                "action": r.action,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "site_id": r.site_id,
                "ip_address": r.ip_address,
                "success": r.success,
                "details": json.loads(r.details) if r.details else {},
            }
            for r in rows
        ]


audit_logger = AuditLogger()


class SiteAccessChecker:
    """Enforces DB-backed site-level access control."""

    def get_user_sites(self, db: Session, user: models_core.User) -> List[str]:
        role_names = {r.name.lower() for r in (user.roles or [])}
        if "admin" in role_names:
            return ["*"]
        entries = (
            db.query(models_core.UserSiteAccess)
            .filter(models_core.UserSiteAccess.user_id == user.user_id)
            .all()
        )
        return [e.site_id for e in entries]

    def can_access_site(self, user_ctx: UserContext, site_id: str) -> bool:
        return user_ctx.is_admin or "*" in user_ctx.site_access or site_id in user_ctx.site_access


site_access_checker = SiteAccessChecker()


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> UserContext:
    """Authenticate Bearer JWT, verify active DB session, and load RBAC claims."""
    payload = AuthService.decode_token(token, expected_type="access")
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    username = payload.get("sub")
    session_id = payload.get("session_id")
    if not username or not session_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token claims",
            headers={"WWW-Authenticate": "Bearer"},
        )

    session = session_manager.validate_session(db, session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalidated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = (
        db.query(models_core.User)
        .filter(models_core.User.username == username)
        .first()
    )
    if not user or not user.is_active or user.user_id != session.user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account inactive or invalid",
            headers={"WWW-Authenticate": "Bearer"},
        )

    roles = [r.name.lower() for r in (user.roles or [])] or ["viewer"]
    is_admin = "admin" in roles
    sites = site_access_checker.get_user_sites(db, user)

    return UserContext(
        user_id=user.user_id,
        username=user.username,
        email=user.email,
        roles=roles,
        site_access=sites,
        session_id=session.session_id,
        token_exp=datetime.fromtimestamp(payload["exp"], tz=timezone.utc),
        is_admin=is_admin,
    )


def require_role(role: str):
    """Require the authenticated user to hold a given role (or admin)."""
    required = role.lower()

    def check_role(user: UserContext = Depends(get_current_user)) -> UserContext:
        if required not in user.roles and not user.is_admin:
            record_domain_event(
                "authz_role_denied",
                details={"required_role": role},
                metric_name="authz_denied_total",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{role}' required",
            )
        return user

    return check_role


def require_any_role(*roles: str):
    """Require the authenticated user to hold at least one of `roles` (or admin)."""
    allowed = {r.lower() for r in roles}

    def check_roles(user: UserContext = Depends(get_current_user)) -> UserContext:
        if not user.is_admin and not any(r in allowed for r in user.roles):
            record_domain_event(
                "authz_role_denied",
                details={"required_roles": sorted(allowed)},
                metric_name="authz_denied_total",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"One of roles {sorted(allowed)} required",
            )
        return user

    return check_roles


def _is_trusted_proxy(ip_str: str, raw_entries: list[str]) -> bool:
    """Return True if ip_str matches an exact IP or CIDR entry in TRUSTED_PROXY_IPS."""
    import ipaddress

    if ip_str in raw_entries:
        return True
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    for entry in raw_entries:
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def resolve_client_ip(request: Request) -> str:
    """Resolve client IP while honoring X-Forwarded-For only from configured trusted proxies (supports CIDR)."""
    direct_ip = request.client.host if request.client else "unknown"
    if os.environ.get("TRUST_PROXY_HEADERS", "false").lower() != "true":
        return direct_ip
    raw_proxies = os.environ.get("TRUSTED_PROXY_IPS", "127.0.0.1,::1")
    trusted_entries = [ip.strip() for ip in raw_proxies.split(",") if ip.strip()]
    if not _is_trusted_proxy(direct_ip, trusted_entries):
        return direct_ip
    xff = request.headers.get("x-forwarded-for", "")
    hops = [h.strip() for h in xff.split(",") if h.strip()]
    for hop in reversed(hops):
        if not _is_trusted_proxy(hop, trusted_entries):
            return hop
    return direct_ip


_REDIS_RL_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('PEXPIRE', KEYS[1], ARGV[1])
end
return current
"""


@contextmanager
def _sqlite_rate_limit_file_lock(lock_path: str) -> Iterator[None]:
    """Cross-process/thread OS file lock for SQLite rate limiting (SEC-R5)."""
    parent = os.path.dirname(lock_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fh = None
    locked = False
    try:
        fh = open(lock_path, "a+b")
        fh.seek(0)
        if sys.platform == "win32":
            import msvcrt

            deadline = time.monotonic() + 5.0
            while True:
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.01)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            locked = True
    except HTTPException:
        if fh is not None:
            fh.close()
        raise
    except Exception as exc:
        if fh is not None:
            fh.close()
        logger.error("Failed to acquire SQLite rate-limit lock %s: %s", lock_path, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Rate limiter lock unavailable",
        ) from exc

    try:
        yield
    finally:
        try:
            if locked and fh is not None:
                fh.seek(0)
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            if fh is not None:
                fh.close()


class AuthRateLimiter:
    """Atomic authentication rate limiter supporting Redis, shared DB, or in-memory fallback."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: Dict[str, deque] = defaultdict(deque)
        self._redis_client: Any = None
        self._redis_url_checked: str = ""
        self._redis_next_retry_at: float = 0.0
        self._last_global_prune_at: float = 0.0

    def reset(self) -> None:
        with self._lock:
            self._events.clear()
            self._redis_next_retry_at = 0.0

    def _disabled(self) -> bool:
        return os.environ.get("DISABLE_AUTH_RATE_LIMIT", "false").lower() == "true"

    def _get_redis(self) -> Any:
        """Return active Redis client, retrying failed connections after a 30s cooldown (SEC-06)."""
        url = os.environ.get("REDIS_URL", "").strip()
        if not url:
            self._redis_client = None
            return None
        now = time.monotonic()
        if url == self._redis_url_checked and self._redis_client is not None:
            return self._redis_client
        if url == self._redis_url_checked and now < self._redis_next_retry_at:
            return None
        self._redis_url_checked = url
        try:
            import redis  # type: ignore[import-untyped]
            client = redis.from_url(url, socket_connect_timeout=0.5, socket_timeout=0.5)
            client.ping()
            self._redis_client = client
            self._redis_next_retry_at = 0.0
        except Exception:
            self._redis_client = None
            self._redis_next_retry_at = now + 30.0
        return self._redis_client

    def _raise_429(self, key: str) -> None:
        record_domain_event(
            "auth_rate_limited",
            details={"rate_key_prefix": key.split(":")[0]},
            metric_name="rate_limited_total",
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts; please try again later.",
        )

    def check_and_record(
        self,
        key: str,
        max_events: int,
        window_seconds: int,
        db: Optional[Session] = None,
    ) -> None:
        """Atomically verify limit and record an attempt (multi-worker safe via Redis or DB lock — SEC-06/DEL-01)."""
        if self._disabled():
            return

        r_client = self._get_redis()
        if r_client is not None:
            try:
                count = int(r_client.eval(_REDIS_RL_LUA, 1, f"mineopt:rl:{key}", int(window_seconds * 1000)))
                if count > max_events:
                    self._raise_429(key)
                return
            except HTTPException:
                raise
            except Exception:
                self._redis_client = None
                self._redis_next_retry_at = time.monotonic() + 30.0
                logger.warning("Redis rate limiter unavailable; falling back to DB/memory.")

        if db is not None:
            import hashlib
            from contextlib import nullcontext
            from sqlalchemy import text

            cutoff_dt = datetime.now(timezone.utc) - timedelta(seconds=window_seconds)
            now_dt = datetime.now(timezone.utc)
            now_mono = time.monotonic()
            bind = db.get_bind()
            dialect = getattr(getattr(bind, "dialect", None), "name", "")
            sqlite_lock_ctx: Any = nullcontext()
            if dialect == "sqlite":
                # SEC-R5: Fail closed if distributed limiter is required; otherwise serialize
                # with a real cross-process OS file lock (no silent exception swallow).
                if os.environ.get("REQUIRE_DISTRIBUTED_RATE_LIMIT", "false").lower() == "true":
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Distributed rate limiter required but unavailable",
                    )
                db_file = getattr(getattr(bind, "url", None), "database", None)
                if db_file and db_file != ":memory:":
                    lock_path = f"{db_file}.ratelimit.lock"
                else:
                    lock_path = os.path.join(tempfile.gettempdir(), "mineopt_sqlite_rl.lock")
                sqlite_lock_ctx = _sqlite_rate_limit_file_lock(lock_path)

            with self._lock, sqlite_lock_ctx:
                if dialect == "postgresql":
                    lock_id = int.from_bytes(
                        hashlib.sha256(f"mineopt:rl:{key}".encode("utf-8")).digest()[:8],
                        "big",
                        signed=True,
                    )
                    db.execute(text("SELECT pg_advisory_xact_lock(:lid)"), {"lid": lock_id})

                # Periodic global pruning prevents unbounded table growth (DEL-01)
                if now_mono - self._last_global_prune_at >= 60.0:
                    global_cutoff = now_dt - timedelta(hours=1)
                    (
                        db.query(models_core.AuthRateLimitEvent)
                        .filter(models_core.AuthRateLimitEvent.created_at < global_cutoff)
                        .delete(synchronize_session=False)
                    )
                    self._last_global_prune_at = now_mono

                (
                    db.query(models_core.AuthRateLimitEvent)
                    .filter(
                        models_core.AuthRateLimitEvent.rate_key == key,
                        models_core.AuthRateLimitEvent.created_at < cutoff_dt,
                    )
                    .delete(synchronize_session=False)
                )
                current = (
                    db.query(models_core.AuthRateLimitEvent)
                    .filter(
                        models_core.AuthRateLimitEvent.rate_key == key,
                        models_core.AuthRateLimitEvent.created_at >= cutoff_dt,
                    )
                    .count()
                )
                if current >= max_events:
                    db.commit()
                    self._raise_429(key)
                db.add(
                    models_core.AuthRateLimitEvent(
                        rate_key=key,
                        created_at=now_dt,
                    )
                )
                db.commit()
            return

        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._events[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= max_events:
                self._raise_429(key)
            dq.append(now)

    def check(self, key: str, max_events: int, window_seconds: int) -> None:
        if self._disabled():
            return
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._events[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= max_events:
                self._raise_429(key)

    def record(self, key: str) -> None:
        if self._disabled():
            return
        with self._lock:
            self._events[key].append(time.monotonic())

    def clear_key(self, key: str, db: Optional[Session] = None) -> None:
        with self._lock:
            self._events.pop(key, None)
            if db is not None:
                (
                    db.query(models_core.AuthRateLimitEvent)
                    .filter(models_core.AuthRateLimitEvent.rate_key == key)
                    .delete(synchronize_session=False)
                )
                db.commit()
        r_client = self._get_redis()
        if r_client is not None:
            try:
                r_client.delete(f"mineopt:rl:{key}")
            except Exception:
                pass


auth_rate_limiter = AuthRateLimiter()


def get_authorized_site_ids(user: UserContext) -> Optional[List[str]]:
    """Return None for unrestricted/admin users, or the list of authorized site IDs."""
    if user.is_admin or "*" in user.site_access:
        return None
    return list(user.site_access)


def assert_site_access(
    db: Session,
    user: UserContext,
    site_id: Optional[str],
    resource_type: str = "site",
    resource_id: Optional[str] = None,
) -> None:
    """Enforce that `user` may access `site_id`, logging and raising 403 on denial."""
    if not site_id:
        return
    if not site_access_checker.can_access_site(user, site_id):
        increment_metric("cross_site_denied_total")
        audit_logger.log(
            db=db,
            user_id=user.user_id,
            username=user.username,
            action="access_denied",
            resource_type=resource_type,
            resource_id=resource_id or site_id,
            site_id=site_id,
            success=False,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied to site {site_id}",
        )


def filter_query_by_site(query, site_column, user: UserContext):
    """Restrict a SQLAlchemy query to sites accessible by `user`."""
    if user.is_admin or "*" in user.site_access:
        return query
    if not user.site_access:
        return query.filter(site_column.in_([]))
    return query.filter(site_column.in_(user.site_access))


def scope_query_to_user_sites(
    query,
    site_column,
    user: UserContext,
    site_id: Optional[str] = None,
    db: Optional[Session] = None,
):
    """Scope a query to `site_id` (checking access) or all sites authorized for `user`."""
    if site_id:
        if db is not None:
            assert_site_access(db, user, site_id)
        elif not site_access_checker.can_access_site(user, site_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied to site {site_id}",
            )
        return query.filter(site_column == site_id)
    return filter_query_by_site(query, site_column, user)


_WRITE_ROLES = {"admin", "planner", "geologist", "operator"}
_SITE_WRITE_ACCESS_LEVELS = {"write", "planner", "geologist", "operator", "admin"}


def user_can_write_site(
    db: Session,
    user: UserContext,
    site_id: Optional[str] = None,
) -> bool:
    """Return True iff `user` has effective write permission on `site_id`.

    Effective permission is the intersection (minimum) of global role and per-site
    `UserSiteAccess.access_level`, so a global planner with site `access_level="viewer"`
    or `"read"` is read-only on that site.
    """
    if user.is_admin:
        return True
    if not any(r in _WRITE_ROLES for r in user.roles):
        return False
    if not site_id:
        return True
    from .tenant_guard import tenant_bypass

    with tenant_bypass(db):
        entry = (
            db.query(models_core.UserSiteAccess)
            .filter(
                models_core.UserSiteAccess.user_id == user.user_id,
                models_core.UserSiteAccess.site_id == site_id,
            )
            .first()
        )
    if entry is not None:
        return str(entry.access_level or "").strip().lower() in _SITE_WRITE_ACCESS_LEVELS
    return "*" in user.site_access


_READ_ONLY_POST_PATHS = {
    "/reporting/query",
    "/reporting/pack",
    "/quality/blend",
    "/quality/calculate-blend",
    "/quality/check-constraints",
    "/quality/convert-basis",
    "/quality/simulate",
    "/quality/simulate/quick",
    "/csv/export/batch",
    "/crs/transform",
    "/crs/transform-point",
    "/crs/validate",
    "/crs/transform-file",
    "/files/parse/dxf",
    "/files/parse/dxf/preview",
    "/files/parse/surpac",
    "/files/parse/tabular",
    "/files/export/dxf",
    "/files/export/dxf/contours",
    "/files/export/dxf/contours-body",
    "/files/export/surpac",
    "/files/export/csv",
    "/flow/wash-plants/simulate-circuit",
    "/geology/reserves/evaluate-polygon",
    "/geology/grid-math",
    "/haulage/evaluate-route",
    "/haulage/fleet-sizing",
    "/design/cut-fill-volume",
    "/design/section-slice",
    "/design/audit-ramp",
    "/design/pit-optimizer/run",
    "/surfaces/volume-between",
    "/surfaces/seam-tonnage",
    "/surface-tools/profile",
    "/surface-tools/isopach",
    "/surface-tools/drape",
    "/surface-tools/sample-line",
    "/surface-tools/sample-points",
    "/raster/sample-line",
    "/raster/sample-points",
    "/blockmodels/variogram",
    "/boreholes/fence-correlation",
}
_READ_ONLY_POST_PATTERNS = (
    re.compile(r"^/reporting/generate/[^/]+$"),
    re.compile(r"^/reporting/export/(?:json|csv|html|pdf)/[^/]+$"),
    re.compile(r"^/reporting/site/[^/]+/compliance-report$"),
    re.compile(r"^/budget/scenarios/[^/]+/evaluate$"),
    re.compile(r"^/budget/scenarios/[^/]+/monte-carlo$"),
    re.compile(r"^/budget/site/[^/]+/compare$"),
    re.compile(r"^/blockmodels/[^/]+/reserves$"),
    re.compile(r"^/flow/wash-plants/[^/]+/simulate-circuit$"),
    re.compile(r"^/wash-plants/tables/[^/]+/interpolate$"),
    re.compile(r"^/wash-plants/tables/[^/]+/find-cutpoint-target$"),
    re.compile(r"^/wash-plants/tables/[^/]+/optimize-cutpoint$"),
)
_SELF_SERVICE_PATHS = {"/settings/preferences"}


def _singularize_id_list_key(key: str) -> str:
    """Convert `*_ids` key to singular `*_id` key (e.g. `surface_ids` -> `surface_id`)."""
    if key.endswith("_ids"):
        return key[:-1]
    return key


_CANDIDATE_ALIAS_KEYS: Dict[str, str] = {
    "string_id_1": "string_id",
    "string_id_2": "string_id",
    "from": "node_id",
    "to": "node_id",
    "borehole_id": "collar_id",
    "default_site_id": "site_id",
    "horizon_start_period": "period_id",
    "horizon_end_period": "period_id",
    "period_available_from": "period_id",
}


def _is_json_media_type(content_type: str) -> bool:
    """Return True for application/json and any structured +json media type."""
    media = (content_type or "").split(";", 1)[0].strip().lower()
    if not media:
        return False
    return media == "application/json" or media.endswith("+json") or media.endswith("/json")


def _extract_candidate_id_pairs(
    obj: Any, out: List[Tuple[str, str]], parent_key: str = ""
) -> None:
    """Recursively collect all `(key, id_value)` pairs from JSON dicts/lists."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                continue
            if k in _CANDIDATE_ALIAS_KEYS and isinstance(v, str) and v.strip():
                out.append((_CANDIDATE_ALIAS_KEYS[k], v.strip()))
            elif k.endswith("_id") and isinstance(v, str) and v.strip():
                out.append((k, v.strip()))
            elif k.endswith("_ids"):
                singular = _singularize_id_list_key(k)
                if isinstance(v, list):
                    for item in v:
                        if isinstance(item, str) and item.strip():
                            out.append((singular, item.strip()))
                elif isinstance(v, str) and v.strip():
                    for item in v.split(","):
                        if item.strip():
                            out.append((singular, item.strip()))
            elif isinstance(v, (dict, list)):
                _extract_candidate_id_pairs(v, out, k)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _extract_candidate_id_pairs(item, out, parent_key)


_SUPPORTED_TENANT_ID_KEYS: Set[str] = {
    "site_id",
    "default_site_id",
    "version_id",
    "schedule_version_id",
    "parent_schedule_version_id",
    "target_version_id",
    "base_version_id",
    "compare_version_id",
    "version_a_id",
    "version_b_id",
    "comparison_id",
    "run_id",
    "request_id",
    "job_id",
    "task_id",
    "network_id",
    "scenario_id",
    "surface_id",
    "base_surface_id",
    "pit_surface_id",
    "top_surface_id",
    "design_surface_id",
    "upper_surface_id",
    "lower_surface_id",
    "roof_surface_id",
    "floor_surface_id",
    "surface_a_id",
    "surface_b_id",
    "dtm_surface_id",
    "terrain_surface_id",
    "seam_surface_id",
    "clip_to_surface_id",
    "carve_into_surface_id",
    "raster_id",
    "string_id",
    "string_id_1",
    "string_id_2",
    "boundary_string_id",
    "crest_string_id",
    "toe_string_id",
    "centerline_string_id",
    "haul_string_id",
    "ramp_string_id",
    "model_id",
    "block_model_id",
    "calendar_id",
    "collar_id",
    "borehole_id",
    "interval_id",
    "table_id",
    "wash_table_id",
    "circuit_id",
    "area_id",
    "activity_area_id",
    "linked_activity_area_id",
    "predecessor_area_id",
    "successor_area_id",
    "activity_id",
    "predecessor_activity_id",
    "successor_activity_id",
    "resource_id",
    "operating_resource_id",
    "material_type_id",
    "field_id",
    "quality_field_id",
    "unit_id",
    "equipment_unit_id",
    "crew_id",
    "template_id",
    "roster_template_id",
    "personnel_id",
    "window_id",
    "annotation_id",
    "horizon_id",
    "parent_horizon_id",
    "demand_id",
    "demand_schedule_id",
    "order_id",
    "rule_id",
    "assignment_id",
    "qualification_id",
    "required_qualification_id",
    "fatigue_rule_set_id",
    "rule_set_id",
    "profile_id",
    "objective_profile_id",
    "period_id",
    "horizon_start_period_id",
    "horizon_end_period_id",
    "planned_start_period_id",
    "planned_end_period_id",
    "target_id",
    "objective_id",
    "spec_id",
    "build_spec_id",
    "staged_config_id",
    "pile_state_id",
    "parcel_id",
    "node_id",
    "plant_node_id",
    "reject_destination_node_id",
    "from_node_id",
    "to_node_id",
    "source_node_id",
    "dest_node_id",
    "destination_node_id",
    "preferred_destination_node_id",
    "arc_id",
    "entity_id",
    "linked_entity_id",
}


def _resolve_candidate_site_ids(
    db: Session, id_pairs: List[Tuple[str, str]]
) -> Set[str]:
    """Resolve owning site_id(s) for all path/query/body/form resource identifiers."""
    from ..domain import (
        Activity,
        ActivityArea,
        ArcQualityObjective,
        BlockModelDefinition,
        BlockModelRun,
        BoreholeCollar,
        BoreholeInterval,
        BuildSpec,
        CADAnnotation,
        CADString,
        Calendar,
        Crew,
        CustomerOrder,
        DemandSchedule,
        EquipmentUnit,
        FatigueRuleSet,
        FlowArc,
        FlowNetwork,
        FlowNode,
        HorizonTarget,
        LeaveAndMaintenanceWindow,
        MaterialType,
        MineBudgetScenario,
        ObjectiveProfile,
        OptimizationJob,
        Parcel,
        Period,
        Personnel,
        PlanningHorizon,
        PrecedenceRule,
        ProcessingCircuit,
        Qualification,
        QualityField,
        RasterOverlay,
        Resource,
        RosterTemplate,
        ScheduleRunRequest,
        ScheduleVersion,
        ShiftAssignment,
        StagedPileState,
        StagedStockpileConfig,
        Surface,
        SurfaceComparison,
        SurfaceVersion,
        Task,
        WashTable,
    )

    resolved: Set[str] = set()

    def _add(val: Optional[str]) -> None:
        if val:
            resolved.add(str(val))

    direct_model_map = {
        "network_id": (FlowNetwork, "network_id"),
        "scenario_id": (MineBudgetScenario, "scenario_id"),
        "surface_id": (Surface, "surface_id"),
        "base_surface_id": (Surface, "surface_id"),
        "pit_surface_id": (Surface, "surface_id"),
        "top_surface_id": (Surface, "surface_id"),
        "design_surface_id": (Surface, "surface_id"),
        "upper_surface_id": (Surface, "surface_id"),
        "lower_surface_id": (Surface, "surface_id"),
        "roof_surface_id": (Surface, "surface_id"),
        "floor_surface_id": (Surface, "surface_id"),
        "surface_a_id": (Surface, "surface_id"),
        "surface_b_id": (Surface, "surface_id"),
        "dtm_surface_id": (Surface, "surface_id"),
        "terrain_surface_id": (Surface, "surface_id"),
        "seam_surface_id": (Surface, "surface_id"),
        "clip_to_surface_id": (Surface, "surface_id"),
        "carve_into_surface_id": (Surface, "surface_id"),
        "raster_id": (RasterOverlay, "raster_id"),
        "string_id": (CADString, "string_id"),
        "string_id_1": (CADString, "string_id"),
        "string_id_2": (CADString, "string_id"),
        "boundary_string_id": (CADString, "string_id"),
        "crest_string_id": (CADString, "string_id"),
        "toe_string_id": (CADString, "string_id"),
        "centerline_string_id": (CADString, "string_id"),
        "haul_string_id": (CADString, "string_id"),
        "ramp_string_id": (CADString, "string_id"),
        "model_id": (BlockModelDefinition, "model_id"),
        "block_model_id": (BlockModelDefinition, "model_id"),
        "calendar_id": (Calendar, "calendar_id"),
        "collar_id": (BoreholeCollar, "collar_id"),
        "borehole_id": (BoreholeCollar, "collar_id"),
        "table_id": (WashTable, "wash_table_id"),
        "wash_table_id": (WashTable, "wash_table_id"),
        "circuit_id": (ProcessingCircuit, "circuit_id"),
        "area_id": (ActivityArea, "area_id"),
        "activity_area_id": (ActivityArea, "area_id"),
        "linked_activity_area_id": (ActivityArea, "area_id"),
        "predecessor_area_id": (ActivityArea, "area_id"),
        "successor_area_id": (ActivityArea, "area_id"),
        "activity_id": (Activity, "activity_id"),
        "predecessor_activity_id": (Activity, "activity_id"),
        "successor_activity_id": (Activity, "activity_id"),
        "resource_id": (Resource, "resource_id"),
        "operating_resource_id": (Resource, "resource_id"),
        "material_type_id": (MaterialType, "material_type_id"),
        "parcel_id": (Parcel, "parcel_id"),
        "field_id": (QualityField, "quality_field_id"),
        "quality_field_id": (QualityField, "quality_field_id"),
        "unit_id": (EquipmentUnit, "unit_id"),
        "equipment_unit_id": (EquipmentUnit, "unit_id"),
        "crew_id": (Crew, "crew_id"),
        "template_id": (RosterTemplate, "template_id"),
        "roster_template_id": (RosterTemplate, "template_id"),
        "personnel_id": (Personnel, "personnel_id"),
        "window_id": (LeaveAndMaintenanceWindow, "window_id"),
        "annotation_id": (CADAnnotation, "annotation_id"),
        "horizon_id": (PlanningHorizon, "horizon_id"),
        "parent_horizon_id": (PlanningHorizon, "horizon_id"),
        "demand_id": (DemandSchedule, "demand_id"),
        "demand_schedule_id": (DemandSchedule, "demand_id"),
        "order_id": (CustomerOrder, "order_id"),
        "rule_id": (PrecedenceRule, "rule_id"),
        "assignment_id": (ShiftAssignment, "assignment_id"),
        "qualification_id": (Qualification, "qualification_id"),
        "required_qualification_id": (Qualification, "qualification_id"),
        "fatigue_rule_set_id": (FatigueRuleSet, "rule_set_id"),
        "rule_set_id": (FatigueRuleSet, "rule_set_id"),
        "profile_id": (ObjectiveProfile, "profile_id"),
        "objective_profile_id": (ObjectiveProfile, "profile_id"),
    }

    version_keys = {
        "version_id",
        "schedule_version_id",
        "parent_schedule_version_id",
        "target_version_id",
        "base_version_id",
        "compare_version_id",
        "version_a_id",
        "version_b_id",
    }
    period_keys = {
        "period_id",
        "horizon_start_period_id",
        "horizon_end_period_id",
        "planned_start_period_id",
        "planned_end_period_id",
    }
    node_keys = {
        "node_id",
        "plant_node_id",
        "reject_destination_node_id",
        "from_node_id",
        "to_node_id",
        "source_node_id",
        "dest_node_id",
        "destination_node_id",
        "preferred_destination_node_id",
    }

    seen: Set[Tuple[str, str]] = set()
    for key, val in id_pairs:
        if not val or (key, val) in seen:
            continue
        seen.add((key, val))

        if key == "site_id":
            _add(val)
            continue

        if key in direct_model_map:
            model, pk_col = direct_model_map[key]
            if hasattr(model, pk_col) and hasattr(model, "site_id"):
                row = db.query(model.site_id).filter(getattr(model, pk_col) == val).first()
                if row:
                    _add(row[0])
            continue

        if key in version_keys:
            row = db.query(ScheduleVersion.site_id).filter_by(version_id=val).first()
            if row:
                _add(row[0])
            srow = (
                db.query(Surface.site_id)
                .join(SurfaceVersion, SurfaceVersion.surface_id == Surface.surface_id)
                .filter(SurfaceVersion.version_id == val)
                .first()
            )
            if srow:
                _add(srow[0])
            continue

        if key == "comparison_id":
            comp = (
                db.query(SurfaceComparison.base_version_id, SurfaceComparison.compare_version_id)
                .filter(SurfaceComparison.comparison_id == val)
                .first()
            )
            if comp:
                for cv in (comp[0], comp[1]):
                    if cv:
                        srow = (
                            db.query(Surface.site_id)
                            .join(SurfaceVersion, SurfaceVersion.surface_id == Surface.surface_id)
                            .filter(SurfaceVersion.version_id == cv)
                            .first()
                        )
                        if srow:
                            _add(srow[0])
            continue

        if key in ("run_id", "request_id"):
            rrow = (
                db.query(ScheduleRunRequest.site_id)
                .filter(ScheduleRunRequest.request_id == val)
                .first()
            )
            if rrow:
                _add(rrow[0])
            if key == "run_id":
                brow = (
                    db.query(BlockModelDefinition.site_id)
                    .join(BlockModelRun, BlockModelRun.model_id == BlockModelDefinition.model_id)
                    .filter(BlockModelRun.run_id == val)
                    .first()
                )
                if brow:
                    _add(brow[0])
            continue

        if key == "job_id":
            jrow = (
                db.query(OptimizationJob.site_id)
                .filter(OptimizationJob.job_id == val)
                .first()
            )
            if jrow:
                _add(jrow[0])
            continue

        if key == "task_id":
            row = (
                db.query(ScheduleVersion.site_id)
                .join(Task, Task.schedule_version_id == ScheduleVersion.version_id)
                .filter(Task.task_id == val)
                .first()
            )
            if row:
                _add(row[0])
            continue

        if key in period_keys:
            row = (
                db.query(Calendar.site_id)
                .join(Period, Period.calendar_id == Calendar.calendar_id)
                .filter(Period.period_id == val)
                .first()
            )
            if row:
                _add(row[0])
            continue

        if key == "target_id":
            trow = (
                db.query(PlanningHorizon.site_id)
                .join(HorizonTarget, HorizonTarget.horizon_id == PlanningHorizon.horizon_id)
                .filter(HorizonTarget.target_id == val)
                .first()
            )
            if trow:
                _add(trow[0])
            prow = db.query(Personnel.site_id).filter(Personnel.personnel_id == val).first()
            if prow:
                _add(prow[0])
            erow = db.query(EquipmentUnit.site_id).filter(EquipmentUnit.unit_id == val).first()
            if erow:
                _add(erow[0])
            continue

        if key == "objective_id":
            row = (
                db.query(FlowNetwork.site_id)
                .join(FlowArc, FlowArc.network_id == FlowNetwork.network_id)
                .join(ArcQualityObjective, ArcQualityObjective.arc_id == FlowArc.arc_id)
                .filter(ArcQualityObjective.objective_id == val)
                .first()
            )
            if row:
                _add(row[0])
            continue

        if key in ("spec_id", "build_spec_id"):
            row = (
                db.query(FlowNetwork.site_id)
                .join(FlowNode, FlowNode.network_id == FlowNetwork.network_id)
                .join(StagedStockpileConfig, StagedStockpileConfig.node_id == FlowNode.node_id)
                .join(BuildSpec, BuildSpec.staged_config_id == StagedStockpileConfig.config_id)
                .filter(BuildSpec.spec_id == val)
                .first()
            )
            if row:
                _add(row[0])
            continue

        if key in node_keys:
            row = (
                db.query(FlowNetwork.site_id)
                .join(FlowNode, FlowNode.network_id == FlowNetwork.network_id)
                .filter(FlowNode.node_id == val)
                .first()
            )
            if row:
                _add(row[0])
            continue

        if key == "arc_id":
            row = (
                db.query(FlowNetwork.site_id)
                .join(FlowArc, FlowArc.network_id == FlowNetwork.network_id)
                .filter(FlowArc.arc_id == val)
                .first()
            )
            if row:
                _add(row[0])
            continue

        if key == "default_site_id":
            _add(val)
            continue

        if key == "interval_id":
            irow = (
                db.query(BoreholeCollar.site_id)
                .join(BoreholeInterval, BoreholeInterval.collar_id == BoreholeCollar.collar_id)
                .filter(BoreholeInterval.interval_id == val)
                .first()
            )
            if irow:
                _add(irow[0])
            continue

        if key == "staged_config_id":
            scrow = (
                db.query(FlowNetwork.site_id)
                .join(FlowNode, FlowNode.network_id == FlowNetwork.network_id)
                .join(StagedStockpileConfig, StagedStockpileConfig.node_id == FlowNode.node_id)
                .filter(StagedStockpileConfig.config_id == val)
                .first()
            )
            if scrow:
                _add(scrow[0])
            continue

        if key == "pile_state_id":
            psrow = (
                db.query(FlowNetwork.site_id)
                .join(FlowNode, FlowNode.network_id == FlowNetwork.network_id)
                .join(StagedStockpileConfig, StagedStockpileConfig.node_id == FlowNode.node_id)
                .join(StagedPileState, StagedPileState.staged_config_id == StagedStockpileConfig.config_id)
                .filter(StagedPileState.state_id == val)
                .first()
            )
            if psrow:
                _add(psrow[0])
            continue

        if key in ("entity_id", "linked_entity_id"):
            for ent_model, ent_pk in (
                (Surface, "surface_id"),
                (CADString, "string_id"),
                (BoreholeCollar, "collar_id"),
                (ActivityArea, "area_id"),
                (Activity, "activity_id"),
                (BlockModelDefinition, "model_id"),
                (RasterOverlay, "raster_id"),
                (EquipmentUnit, "unit_id"),
                (Resource, "resource_id"),
                (ScheduleVersion, "version_id"),
                (MaterialType, "material_type_id"),
                (QualityField, "quality_field_id"),
                (Calendar, "calendar_id"),
                (PlanningHorizon, "horizon_id"),
                (PrecedenceRule, "rule_id"),
                (DemandSchedule, "demand_id"),
                (CustomerOrder, "order_id"),
                (WashTable, "wash_table_id"),
                (Crew, "crew_id"),
                (Personnel, "personnel_id"),
                (ShiftAssignment, "assignment_id"),
                (MineBudgetScenario, "scenario_id"),
                (FlowNetwork, "network_id"),
                (Parcel, "parcel_id"),
                (OptimizationJob, "job_id"),
            ):
                erow = (
                    db.query(ent_model.site_id)
                    .filter(getattr(ent_model, ent_pk) == val)
                    .first()
                )
                if erow:
                    _add(erow[0])
            fnrow = (
                db.query(FlowNetwork.site_id)
                .join(FlowNode, FlowNode.network_id == FlowNetwork.network_id)
                .filter(FlowNode.node_id == val)
                .first()
            )
            if fnrow:
                _add(fnrow[0])
            trow = (
                db.query(ScheduleVersion.site_id)
                .join(Task, Task.schedule_version_id == ScheduleVersion.version_id)
                .filter(Task.task_id == val)
                .first()
            )
            if trow:
                _add(trow[0])
            arow = (
                db.query(CADAnnotation.site_id)
                .filter(CADAnnotation.linked_entity_id == val)
                .all()
            )
            for row in arow:
                _add(row[0])

    return resolved


async def enforce_site_scope(
    request: Request,
    current_user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserContext:
    """Central RBAC write-check, outer tenant check & ORM session tenant binding."""
    from .tenant_guard import bind_tenant_session, tenant_bypass

    bind_tenant_session(db, current_user)
    if current_user.is_admin:
        return current_user

    path = request.url.path.rstrip("/")
    is_write_request = (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and not (
            request.method == "POST"
            and (
                path in _READ_ONLY_POST_PATHS
                or any(p.match(path) for p in _READ_ONLY_POST_PATTERNS)
            )
        )
        and path not in _SELF_SERVICE_PATHS
    )
    if is_write_request and not any(r in _WRITE_ROLES for r in current_user.roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Write access requires planner, geologist, operator, or admin role",
        )

    id_pairs: List[Tuple[str, str]] = []
    for k, v in request.path_params.items():
        if isinstance(v, str) and v.strip():
            id_pairs.append((k, v.strip()))
    for k, v in request.query_params.multi_items():
        if isinstance(v, str) and v.strip():
            if k in _CANDIDATE_ALIAS_KEYS:
                id_pairs.append((_CANDIDATE_ALIAS_KEYS[k], v.strip()))
            elif k.endswith("_id"):
                id_pairs.append((k, v.strip()))
            elif k.endswith("_ids"):
                singular = _singularize_id_list_key(k)
                for item in v.split(","):
                    if item.strip():
                        id_pairs.append((singular, item.strip()))

    content_type = request.headers.get("content-type", "")
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if _is_json_media_type(content_type):
            raw_body = await request.body()
            if raw_body and raw_body.strip():
                try:
                    parsed = json.loads(raw_body)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid JSON payload",
                    ) from exc
                _extract_candidate_id_pairs(parsed, id_pairs)
        elif "multipart/form-data" in content_type.lower() or "application/x-www-form-urlencoded" in content_type.lower():
            try:
                form = await request.form()
                for k, v in form.multi_items():
                    if not isinstance(v, str) or not v.strip():
                        continue
                    if k in _CANDIDATE_ALIAS_KEYS:
                        id_pairs.append((_CANDIDATE_ALIAS_KEYS[k], v.strip()))
                    elif k.endswith("_id"):
                        id_pairs.append((k, v.strip()))
                    elif k.endswith("_ids"):
                        singular = _singularize_id_list_key(k)
                        for item in v.split(","):
                            if item.strip():
                                id_pairs.append((singular, item.strip()))
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid form payload",
                ) from exc

    with tenant_bypass(db):
        resolved_sites = _resolve_candidate_site_ids(db, id_pairs)
    for sid in resolved_sites:
        assert_site_access(db, current_user, sid, resource_type="site", resource_id=sid)
        if is_write_request and not user_can_write_site(db, current_user, sid):
            increment_metric("cross_site_denied_total")
            audit_logger.log(
                db=db,
                user_id=current_user.user_id,
                username=current_user.username,
                action="write_denied_site_readonly",
                resource_type="site",
                resource_id=sid,
                site_id=sid,
                success=False,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Write access denied for site {sid} (site access is read-only)",
            )

    return current_user


def require_site_access(site_id: str):
    """Require authenticated user to have access to `site_id`."""

    def check_access(
        user: UserContext = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> UserContext:
        assert_site_access(db, user, site_id, resource_type="site", resource_id=site_id)
        return user

    return check_access
