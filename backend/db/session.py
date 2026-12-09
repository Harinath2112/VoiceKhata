"""SQLAlchemy engine, pooling, SQLite PRAGMA enforcement, and session lifecycle."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import DatabaseConfig


def create_db_engine(config: DatabaseConfig) -> Engine:
    """Create a configured SQLAlchemy Engine for PostgreSQL or SQLite."""
    if config.is_sqlite:
        is_memory = config.database_url in {"sqlite:///:memory:", "sqlite://"}
        engine_kwargs: dict[str, object] = {
            "connect_args": {"check_same_thread": False},
            "echo": config.echo,
            "future": True,
        }
        if is_memory:
            engine_kwargs["poolclass"] = StaticPool

        engine = create_engine(config.database_url, **engine_kwargs)

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON;")
            if not is_memory:
                cursor.execute("PRAGMA journal_mode = WAL;")
            cursor.execute("PRAGMA busy_timeout = 5000;")
            cursor.close()

        return engine

    return create_engine(
        config.database_url,
        pool_pre_ping=True,
        pool_size=config.pool_size,
        max_overflow=config.max_overflow,
        echo=config.echo,
        future=True,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a standard SQLAlchemy session factory."""
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )


@contextmanager
def session_scope(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """Provide a transactional SQLAlchemy session with automatic rollback on error."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db_session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """FastAPI-compatible dependency generator for request-scoped sessions."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
