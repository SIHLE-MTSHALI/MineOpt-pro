"""Shared pytest fixtures for MineOpt Pro backend test suite."""

import pytest

from app.database import get_db
from app.domain.models_core import Role, User
from app.main import app
from app.services.security import auth_rate_limiter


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
