"""Alembic environment for NEXUS-OSINT.

Resolves the database URL from the same environment contract the application
uses (``DATABASE_URL`` / ``NEXUS_DB_BACKEND``), so production PostgreSQL and
local SQLite share one migration chain.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # backend/ on sys.path

from osint_core.persistence import DEFAULT_DB, DEFAULT_PG_DSN, resolve_backend  # noqa: E402

config = context.config

if config.config_file_name is not None:
    config.set_main_option(
        "sqlalchemy.url",
        os.getenv("DATABASE_URL", DEFAULT_PG_DSN if resolve_backend() == "postgresql"
                  else f"sqlite:///{DEFAULT_DB}"),
    )

target_metadata = None  # schema is managed via explicit migration scripts


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (emit SQL without a live connection)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=url.startswith("sqlite"),
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live database."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
