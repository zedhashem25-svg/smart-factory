"""Database connection management and transaction helper for PostgreSQL."""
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


def get_database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL environment variable is required. "
            "Configure it in .env or container environment."
        )
    return url


def is_db_configured() -> bool:
    return psycopg is not None and bool(os.getenv("DATABASE_URL", "").strip())


@contextmanager
def db_connection(*, timeout: int = 3, as_dict: bool = True) -> Iterator[Any]:
    """Open a transactional PostgreSQL connection with automatic commit/rollback."""
    if psycopg is None:
        raise RuntimeError("psycopg driver is not installed")
    url = get_database_url()
    row_factory = dict_row if (as_dict and dict_row is not None) else None
    conn = psycopg.connect(url, connect_timeout=timeout, row_factory=row_factory)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
