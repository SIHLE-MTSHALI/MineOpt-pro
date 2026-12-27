"""Administrative CLI commands for MineOpt Pro (create-admin, seed)."""

import argparse
import sys

from .database import Base, SessionLocal, engine
from .domain import models_core
from .services import seed_service
from .services.auth_service import AuthService


def _ensure_role(db, name: str, permissions: list[str]) -> models_core.Role:
    role = db.query(models_core.Role).filter(models_core.Role.name == name).first()
    if not role:
        role = models_core.Role(name=name, permissions=permissions)
        db.add(role)
        db.commit()
        db.refresh(role)
    return role


def cmd_create_admin(args: argparse.Namespace) -> int:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        existing = (
            db.query(models_core.User)
            .filter(models_core.User.username == args.username)
            .first()
        )
        if existing:
            print(f"User '{args.username}' already exists.", file=sys.stderr)
            return 1
        admin_role = _ensure_role(db, "admin", ["*"])
        user = models_core.User(
            username=args.username,
            display_name=args.display_name or args.username,
            email=args.email,
            password_hash=AuthService.get_password_hash(args.password),
            is_active=True,
        )
        user.roles.append(admin_role)
        db.add(user)
        db.commit()
        print(f"Created admin user '{user.username}' (id={user.user_id}).")
        return 0
    finally:
        db.close()


def cmd_migrate(args: argparse.Namespace) -> int:
    """Run Alembic migrations to head, serialized with a PostgreSQL advisory lock when requested."""
    import os
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    alembic_cfg = Config(os.path.join(backend_dir, "alembic.ini"))
    alembic_cfg.set_main_option("script_location", os.path.join(backend_dir, "migrations"))

    if args.with_lock and engine.dialect.name == "postgresql":
        lock_id = 74829103
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:lid)"), {"lid": lock_id})
            try:
                command.upgrade(alembic_cfg, "head")
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:lid)"), {"lid": lock_id})
                conn.commit()
    else:
        command.upgrade(alembic_cfg, "head")
    print("Database migrations applied to head.")
    return 0


def cmd_seed(_args: argparse.Namespace) -> int:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        result = seed_service.seed_enterprise_data(db)
        print(f"Seeded enterprise demo site: {result}")
        return 0
    finally:
        db.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    p_admin = sub.add_parser("create-admin", help="Create an administrator account")
    p_admin.add_argument("--username", required=True)
    p_admin.add_argument("--password", required=True)
    p_admin.add_argument("--email", default=None)
    p_admin.add_argument("--display-name", default=None)
    p_admin.set_defaults(func=cmd_create_admin)

    p_seed = sub.add_parser("seed", help="Seed baseline enterprise demo mine site")
    p_seed.set_defaults(func=cmd_seed)

    p_mig = sub.add_parser("migrate", help="Run Alembic migrations to head")
    p_mig.add_argument(
        "--with-lock",
        action="store_true",
        help="Acquire a PostgreSQL advisory lock before migrating (multi-replica safe)",
    )
    p_mig.set_defaults(func=cmd_migrate)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
