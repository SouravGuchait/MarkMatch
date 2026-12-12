"""Alembic migration runner. The database URL comes from the process environment."""

from __future__ import annotations

from sqlalchemy import engine_from_config, pool

from alembic import context
from app.core.config import Settings

config = context.config


def _migrator_url() -> str:
    url = Settings().migrator_database_url
    if not url:
        raise RuntimeError("MIGRATOR_DATABASE_URL is required")
    return url


def _section() -> dict[str, str]:
    section = config.get_section(config.config_ini_section)
    if section is None:
        return {"sqlalchemy.url": _migrator_url()}
    values = dict(section)
    values["sqlalchemy.url"] = _migrator_url()
    return values


def run_migrations_offline() -> None:
    """Emit SQL without opening a connection."""
    context.configure(url=_migrator_url(), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against MySQL as the migrator user."""
    connectable = engine_from_config(_section(), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
