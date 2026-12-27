"""Alembic Environment Configuration for MineOpt Pro."""

import os
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import Base, _normalize_db_url
import app.domain  # noqa: F401  # Registers all 16 RC domain modules explicitly

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

database_url = os.environ.get("DATABASE_URL")
if database_url:
    database_url = _normalize_db_url(database_url)
configured_url = config.get_main_option("sqlalchemy.url") or ""
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_default_sqlite_url = f"sqlite:///{os.path.join(_backend_dir, 'mineopt_pro.db')}".replace("\\", "/")
_configured_norm = configured_url.replace("\\", "/")
# Respect explicit programmatic sqlalchemy.url overrides (e.g. per-test tmp DBs),
# falling back to DATABASE_URL when alembic.ini still holds its default placeholder.
if database_url and (not _configured_norm or _configured_norm == _default_sqlite_url or _configured_norm == "sqlite:///./mineopt_pro.db"):
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
