"""Database connection management, typed exceptions, and transaction helper for PostgreSQL."""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover
    psycopg = None
    dict_row = None


class DatabaseUnavailableError(RuntimeError):
    """Raised when PostgreSQL cannot be reached or fails operationally."""


class DatabaseIntegrityError(ValueError):
    """Raised on unique/foreign-key constraint violations."""


def get_database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise DatabaseUnavailableError("DATABASE_URL is not configured.")
    return url


def is_db_configured() -> bool:
    return psycopg is not None and bool(os.getenv("DATABASE_URL", "").strip())


@contextmanager
def db_connection(*, timeout: int = 3, as_dict: bool = True) -> Iterator[Any]:
    """Open a transactional PostgreSQL connection with automatic commit/rollback and typed errors."""
    if psycopg is None:
        raise DatabaseUnavailableError("PostgreSQL driver is not installed.")
    url = get_database_url()
    row_factory = dict_row if (as_dict and dict_row is not None) else None
    try:
        conn = psycopg.connect(url, connect_timeout=timeout, row_factory=row_factory)
    except Exception as exc:
        raise DatabaseUnavailableError("Unable to connect to PostgreSQL.") from exc

    try:
        yield conn
        conn.commit()
    except (DatabaseUnavailableError, DatabaseIntegrityError):
        conn.rollback()
        raise
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        if psycopg is not None and isinstance(exc, psycopg.errors.IntegrityError):
            raise DatabaseIntegrityError("Database constraint violation.") from exc
        if psycopg is not None and isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError, psycopg.DatabaseError)):
            raise DatabaseUnavailableError("Database operation failed.") from exc
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass
