"""
Database engine, session factory and declarative base.

SQLite (local): WAL journal, FULL sync and foreign keys are switched on for every
connection, and each transaction starts with BEGIN IMMEDIATE so two writers never
deadlock on a lock upgrade ("database is locked").
PostgreSQL (production): row-level locks via SELECT ... FOR UPDATE.
"""

import datetime
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    """Declarative base; every model gets `pk` as an alias of its integer `id`."""

    @property
    def pk(self):
        return getattr(self, 'id', None)


def utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def localdate() -> datetime.date:
    """Today's date in the plant's time zone (daily counts reset at local midnight)."""
    return datetime.datetime.now(settings.tz).date()


def localtime(value: datetime.datetime | None) -> datetime.datetime | None:
    """Convert a stored timestamp to the plant's time zone (naive values are UTC)."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.astimezone(settings.tz)


def local_day_bounds(start: datetime.date, end: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """UTC instants covering local calendar days start..end inclusive: [start 00:00, end+1 00:00)."""
    tz = settings.tz
    lo = datetime.datetime.combine(start, datetime.time.min, tzinfo=tz).astimezone(datetime.timezone.utc)
    hi = datetime.datetime.combine(end + datetime.timedelta(days=1), datetime.time.min, tzinfo=tz).astimezone(
        datetime.timezone.utc
    )
    return lo, hi


def _configure_sqlite(engine: Engine) -> None:
    @event.listens_for(engine, 'connect')
    def _on_connect(dbapi_connection, _record):
        # Let SQLAlchemy (not the sqlite3 module) decide when transactions begin.
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.execute('PRAGMA synchronous=FULL')
        cursor.execute('PRAGMA foreign_keys=ON')
        cursor.execute('PRAGMA busy_timeout=20000')
        cursor.close()

    @event.listens_for(engine, 'begin')
    def _on_begin(conn):
        conn.exec_driver_sql('BEGIN IMMEDIATE')


def make_engine(url: str) -> Engine:
    if url.startswith('sqlite'):
        engine = create_engine(url, connect_args={'check_same_thread': False, 'timeout': 20})
        _configure_sqlite(engine)
        return engine
    connect_args = {}
    if url.startswith('postgresql'):
        connect_args['sslmode'] = 'require' if 'sslmode=' not in url else None
        connect_args = {k: v for k, v in connect_args.items() if v}
    # pool_pre_ping + recycle: hosted Postgres (e.g. Neon) drops idle connections.
    return create_engine(url, pool_pre_ping=True, pool_recycle=600, connect_args=connect_args)


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, rolled back if the handler fails."""
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def atomic(db: Session) -> Iterator[None]:
    """
    All-or-nothing block inside the current transaction (a SAVEPOINT): if anything in the
    block raises, every change made in it is undone and the error propagates.
    """
    with db.begin_nested():
        yield
