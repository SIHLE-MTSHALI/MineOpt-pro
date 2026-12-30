"""
MineOpt Pro Enterprise API — v2 Release Candidate

Main FastAPI application entry point.
"""

from contextlib import asynccontextmanager
import logging
import os
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .database import Base, SessionLocal, engine
from . import domain  # noqa: F401  # Registers all active RC SQLAlchemy models
from .routers import (
    admin_router,
    annotation_router,
    auth_router,
    block_model_router,
    borehole_router,
    budget_router,
    cad_string_router,
    calendar_router,
    config_router,
    crs_router,
    csv_export_router,
    demand_router,
    file_format_router,
    flow_router,
    geology_router,
    haulage_router,
    health_router,
    optimization_router,
    pit_design_router,
    planning_horizon_router,
    precedence_router,
    quality_router,
    raster_router,
    reconciliation_router,
    reporting_router,
    resources_router,
    schedule_export_router,
    schedule_router,
    settings_router,
    shift_scheduling_router,
    staged_stockpile_router,
    stockpile_router,
    surface_history_router,
    surface_router,
    surface_tools_router,
    wash_table_router,
)
from .services.observability import (
    correlation_id_var,
    get_correlation_id,
    increment_metric,
    set_correlation_id,
)
from .services.auth_service import get_jwt_secret_key
from .services.security import enforce_site_scope, get_current_user, require_role
from .services.tenant_guard import register_tenant_guard, verify_all_tables_mapped

register_tenant_guard()

_logger = logging.getLogger("mineopt.app")


def _cookie_secure_enabled() -> bool:
    """Return True when secure cookies / HSTS should be enforced (default True in production)."""
    override = os.environ.get("COOKIE_SECURE", "").strip().lower()
    if override in {"false", "0", "no"}:
        return False
    if override in {"true", "1", "yes"}:
        return True
    return os.environ.get("ENVIRONMENT", "development").lower() == "production"


def _run_database_setup() -> None:
    """Validate DB config and apply migrations (never create_all or implicit migrate in production)."""
    from .database import validate_database_config

    env = os.environ.get("ENVIRONMENT", "development").lower()
    validate_database_config(env=env)
    default_migrate = "false" if env == "production" else "true"
    if os.environ.get("RUN_MIGRATIONS_ON_STARTUP", default_migrate).strip().lower() != "true":
        return
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    alembic_ini = os.path.join(backend_dir, "alembic.ini")

    if os.path.exists(alembic_ini):
        try:
            from alembic import command
            from alembic.config import Config

            alembic_cfg = Config(alembic_ini)
            alembic_cfg.set_main_option(
                "script_location", os.path.join(backend_dir, "migrations")
            )
            command.upgrade(alembic_cfg, "head")
        except Exception:
            if env == "production":
                raise
            Base.metadata.create_all(bind=engine)
    elif env != "production":
        Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Startup and shutdown hooks."""
    _run_database_setup()
    # NEW-18: Fail fast at startup if SECRET_KEY is missing/weak instead of passing /health/ready.
    get_jwt_secret_key()
    unmapped = verify_all_tables_mapped()
    if unmapped:
        raise RuntimeError(
            f"ORM tables missing tenant ownership mapping: {unmapped}"
        )
    # JOB-8-01 / JOB-9-01: Ensure executor live & reap stale running optimization jobs.
    try:
        from .services.job_manager import job_manager
        job_manager.start()
        reap_db = SessionLocal()
        try:
            job_manager.reap_stale_jobs(reap_db)
        finally:
            reap_db.close()
    except Exception as exc:
        _logger.warning("Startup stale-job reaper skipped: %s", exc)
    try:
        yield
    finally:
        # JOB-9-01: Interrupt active solvers and shut down worker executor cleanly on shutdown.
        try:
            from .services.job_manager import job_manager
            job_manager.shutdown(wait=False)
        except Exception as exc:
            _logger.warning("Shutdown job manager cleanup skipped: %s", exc)


from .version import APP_VERSION

app = FastAPI(
    title="MineOpt Pro Enterprise API",
    description="Open-cast coal mine planning, scheduling, blending, and shift optimization API",
    version=APP_VERSION,
    lifespan=lifespan,
)

_raw_cors = os.environ.get(
    "CORS_ORIGINS",
    "http://localhost:5173,http://localhost:5174,http://localhost:3000,http://127.0.0.1:5173",
)
_cors_origins = [o.strip() for o in _raw_cors.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Attach correlation ID and baseline defensive HTTP response headers."""
    # NEW-19: Set correlation_id_var once so finally resets cleanly back to "".
    import uuid as _uuid
    from .services.observability import _SAFE_CORR_RE

    raw_cid = (request.headers.get("X-Correlation-ID") or "").strip()
    cid = raw_cid if (raw_cid and _SAFE_CORR_RE.match(raw_cid)) else str(_uuid.uuid4())
    token = correlation_id_var.set(cid)
    try:
        response = await call_next(request)
    finally:
        correlation_id_var.reset(token)
    if response.status_code >= 500:
        increment_metric("http_5xx_total")
    response.headers["X-Correlation-ID"] = cid
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
    )
    if _cookie_secure_enabled():
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, exc: Exception):
    """Log unhandled errors server-side without leaking tracebacks or secrets."""
    cid = get_correlation_id() or set_correlation_id()
    increment_metric("unhandled_exceptions_total")
    increment_metric("http_5xx_total")
    _logger.error("Unhandled server error [correlation_id=%s]: %s", cid, type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "correlation_id": cid},
        headers={"X-Correlation-ID": cid},
    )


from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
import math as _math


def _sanitize_json_non_finite(obj, _seen=None, _depth=0):
    from decimal import Decimal as _Decimal

    if _depth > 64:
        return "<depth-limit>"
    if isinstance(obj, _Decimal) and not obj.is_finite():
        return str(obj)
    if isinstance(obj, float) and not _math.isfinite(obj):
        return "NaN" if _math.isnan(obj) else ("Infinity" if obj > 0 else "-Infinity")
    if isinstance(obj, (dict, list, tuple, set, frozenset)):
        seen = _seen if _seen is not None else set()
        oid = id(obj)
        if oid in seen:
            return "<cycle>"
        seen.add(oid)
        try:
            if isinstance(obj, dict):
                return {
                    (_sanitize_json_non_finite(k, seen, _depth + 1) if isinstance(k, (float, _Decimal)) else k): _sanitize_json_non_finite(v, seen, _depth + 1)
                    for k, v in obj.items()
                }
            return [_sanitize_json_non_finite(x, seen, _depth + 1) for x in obj]
        finally:
            seen.discard(oid)
    return obj


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(_request: Request, exc: RequestValidationError):
    """Ensure 422 responses never crash JSON serialization when echoing NaN/Infinity inputs."""
    safe_errors = jsonable_encoder(_sanitize_json_non_finite(exc.errors()))
    return JSONResponse(status_code=422, content={"detail": safe_errors})


# Public / Health / Auth routers
app.include_router(auth_router.router)
app.include_router(health_router.router)

# Protected business routers (verified JWT + active session + site-scope enforcement)
_AUTH_DEPS = [Depends(get_current_user), Depends(enforce_site_scope)]

for _router in (
    config_router.router,
    settings_router.router,
    resources_router.router,
    calendar_router.router,
    geology_router.router,
    borehole_router.router,
    block_model_router.router,
    budget_router.router,
    surface_router.router,
    surface_tools_router.router,
    surface_history_router.router,
    cad_string_router.router,
    annotation_router.router,
    crs_router.router,
    file_format_router.router,
    raster_router.router,
    schedule_router.router,
    schedule_export_router.router,
    shift_scheduling_router.router,
    optimization_router.router,
    pit_design_router.router,
    haulage_router.router,
    planning_horizon_router.router,
    precedence_router.router,
    flow_router.router,
    stockpile_router.router,
    staged_stockpile_router.router,
    quality_router.router,
    wash_table_router.router,
    demand_router.router,
    reconciliation_router.router,
    reporting_router.router,
    csv_export_router.router,
):
    app.include_router(_router, dependencies=_AUTH_DEPS)

# Admin router strictly requires 'admin' role
app.include_router(admin_router.router, dependencies=[Depends(require_role("admin"))])


@app.get("/")
def root_check():
    """API root endpoint."""
    return {
        "status": "healthy",
        "message": "MineOpt Pro Server Running",
        "version": APP_VERSION,
        "tables_registered": len(Base.metadata.tables),
    }
