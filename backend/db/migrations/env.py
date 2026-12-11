"""Alembic migration environment for VoiceKhata Round 3."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool

from backend.db.config import get_database_config
from backend.db.models import Base
from backend.db.session import create_db_engine

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_url() -> str:
    explicit = config.get_main_option("sqlalchemy.url")
    if explicit:
        return explicit
    return get_database_config().database_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (e.g., generating PostgreSQL DDL)."""
    url = _resolve_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    explicit = config.get_main_option("sqlalchemy.url")
    if explicit:
        from backend.db.config import DatabaseConfig, normalize_database_url

        normalized = normalize_database_url(explicit)
        db_config = DatabaseConfig(
            env="test",
            database_url=normalized,
            is_sqlite=normalized.startswith("sqlite"),
            is_postgresql=normalized.startswith("postgresql"),
            seed_demo_allowed=False,
        )
    else:
        db_config = get_database_config()

    connectable = create_db_engine(db_config)

    with connectable.connect() as connection:
        if db_config.is_sqlite:
            if connection.in_transaction():
                connection.commit()
            connection.exec_driver_sql("PRAGMA foreign_keys = OFF;")
            if connection.in_transaction():
                connection.commit()
        try:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                render_as_batch=db_config.is_sqlite,
            )

            with context.begin_transaction():
                context.run_migrations()
        finally:
            if db_config.is_sqlite:
                if connection.in_transaction():
                    connection.rollback()
                connection.exec_driver_sql("PRAGMA foreign_keys = ON;")
                if connection.in_transaction():
                    connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
