"""Database connection pooling, typed exceptions, and transaction management for PostgreSQL (Phase 3C).

Design Guarantees:
- Uses `psycopg_pool.ConnectionPool` with configurable min/max size, acquire timeout, max lifetime,
  and `check=ConnectionPool.check_connection` so broken connections after a PostgreSQL restart
  are transparently discarded and recovered without crashing the backend.
- Automatically handles `DATABASE_URL` changes (e.g. during isolated test suites) and clean shutdown
  via `close_db_pool()` inside FastAPI Lifespan.
- Guarantees every transaction commits or rolls back cleanly with zero leaked connections.
"""
from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from typing import Any, Iterator

try:
    import psycopg
    from psycopg.rows import dict_row, tuple_row
except ImportError:  # pragma: no cover
    psycopg = None
    dict_row = None
    tuple_row = None

try:
    from psycopg_pool import ConnectionPool, PoolTimeout
except ImportError:  # pragma: no cover
    ConnectionPool = None
    PoolTimeout = TimeoutError


class DatabaseUnavailableError(RuntimeError):
    """Raised when PostgreSQL cannot be reached or fails operationally."""


class DatabaseIntegrityError(ValueError):
    """Raised on unique/foreign-key constraint violations."""


_pool_lock = threading.Lock()
_pool: Any = None
_pool_url: str = ""


def get_database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise DatabaseUnavailableError("DATABASE_URL is not configured.")
    return url


def is_db_configured() -> bool:
    return psycopg is not None and bool(os.getenv("DATABASE_URL", "").strip())


def init_db_pool() -> bool:
    """Initialize (or reinitialize if DATABASE_URL changed) the PostgreSQL connection pool."""
    global _pool, _pool_url
    if not is_db_configured() or ConnectionPool is None:
        return False
    url = os.getenv("DATABASE_URL", "").strip()
    min_size = max(int(os.getenv("DB_POOL_MIN_SIZE", "2")), 1)
    max_size = max(int(os.getenv("DB_POOL_MAX_SIZE", "16")), min_size)
    timeout_sec = max(float(os.getenv("DB_POOL_TIMEOUT_SEC", "5.0")), 0.5)
    max_lifetime = max(float(os.getenv("DB_POOL_MAX_LIFETIME_SEC", "1800.0")), 60.0)
    max_idle = max(float(os.getenv("DB_POOL_MAX_IDLE_SEC", "300.0")), 30.0)

    with _pool_lock:
        if _pool is not None and _pool_url == url and not getattr(_pool, "closed", False):
            return True
        if _pool is not None:
            try:
                _pool.close(timeout=3.0)
            except Exception:
                pass
            _pool = None
        try:
            _pool = ConnectionPool(
                conninfo=url,
                min_size=min_size,
                max_size=max_size,
                timeout=timeout_sec,
                max_lifetime=max_lifetime,
                max_idle=max_idle,
                check=ConnectionPool.check_connection,
                kwargs={"connect_timeout": 3},
                open=True,
            )
            _pool_url = url
            return True
        except Exception:
            _pool = None
            _pool_url = ""
            return False


def close_db_pool() -> None:
    """Gracefully close the PostgreSQL connection pool during application shutdown."""
    global _pool, _pool_url
    with _pool_lock:
        if _pool is not None:
            try:
                _pool.close(timeout=5.0)
            except Exception:
                pass
            _pool = None
            _pool_url = ""


def get_pool_stats() -> dict[str, Any]:
    """Return live PostgreSQL connection pool metrics for operational observability."""
    with _pool_lock:
        if _pool is None or getattr(_pool, "closed", False):
            return {
                "pooled": False,
                "min_size": 0,
                "max_size": 0,
                "pool_size": 0,
                "pool_available": 0,
                "requests_waiting": 0,
            }
        try:
            st = _pool.get_stats()
        except Exception:
            st = {}
        return {
            "pooled": True,
            "min_size": getattr(_pool, "min_size", 0),
            "max_size": getattr(_pool, "max_size", 0),
            "pool_size": int(st.get("pool_size", 0)),
            "pool_available": int(st.get("pool_available", 0)),
            "requests_waiting": int(st.get("requests_waiting", 0)),
            "connections_num": int(st.get("connections_num", 0)),
            "connections_errors": int(st.get("connections_errors", 0)),
        }


@contextmanager
def db_connection(*, timeout: int = 3, as_dict: bool = True) -> Iterator[Any]:
    """Acquire a pooled (or direct fallback) transactional PostgreSQL connection with automatic commit/rollback."""
    if psycopg is None:
        raise DatabaseUnavailableError("PostgreSQL driver is not installed.")
    url = get_database_url()
    row_factory = dict_row if (as_dict and dict_row is not None) else tuple_row

    pool_ref = None
    with _pool_lock:
        if _pool is not None and _pool_url == url and not getattr(_pool, "closed", False):
            pool_ref = _pool

    if pool_ref is not None:
        try:
            with pool_ref.connection(timeout=float(max(timeout, 1))) as conn:
                prev_rf = conn.row_factory
                conn.row_factory = row_factory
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
                    if isinstance(exc, psycopg.errors.IntegrityError):
                        raise DatabaseIntegrityError("Database constraint violation.") from exc
                    if isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError, psycopg.DatabaseError)):
                        raise DatabaseUnavailableError("Database operation failed.") from exc
                    raise
                finally:
                    try:
                        conn.row_factory = prev_rf
                    except Exception:
                        pass
            return
        except (DatabaseUnavailableError, DatabaseIntegrityError):
            raise
        except (PoolTimeout, psycopg.OperationalError, psycopg.InterfaceError) as exc:
            raise DatabaseUnavailableError("Unable to acquire PostgreSQL connection from pool.") from exc

    # Direct connection fallback (e.g., when called outside Lifespan or with an overridden DATABASE_URL in tests)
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
        if isinstance(exc, psycopg.errors.IntegrityError):
            raise DatabaseIntegrityError("Database constraint violation.") from exc
        if isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError, psycopg.DatabaseError)):
            raise DatabaseUnavailableError("Database operation failed.") from exc
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass
