"""Authentication, token refresh, session management, and admin audit endpoints."""

from datetime import datetime, timezone
import os
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy import update as sa_update
from sqlalchemy.orm import Session

from ..database import get_db
from ..domain import models_core
from ..services.auth_service import AuthService, REFRESH_TOKEN_EXPIRE_DAYS
from ..services.security import (
    UserContext,
    audit_logger,
    auth_rate_limiter,
    get_current_user,
    require_role,
    resolve_client_ip,
    session_manager,
    site_access_checker,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])

REFRESH_COOKIE_NAME = "mineopt_refresh_token"
# SEC-R1: Default "/" so browsers send the httpOnly cookie through "/api/auth/*"
# Vite/nginx reverse proxies that strip the "/api" prefix.
REFRESH_COOKIE_PATH = os.environ.get("REFRESH_COOKIE_PATH", "/")


def _normalize_origin(raw: str) -> Optional[str]:
    try:
        parsed = urlparse(raw.strip())
    except Exception:
        return None
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _verify_cookie_origin(request: Request) -> None:
    """SEC-R6: Reject cross-site browser Origin/Referer on cookie-authenticated auth routes."""
    raw_origin = request.headers.get("origin")
    if not raw_origin:
        raw_referer = request.headers.get("referer")
        if not raw_referer:
            return
        raw_origin = raw_referer
    origin = _normalize_origin(raw_origin)
    if not origin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid request origin",
        )
    raw_cors = os.environ.get(
        "CORS_ORIGINS",
        "http://localhost:5173,http://localhost:5174,http://localhost:3000,http://127.0.0.1:5173",
    )
    allowed = {
        norm
        for item in raw_cors.split(",")
        if item.strip() and (norm := _normalize_origin(item)) is not None
    }
    req_origin = _normalize_origin(f"{request.url.scheme}://{request.url.netloc}")
    if req_origin:
        allowed.add(req_origin)
    host = request.headers.get("host")
    if host:
        host_origin = _normalize_origin(f"{request.url.scheme}://{host}")
        if host_origin:
            allowed.add(host_origin)
    if origin not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-origin cookie request forbidden",
        )


def _cookie_secure_flag() -> bool:
    """Default Secure=True in production unless explicitly overridden via COOKIE_SECURE=false."""
    override = os.environ.get("COOKIE_SECURE", "").strip().lower()
    if override in {"false", "0", "no"}:
        return False
    if override in {"true", "1", "yes"}:
        return True
    return os.environ.get("ENVIRONMENT", "development").lower() == "production"


def _set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure_flag(),
        path=REFRESH_COOKIE_PATH,
        max_age=REFRESH_TOKEN_EXPIRE_DAYS * 86400,
    )


_DUMMY_BCRYPT_HASH = AuthService.get_password_hash("mineopt-dummy-constant-time-check")


def _clear_refresh_cookie(response: Response) -> None:
    """Clear both current default path and legacy /auth cookie path with matching flags (SEC-F02)."""
    is_secure = _cookie_secure_flag()
    paths_to_clear = {REFRESH_COOKIE_PATH, "/", "/auth"}
    for cpath in paths_to_clear:
        response.delete_cookie(
            REFRESH_COOKIE_NAME,
            path=cpath,
            httponly=True,
            samesite="lax",
            secure=is_secure,
        )


class UserCreate(BaseModel):
    """Public user registration payload."""

    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)
    email: Optional[str] = None
    display_name: Optional[str] = None


def _get_or_create_role(db: Session, name: str, permissions: list[str]) -> models_core.Role:
    role = db.query(models_core.Role).filter(models_core.Role.name == name).first()
    if not role:
        role = models_core.Role(name=name, permissions=permissions)
        db.add(role)
        db.commit()
        db.refresh(role)
    return role


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_user(
    user: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Register a least-privilege viewer account when public registration is enabled."""
    import os
    from ..services.security import auth_rate_limiter

    env = os.environ.get("ENVIRONMENT", "development").lower()
    allow_reg_env = os.environ.get("ALLOW_PUBLIC_REGISTRATION")
    if allow_reg_env is not None:
        allow_reg = allow_reg_env.lower() == "true"
    else:
        allow_reg = env != "production"
    if not allow_reg:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Public registration is disabled; contact an administrator.",
        )

    ip_address = resolve_client_ip(request)
    reg_key = f"reg:{ip_address}"
    auth_rate_limiter.check_and_record(reg_key, max_events=10, window_seconds=600, db=db)

    existing = (
        db.query(models_core.User)
        .filter(models_core.User.username == user.username)
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Username already registered")

    email_value = user.email.strip() if user.email and user.email.strip() else None
    if email_value:
        existing_email = (
            db.query(models_core.User)
            .filter(models_core.User.email == email_value)
            .first()
        )
        if existing_email:
            raise HTTPException(status_code=400, detail="Email already registered")

    viewer_role = _get_or_create_role(db, "viewer", ["SITE_READ"])

    new_user = models_core.User(
        username=user.username,
        display_name=user.display_name or user.username,
        email=email_value,
        password_hash=AuthService.get_password_hash(user.password),
        is_active=True,
    )
    new_user.roles.append(viewer_role)
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    audit_logger.log_auth_event(
        db=db,
        event_type="register",
        username=new_user.username,
        user_id=new_user.user_id,
        success=True,
        ip_address=ip_address,
    )

    return {
        "message": "User created successfully",
        "user_id": new_user.user_id,
        "username": new_user.username,
        "roles": [r.name for r in new_user.roles],
    }


@router.post("/token")
def login_for_access_token(
    request: Request,
    response: Response,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    """Authenticate user credentials against bcrypt hashes and issue JWTs + httpOnly refresh cookie."""
    # SEC-F03: Block cross-site login CSRF before checking credentials or setting cookies.
    _verify_cookie_origin(request)
    ip_address = resolve_client_ip(request)
    user_agent = request.headers.get("user-agent", "")
    username_lower = form_data.username.lower()
    login_ip_key = f"login:ip:{ip_address}"
    login_acct_key = f"login:acct:{ip_address}:{username_lower}"
    # Scoped per-IP and per-(IP, username) throttling avoids cross-IP global account-lockout DoS.
    auth_rate_limiter.check_and_record(login_ip_key, max_events=30, window_seconds=300, db=db)
    auth_rate_limiter.check_and_record(login_acct_key, max_events=10, window_seconds=300, db=db)

    user = (
        db.query(models_core.User)
        .filter(models_core.User.username == form_data.username)
        .first()
    )

    if not user or not user.is_active:
        # Constant-time dummy bcrypt check to avoid username timing oracle.
        AuthService.verify_password(form_data.password, _DUMMY_BCRYPT_HASH)
        audit_logger.log_auth_event(
            db=db,
            event_type="failed_login",
            username=form_data.username,
            success=False,
            ip_address=ip_address,
            details={"reason": "user_not_found_or_inactive"},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not AuthService.verify_password(form_data.password, user.password_hash):
        audit_logger.log_auth_event(
            db=db,
            event_type="failed_login",
            username=form_data.username,
            user_id=user.user_id,
            success=False,
            ip_address=ip_address,
            details={"reason": "invalid_password"},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    auth_rate_limiter.clear_key(login_acct_key, db=db)

    roles = [r.name.lower() for r in (user.roles or [])] or ["viewer"]
    sites = site_access_checker.get_user_sites(db, user)

    session = session_manager.create_session(
        db=db,
        user_id=user.user_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )

    claims = {
        "sub": user.username,
        "user_id": user.user_id,
        "session_id": session.session_id,
        "roles": roles,
        "sites": sites,
    }
    access_token = AuthService.create_access_token(claims)
    refresh_token, refresh_jti = AuthService.create_refresh_token(claims)

    session.refresh_token_jti = refresh_jti
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()

    audit_logger.log_auth_event(
        db=db,
        event_type="login",
        username=user.username,
        user_id=user.user_id,
        success=True,
        ip_address=ip_address,
        details={"method": "password"},
    )

    _set_refresh_cookie(response, refresh_token)
    # SEC-05: Deliver refresh token exclusively via httpOnly cookie (never expose in JSON).
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "session_id": session.session_id,
    }


@router.post("/token/refresh")
def refresh_token(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Issue a new access + refresh token pair using ONLY the httpOnly refresh cookie (SEC-05)."""
    # Verify Origin before any rate-limit or cookie handling so cross-origin cookie-less POSTs 403 cleanly.
    _verify_cookie_origin(request)
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)

    if not raw_refresh:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Refresh token cookie required"},
        )

    ip_address = resolve_client_ip(request)

    def _unauth_clear(detail: str) -> JSONResponse:
        err_resp = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": detail},
        )
        _clear_refresh_cookie(err_resp)
        return err_resp

    payload = AuthService.decode_token(raw_refresh, expected_type="refresh")
    if not payload:
        auth_rate_limiter.check_and_record(f"refresh:ip:{ip_address}", max_events=60, window_seconds=300, db=db)
        return _unauth_clear("Invalid or expired refresh token")

    session_id = payload.get("session_id")
    auth_rate_limiter.check_and_record(
        f"refresh:acct:{session_id}" if session_id else f"refresh:ip:{ip_address}",
        max_events=60,
        window_seconds=300,
        db=db,
    )
    jti = payload.get("jti")
    session = session_manager.validate_session(db, session_id)
    if not session:
        return _unauth_clear("Session expired or refresh token revoked")
    if not jti or session.refresh_token_jti != jti:
        # SEC-R3: Replay/reuse of an already-rotated token revokes the session family.
        session_manager.invalidate_session(db, session.session_id)
        audit_logger.log_auth_event(
            db=db,
            event_type="token_refresh_reuse_detected",
            username=str(payload.get("sub") or "unknown"),
            user_id=payload.get("user_id"),
            success=False,
            ip_address=ip_address,
            details={"session_id": session.session_id},
        )
        return _unauth_clear("Refresh token reuse detected; session revoked")

    user = (
        db.query(models_core.User)
        .filter(models_core.User.user_id == session.user_id)
        .first()
    )
    if not user or not user.is_active:
        return _unauth_clear("User inactive")

    roles = [r.name.lower() for r in (user.roles or [])] or ["viewer"]
    sites = site_access_checker.get_user_sites(db, user)
    claims = {
        "sub": user.username,
        "user_id": user.user_id,
        "session_id": session.session_id,
        "roles": roles,
        "sites": sites,
    }
    new_access = AuthService.create_access_token(claims)
    new_refresh, new_jti = AuthService.create_refresh_token(claims)
    # SEC-R3: Atomic compare-and-swap rotation prevents concurrent refresh races.
    swap_res = db.execute(
        sa_update(models_core.UserSession)
        .where(
            models_core.UserSession.session_id == session.session_id,
            models_core.UserSession.refresh_token_jti == jti,
            models_core.UserSession.revoked_at.is_(None),
        )
        .values(
            refresh_token_jti=new_jti,
            last_activity_at=datetime.now(timezone.utc),
        )
        .execution_options(synchronize_session=False)
    )
    if swap_res.rowcount != 1:
        db.rollback()
        session_manager.invalidate_session(db, session.session_id)
        audit_logger.log_auth_event(
            db=db,
            event_type="token_refresh_reuse_detected",
            username=user.username,
            user_id=user.user_id,
            success=False,
            ip_address=ip_address,
            details={"session_id": session.session_id},
        )
        return _unauth_clear("Refresh token reuse detected; session revoked")
    db.commit()

    audit_logger.log_auth_event(
        db=db,
        event_type="token_refresh",
        username=user.username,
        user_id=user.user_id,
        success=True,
        ip_address=ip_address,
    )

    _set_refresh_cookie(response, new_refresh)
    return {
        "access_token": new_access,
        "token_type": "bearer",
        "session_id": session.session_id,
    }


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Invalidate current session via access token OR httpOnly refresh cookie, and clear cookie (SEC-05)."""
    ip_address = resolve_client_ip(request)
    session_id = None
    username = "anonymous"
    user_id = None
    auth_hdr = request.headers.get("Authorization") or ""
    has_bearer = False
    if auth_hdr.lower().startswith("bearer "):
        tok = auth_hdr.split(" ", 1)[1].strip()
        payload = AuthService.decode_token(tok, expected_type="access")
        if payload:
            has_bearer = True
            session_id = payload.get("session_id")
            username = payload.get("sub") or username
            user_id = payload.get("user_id")

    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    has_origin_hdr = bool(request.headers.get("origin") or request.headers.get("referer"))
    # Verify Origin before any cookie clearing or audit logging on non-bearer / origin-bearing requests.
    if has_origin_hdr or (not has_bearer):
        _verify_cookie_origin(request)

    if not session_id and raw_refresh:
        payload = AuthService.decode_token(raw_refresh, expected_type="refresh")
        if payload:
            session_id = payload.get("session_id")
            username = payload.get("sub") or username
            user_id = payload.get("user_id")

    # Cookie-less & bearer-less requests emit no cookie-clearing headers and do not spam audit logs.
    if not has_bearer and not raw_refresh and not session_id:
        return {"message": "Logged out"}

    if session_id:
        session_manager.invalidate_session(db, session_id)
    _clear_refresh_cookie(response)
    audit_logger.log_auth_event(
        db=db,
        event_type="logout",
        username=username,
        user_id=user_id,
        success=True,
        ip_address=resolve_client_ip(request),
    )
    return {"message": "Logged out successfully"}


@router.post("/logout/all")
def logout_all_sessions(
    request: Request,
    response: Response,
    user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Invalidate all sessions for current user and clear httpOnly refresh cookie."""
    session_manager.invalidate_user_sessions(db, user.user_id)
    _clear_refresh_cookie(response)
    audit_logger.log_auth_event(
        db=db,
        event_type="force_logout_all",
        username=user.username,
        user_id=user.user_id,
        success=True,
        ip_address=resolve_client_ip(request),
    )
    return {"message": "All sessions logged out"}


@router.get("/users/me")
def read_users_me(user: UserContext = Depends(get_current_user)):
    """Return authenticated user profile and permissions."""
    return {
        "user_id": user.user_id,
        "username": user.username,
        "email": user.email,
        "roles": user.roles,
        "site_access": user.site_access,
        "session_id": user.session_id,
        "is_admin": user.is_admin,
    }


@router.get("/sessions")
def get_user_sessions(
    user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List active sessions for the current user."""
    sessions = session_manager.get_user_sessions(db, user.user_id)
    return {
        "user_id": user.user_id,
        "sessions": [
            {
                "session_id": s.session_id,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "last_activity": s.last_activity_at.isoformat() if s.last_activity_at else None,
                "ip_address": s.ip_address,
                "user_agent": (s.user_agent or "")[:50],
                "is_current": s.session_id == user.session_id,
            }
            for s in sessions
        ],
    }


@router.delete("/sessions/{session_id}")
def invalidate_session(
    session_id: str,
    request: Request,
    user: UserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Invalidate a specific session belonging to the current user."""
    sessions = session_manager.get_user_sessions(db, user.user_id)
    if not any(s.session_id == session_id for s in sessions):
        raise HTTPException(status_code=404, detail="Session not found")

    session_manager.invalidate_session(db, session_id)
    audit_logger.log_auth_event(
        db=db,
        event_type="session_invalidated",
        username=user.username,
        user_id=user.user_id,
        success=True,
        ip_address=resolve_client_ip(request),
        details={"invalidated_session": session_id},
    )
    return {"message": "Session invalidated"}


@router.get("/audit")
def get_audit_log(
    user_id: Optional[str] = None,
    site_id: Optional[str] = None,
    action: Optional[str] = None,
    resource_type: Optional[str] = None,
    limit: int = 100,
    current_user: UserContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """Query persistent security audit logs (admin only)."""
    entries = audit_logger.get_entries(
        db=db,
        user_id=user_id,
        site_id=site_id,
        action=action,
        resource_type=resource_type,
        limit=limit,
    )
    return {"count": len(entries), "entries": entries}
