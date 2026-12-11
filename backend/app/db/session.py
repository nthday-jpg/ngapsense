"""Reusable synchronous engine and request-scoped sessions; no schema creation."""

from collections.abc import Generator
from functools import lru_cache

from psycopg import Connection
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session

from app.core.config import get_database_url


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    # Engine construction is lazy: no network connection until the first query.
    engine = create_engine(
        get_database_url(),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_timeout=5,
        connect_args={"connect_timeout": 3},
        hide_parameters=True,
    )
    event.listen(engine, "connect", _set_postgresql_timeouts)
    return engine


def _set_postgresql_timeouts(connection: Connection, _record) -> None:
    # Supavisor can ignore startup options. SET also works through its session pooler.
    # Apply them outside a transaction so pool rollbacks preserve them.
    connection.autocommit = True
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET statement_timeout = '5s'")
            cursor.execute("SET lock_timeout = '2s'")
    finally:
        connection.autocommit = False


def get_db() -> Generator[Session, None, None]:
    # close() also rolls back unfinished transactions and returns the connection to the pool.
    with Session(get_engine()) as session:
        yield session
