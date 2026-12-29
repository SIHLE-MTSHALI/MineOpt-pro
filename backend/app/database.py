"""Database engine, session factory, and ORM base configuration."""

import os
from typing import Optional
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker


def validate_database_config(
    env: Optional[str] = None,
    db_url: Optional[str] = None,
) -> None:
    """Refuse non-PostgreSQL or missing DATABASE_URL when running in production."""
    resolved_env = (env if env is not None else os.environ.get("ENVIRONMENT", "development")).strip().lower()
    resolved_url = db_url if db_url is not None else os.environ.get("DATABASE_URL")
    if resolved_env == "production":
        norm = str(resolved_url or "").strip().lower()
        if not norm or not norm.startswith(("postgres://", "postgresql://", "postgresql+")):
            raise RuntimeError(
                "Production deployment requires a PostgreSQL DATABASE_URL; SQLite is not permitted in production."
            )


def _normalize_db_url(raw_url: str) -> str:
    """Strip whitespace and ensure SQLAlchemy 2.1+ resolves psycopg2 when psycopg v3 is not installed."""
    url = raw_url.strip()
    low = url.lower()
    if low.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
        low = url.lower()
    if low.startswith("postgresql://"):
        try:
            import psycopg  # noqa: F401
        except ImportError:
            url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


def _int_env(name: str, default: int, minimum: int = 0) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    val = int(raw)
    if val < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {val}")
    return val


# Get database URL from environment or use SQLite for local development/tests
_RAW_DATABASE_URL = (os.environ.get("DATABASE_URL") or "").strip()
DATABASE_URL: Optional[str] = _RAW_DATABASE_URL or None

if DATABASE_URL:
    DATABASE_URL = _normalize_db_url(DATABASE_URL)
    if DATABASE_URL.lower().startswith("sqlite"):
        engine = create_engine(
            DATABASE_URL,
            connect_args={"check_same_thread": False},
        )
    else:
        # Sized for 4 Uvicorn workers against PG default max_connections=100 (4*(5+10)=60 << 97).
        engine = create_engine(
            DATABASE_URL,
            pool_size=_int_env("DB_POOL_SIZE", 5, minimum=1),
            max_overflow=_int_env("DB_MAX_OVERFLOW", 10, minimum=0),
            pool_recycle=_int_env("DB_POOL_RECYCLE", 1800, minimum=0),
            pool_pre_ping=True,
        )
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    DB_PATH = os.path.join(BASE_DIR, "mineopt_pro.db")
    SQLALCHEMY_DATABASE_URL = f"sqlite:///{DB_PATH}"
    engine = create_engine(
        SQLALCHEMY_DATABASE_URL,
        connect_args={"check_same_thread": False},
    )


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _connection_record):
    """Enforce SQLite foreign key constraints when using SQLite."""
    if engine.dialect.name == "sqlite":
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

# Register all active RC domain models with Base.metadata
import app.domain  # noqa: E402, F401


def get_db():
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.info.pop("tenant_user", None)
        db.info.pop("authorized_sites", None)
        db.info.pop("tenant_bypass_depth", None)
        db.close()
