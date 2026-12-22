"""Shared pytest fixtures for MineOpt Pro backend test suite."""

import os
import tempfile
import pytest

from app.database import get_db
from app.domain.models_core import Role, User
from app.main import app
from app.services.security import auth_rate_limiter


@pytest.fixture(scope="session", autouse=True)
def _guard_test_database_isolation():
    """Refuse to run pytest against a non-SQLite or non-temporary ambient DATABASE_URL."""
    if os.environ.get("ALLOW_LIVE_TEST_DB", "").lower() == "true":
        return
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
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
    norm_path = os.path.normcase(os.path.abspath(raw_path))
    temp_root = os.path.normcase(os.path.abspath(tempfile.gettempdir()))
    if not (norm_path.startswith(temp_root) or "pytest" in norm_path or "test" in os.path.basename(norm_path).lower()):
        pytest.exit(
            f"Refusing to run pytest against non-temporary SQLite DATABASE_URL ({raw_path}). "
            "Set ALLOW_LIVE_TEST_DB=true to override.",
            returncode=2,
        )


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
            perms = ["ALL"] if role_name == "admin" else ["SITE_READ", "SCHEDULE_EDIT", "FLOW_EDIT", "GEOLOGY_EDIT", "SHIFT_EDIT"]
            role = Role(name=role_name, permissions=perms)
            db.add(role)
            db.flush()
        user.roles = [role]
        db.commit()
    finally:
        db.close()
