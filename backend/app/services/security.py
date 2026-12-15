"""
Security, RBAC, DB-backed Session Management, and Persistent Audit Logging.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any, Dict, List, Optional
import uuid

from fastapi import Depends, HTTPException, status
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
