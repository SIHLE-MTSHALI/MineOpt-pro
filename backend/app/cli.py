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

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
