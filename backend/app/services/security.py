"""
Security, RBAC, DB-backed Session Management, and Persistent Audit Logging.
"""

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional, Set
import uuid

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain import models_core
from .auth_service import AuthService, REFRESH_TOKEN_EXPIRE_DAYS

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
        return [s for s in sessions if _as_utc(s.expires_at) and _as_utc(s.expires_at) > now]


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
            details=json.dumps(details or {}),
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
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"One of roles {sorted(allowed)} required",
            )
        return user

    return check_roles


class AuthRateLimiter:
    """In-memory sliding-window rate limiter for login and registration endpoints."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: Dict[str, deque] = defaultdict(deque)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()

    def _disabled(self) -> bool:
        return os.environ.get("DISABLE_AUTH_RATE_LIMIT", "false").lower() == "true"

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
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many authentication attempts; please try again later.",
                )

    def record(self, key: str) -> None:
        if self._disabled():
            return
        with self._lock:
            self._events[key].append(time.monotonic())

    def clear_key(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)


auth_rate_limiter = AuthRateLimiter()


def filter_query_by_site(query, site_column, user: UserContext):
    """Restrict a SQLAlchemy query to sites accessible by `user`."""
    if user.is_admin or "*" in user.site_access:
        return query
    if not user.site_access:
        return query.filter(site_column.in_([]))
    return query.filter(site_column.in_(user.site_access))


_WRITE_ROLES = {"admin", "planner", "geologist", "operator"}
_READ_ONLY_POST_PATHS = {"/reporting/query", "/quality/calculate-blend"}
_SELF_SERVICE_PATHS = {"/settings/preferences"}


def _resolve_candidate_site_ids(db: Session, ids: Dict[str, str]) -> Set[str]:
    """Resolve owning site_id(s) for path/query/body resource identifiers."""
    from ..domain import (
        ActivityArea,
        BlockModelDefinition,
        BoreholeCollar,
        CADString,
        Calendar,
        Crew,
        CustomerOrder,
        DemandSchedule,
        EquipmentUnit,
        FlowArc,
        FlowNetwork,
        FlowNode,
        LeaveAndMaintenanceWindow,
        MaterialType,
        MineBudgetScenario,
        Period,
        Personnel,
        QualityField,
        RasterOverlay,
        Resource,
        RosterTemplate,
        ScheduleVersion,
        Surface,
        Task,
        WashTable,
    )

    resolved: Set[str] = set()
    if ids.get("site_id"):
        resolved.add(ids["site_id"])

    def _add(val: Optional[str]) -> None:
        if val:
            resolved.add(str(val))

    for key in ("version_id", "schedule_version_id"):
        vid = ids.get(key)
        if vid:
            row = db.query(ScheduleVersion.site_id).filter_by(version_id=vid).first()
            if row:
                _add(row[0])

    if ids.get("task_id"):
        row = (
            db.query(ScheduleVersion.site_id)
            .join(Task, Task.schedule_version_id == ScheduleVersion.version_id)
            .filter(Task.task_id == ids["task_id"])
            .first()
        )
        if row:
            _add(row[0])

    direct_lookups = (
        ("network_id", FlowNetwork, "network_id", "site_id"),
        ("scenario_id", MineBudgetScenario, "scenario_id", "site_id"),
        ("surface_id", Surface, "surface_id", "site_id"),
        ("raster_id", RasterOverlay, "raster_id", "site_id"),
        ("string_id", CADString, "string_id", "site_id"),
        ("model_id", BlockModelDefinition, "model_id", "site_id"),
        ("block_model_id", BlockModelDefinition, "model_id", "site_id"),
        ("calendar_id", Calendar, "calendar_id", "site_id"),
        ("collar_id", BoreholeCollar, "collar_id", "site_id"),
        ("table_id", WashTable, "wash_table_id", "site_id"),
        ("area_id", ActivityArea, "area_id", "site_id"),
        ("resource_id", Resource, "resource_id", "site_id"),
        ("material_type_id", MaterialType, "material_type_id", "site_id"),
        ("quality_field_id", QualityField, "quality_field_id", "site_id"),
        ("unit_id", EquipmentUnit, "unit_id", "site_id"),
        ("crew_id", Crew, "crew_id", "site_id"),
        ("template_id", RosterTemplate, "template_id", "site_id"),
        ("personnel_id", Personnel, "personnel_id", "site_id"),
        ("window_id", LeaveAndMaintenanceWindow, "window_id", "site_id"),
    )
    for param, model, pk_col, site_col in direct_lookups:
        val = ids.get(param)
        if not val or not hasattr(model, pk_col) or not hasattr(model, site_col):
            continue
        row = db.query(getattr(model, site_col)).filter(getattr(model, pk_col) == val).first()
        if row:
            _add(row[0])

    if ids.get("period_id"):
        row = (
            db.query(Calendar.site_id)
            .join(Period, Period.calendar_id == Calendar.calendar_id)
            .filter(Period.period_id == ids["period_id"])
            .first()
        )
        if row:
            _add(row[0])

    if ids.get("order_id") and hasattr(DemandSchedule, "site_id") and hasattr(CustomerOrder, "demand_schedule_id"):
        row = (
            db.query(DemandSchedule.site_id)
            .join(CustomerOrder, CustomerOrder.demand_schedule_id == DemandSchedule.demand_schedule_id)
            .filter(CustomerOrder.order_id == ids["order_id"])
            .first()
        )
        if row:
            _add(row[0])

    for param, child_model, pk_col in (
        ("node_id", FlowNode, "node_id"),
        ("arc_id", FlowArc, "arc_id"),
    ):
        val = ids.get(param)
        if val:
            row = (
                db.query(FlowNetwork.site_id)
                .join(child_model, child_model.network_id == FlowNetwork.network_id)
                .filter(getattr(child_model, pk_col) == val)
                .first()
            )
            if row:
                _add(row[0])

    return resolved


async def enforce_site_scope(
    request: Request,
    current_user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserContext:
    """Central RBAC write-check & tenant site-access guard across business routers."""
    if current_user.is_admin:
        return current_user

    path = request.url.path.rstrip("/")
    if (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and path not in _READ_ONLY_POST_PATHS
        and path not in _SELF_SERVICE_PATHS
        and not any(r in _WRITE_ROLES for r in current_user.roles)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Write access requires planner, geologist, operator, or admin role",
        )

    ids: Dict[str, str] = {}
    for k, v in request.path_params.items():
        if isinstance(v, str) and v:
            ids[k] = v
    for k, v in request.query_params.items():
        if isinstance(v, str) and v and k.endswith("_id"):
            ids.setdefault(k, v)

    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type.lower() and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        try:
            raw_body = await request.body()
            if raw_body:
                parsed = json.loads(raw_body)
                if isinstance(parsed, dict):
                    for k, v in parsed.items():
                        if isinstance(v, str) and v and k.endswith("_id"):
                            ids.setdefault(k, v)
        except Exception:
            pass

    for sid in _resolve_candidate_site_ids(db, ids):
        if not site_access_checker.can_access_site(current_user, sid):
            audit_logger.log(
                db=db,
                user_id=current_user.user_id,
                username=current_user.username,
                action="access_denied",
                resource_type="site",
                resource_id=sid,
                site_id=sid,
                success=False,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied to site {sid}",
            )

    return current_user


def require_site_access(site_id: str):
    """Require authenticated user to have access to `site_id`."""

    def check_access(
        user: UserContext = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> UserContext:
        if not site_access_checker.can_access_site(user, site_id):
            audit_logger.log(
                db=db,
                user_id=user.user_id,
                username=user.username,
                action="access_denied",
                resource_type="site",
                resource_id=site_id,
                site_id=site_id,
                success=False,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied to site {site_id}",
            )
        return user

    return check_access
