"""Shared pytest fixtures for MineOpt Pro backend test suite.

DEL-F06: Configures an isolated temporary SQLite database BEFORE importing
``app.database`` or ``app.main`` whenever ``DATABASE_URL`` is unset, and
strictly validates any explicit ``DATABASE_URL`` so tests never touch a
live or ambient development database.
"""

from __future__ import annotations

import atexit
import os
from pathlib import Path
import tempfile
import uuid

import pytest


def _is_under_dir(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _configure_isolated_test_db() -> None:
    if os.environ.get("ALLOW_LIVE_TEST_DB", "").lower() == "true":
        return

    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        tmp_dir = Path(tempfile.gettempdir()).resolve()
        db_file = tmp_dir / f"mineopt_pytest_{os.getpid()}_{uuid.uuid4().hex[:8]}.db"
        os.environ["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"

        def _cleanup_tmp_db() -> None:
            try:
                from app.database import engine as _eng

                _eng.dispose()
            except Exception:
                pass
            for suffix in ("", "-wal", "-shm", "-journal", ".ratelimit.lock"):
                p = Path(f"{db_file}{suffix}")
                try:
                    if p.exists():
                        p.unlink()
                except OSError:
                    pass

        atexit.register(_cleanup_tmp_db)
        return

    low = db_url.strip().lower()
    if low.startswith("sqlite:///:memory:"):
        return
    if not low.startswith("sqlite"):
        pytest.exit(
            f"Refusing to run pytest against non-SQLite DATABASE_URL ({db_url.split('@')[-1]}). "
            "Set ALLOW_LIVE_TEST_DB=true to override.",
            returncode=2,
        )
    raw_path = db_url.split("sqlite:///", 1)[-1].split("?")[0]
    cand = Path(raw_path).resolve()
    temp_root = Path(tempfile.gettempdir()).resolve()
    if not _is_under_dir(cand, temp_root):
        pytest.exit(
            f"Refusing to run pytest against non-temporary SQLite DATABASE_URL ({raw_path}). "
            "Set ALLOW_LIVE_TEST_DB=true to override.",
            returncode=2,
        )


_configure_isolated_test_db()

from app.database import Base, engine, get_db  # noqa: E402, F401
import app.domain  # noqa: E402, F401
from app.domain.models_core import Role, User  # noqa: E402
from app.main import app  # noqa: E402, F401
from app.services.security import auth_rate_limiter  # noqa: E402

# Ensure fresh empty temp SQLite DBs always run the real Alembic migration chain
# so alembic_version matches head (keeping alembic parity tests idempotent).
def _bootstrap_test_db_schema() -> None:
    from sqlalchemy import inspect as _sa_inspect

    if not _sa_inspect(engine).get_table_names():
        from alembic import command as _alembic_cmd
        from alembic.config import Config as _AlembicConfig

        ini_path = Path(__file__).resolve().parents[1] / "alembic.ini"
        cfg = _AlembicConfig(str(ini_path))
        cfg.set_main_option("sqlalchemy.url", str(engine.url).replace("%", "%%"))
        _alembic_cmd.upgrade(cfg, "head")
    else:
        Base.metadata.create_all(bind=engine)


_bootstrap_test_db_schema()


@pytest.fixture(autouse=True)
def _reset_auth_rate_limiter():
    """Keep sliding-window auth rate-limiter isolated between individual tests."""
    auth_rate_limiter.reset()
    yield
    auth_rate_limiter.reset()


def grant_role_in_db(SessionLocal, username: str, role_name: str = "admin") -> None:
    """Test helper to explicitly promote a registered viewer user to a higher role."""
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            return
        role = db.query(Role).filter(Role.name == role_name).first()
        if not role:
            perms = (
                ["ALL"]
                if role_name == "admin"
                else ["SITE_READ", "SCHEDULE_EDIT", "FLOW_EDIT", "GEOLOGY_EDIT", "SHIFT_EDIT"]
            )
            role = Role(name=role_name, permissions=perms)
            db.add(role)
            db.flush()
        user.roles = [role]
        db.commit()
    finally:
        db.close()
