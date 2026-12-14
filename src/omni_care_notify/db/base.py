"""SQLAlchemy 2.0 engine, session factory, and timezone-safe DateTime type."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, Engine, create_engine, event, inspect, text
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import TypeDecorator

from omni_care_notify.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class TZDateTime(TypeDecorator[datetime]):
    """Timezone-aware UTC DateTime that works identically on PostgreSQL and SQLite."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(
        self,
        value: datetime | None,
        dialect: Dialect,
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(
        self,
        value: datetime | None,
        dialect: Dialect,
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


def build_engine(database_url: str) -> Engine:
    """Create a configured SQLAlchemy engine for PostgreSQL or SQLite."""
    connect_args: dict[str, Any] = {}
    engine_kwargs: dict[str, Any] = {"pool_pre_ping": True}

    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        if ":memory:" in database_url:
            engine_kwargs["poolclass"] = StaticPool

    engine = create_engine(database_url, connect_args=connect_args, **engine_kwargs)

    if database_url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    """Return the lazily initialized global SQLAlchemy engine."""
    global _engine
    if _engine is None:
        _engine = build_engine(get_settings().database_url)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the lazily initialized global sessionmaker."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _session_factory


def configure_database(database_url: str) -> tuple[Engine, sessionmaker[Session]]:
    """Reconfigure the global engine and session factory (used in startup/tests)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = build_engine(database_url)
    _session_factory = sessionmaker(
        bind=_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    return _engine, _session_factory


def ensure_sqlite_dev_columns(engine: Engine) -> None:
    """Apply additive nullable columns to pre-existing local SQLite dev DBs."""
    if engine.dialect.name != "sqlite":
        return
    inspector = inspect(engine)
    if not inspector.has_table("human_escalations"):
        return
    existing_cols = {col["name"] for col in inspector.get_columns("human_escalations")}
    with engine.begin() as conn:
        if "contact_id" not in existing_cols:
            conn.execute(
                text(
                    "ALTER TABLE human_escalations "
                    "ADD COLUMN contact_id VARCHAR(36) REFERENCES patients_contacts(id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_human_escalations_contact_id "
                    "ON human_escalations (contact_id)"
                )
            )
        if "inbound_phone" not in existing_cols:
            conn.execute(
                text("ALTER TABLE human_escalations ADD COLUMN inbound_phone VARCHAR(24)")
            )


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy Session."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()
