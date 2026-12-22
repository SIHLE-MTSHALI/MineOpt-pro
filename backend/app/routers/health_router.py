"""Health check endpoints for liveness, DB readiness, and admin diagnostics."""

from datetime import datetime, timezone
import os
import platform
import sys

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text

from ..database import SessionLocal
from ..services.security import UserContext, require_role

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
    """Readiness probe verifying database connectivity."""
    checks = {}
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"
    finally:
        db.close()

    all_ok = all(v == "ok" for v in checks.values())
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
    }
