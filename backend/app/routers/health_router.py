"""Health check endpoints for liveness, DB readiness, and admin diagnostics."""

from datetime import datetime, timezone
import os
import platform
import secrets
import sys
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..services.observability import get_metrics_snapshot, render_prometheus_metrics
from ..services.auth_service import get_jwt_secret_key
from ..services.security import UserContext, get_current_user, require_role

from ..version import APP_VERSION as _REPO_VERSION

router = APIRouter(prefix="/health", tags=["Health"])

APP_VERSION = os.getenv("APP_VERSION", _REPO_VERSION)


@router.get("")
@router.get("/")
def health_check():
    """Basic liveness probe."""
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "version": APP_VERSION,
    }


@router.get("/ready")
def readiness_check():
    """Readiness probe verifying database, OR-Tools solver, and optional Redis connectivity."""
    checks = {}
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"
    finally:
        db.close()

    try:
        from ortools.linear_solver import pywraplp  # noqa: F401
        from ortools.sat.python import cp_model  # noqa: F401
        checks["solver"] = "ok"
    except Exception:
        checks["solver"] = "error"

    try:
        get_jwt_secret_key()
        checks["auth_config"] = "ok"
    except Exception:
        checks["auth_config"] = "error"

    redis_url = os.environ.get("REDIS_URL", "").strip()
    if redis_url:
        client = None
        try:
            import redis  # type: ignore[import-untyped]
            client = redis.from_url(redis_url, socket_connect_timeout=1.5, socket_timeout=1.5)
            client.ping()
            checks["redis"] = "ok"
        except Exception:
            checks["redis"] = "error"
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
    else:
        checks["redis"] = "not_configured"

    all_ok = all(v in {"ok", "not_configured"} for v in checks.values())
    payload = {
        "status": "ready" if all_ok else "not_ready",
        "checks": checks,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if not all_ok:
        return JSONResponse(content=payload, status_code=503)
    return payload


@router.get("/detailed")
def detailed_health(_admin: UserContext = Depends(require_role("admin"))):
    """Detailed health metrics (admin only)."""
    try:
        import psutil

        cpu_pct = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        system_info = {
            "cpu_percent": cpu_pct,
            "memory_total_gb": round(mem.total / (1024**3), 2),
            "memory_used_pct": mem.percent,
            "disk_total_gb": round(disk.total / (1024**3), 2),
            "disk_used_pct": round(disk.percent, 1),
        }
    except ImportError:
        system_info = {"note": "psutil not installed"}

    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "version": APP_VERSION,
        "python_version": sys.version,
        "platform": platform.platform(),
        "environment": os.getenv("ENVIRONMENT", "development"),
        "system": system_info,
        "metrics": get_metrics_snapshot(),
    }


def _require_metrics_auth(
    request: Request,
    db: Session = Depends(get_db),
) -> Any:
    """Allow Prometheus scraper token (constant-time) OR authenticated admin JWT."""
    scrape_token = os.environ.get("METRICS_SCRAPE_TOKEN", "").strip()
    auth_header = request.headers.get("Authorization", "").strip()
    bearer_token = ""
    if auth_header.lower().startswith("bearer "):
        bearer_token = auth_header[7:].strip()

    if scrape_token:
        header_token = request.headers.get("X-Metrics-Token", "").strip()
        if header_token and secrets.compare_digest(header_token, scrape_token):
            return {"scraper": True}
        if bearer_token and secrets.compare_digest(bearer_token, scrape_token):
            return {"scraper": True}

    if not bearer_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = get_current_user(token=bearer_token, db=db)
    if not (user.is_admin or "admin" in user.roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required for metrics endpoint",
        )
    return user


@router.get("/metrics", response_class=PlainTextResponse)
def prometheus_metrics(_auth: Any = Depends(_require_metrics_auth)):
    """Prometheus text-format operational & security metrics (scraper token or admin)."""
    return PlainTextResponse(
        content=render_prometheus_metrics(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
