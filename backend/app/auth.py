"""Authentication, password hashing (scrypt), revocable sessions, and PostgreSQL rate limiting.

Phase 3A Closure Fixes:
1. Login lockout transaction commits `failed_login_attempts` and `locked_until` BEFORE raising PermissionError.
2. IP rate limiting is persisted in PostgreSQL (`login_rate_limits`), surviving multi-worker & restarts.
3. First admin bootstrap uses a PostgreSQL transaction-scoped advisory lock (`pg_advisory_xact_lock`)
   for atomic single-winner execution under concurrent requests.
4. Branch-scoped user listing and updates strictly enforce `branch_id` isolation.
5. Database outages raise `DatabaseUnavailableError` (mapped to HTTP 503) rather than silent fallback.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import struct
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db import DatabaseUnavailableError, db_connection, is_db_configured

SESSION_COOKIE_NAME = "sf_session"
SESSION_TTL_HOURS = int(os.getenv("SESSION_TTL_HOURS", "12"))
MAX_FAILED_LOGINS = int(os.getenv("MAX_FAILED_LOGINS", "5"))
LOCKOUT_MINUTES = int(os.getenv("LOCKOUT_MINUTES", "5"))
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
LOCAL_BRANCH_ID = os.getenv("LOCAL_BRANCH_ID", "f1")

BOOTSTRAP_ADVISORY_LOCK_KEY = 73910421

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32


class BootstrapAlreadyInitializedError(RuntimeError):
    """Raised when bootstrap is attempted after an admin account already exists."""


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: int
    username: str
    full_name: str
    role: str
    branch_id: str
    scope: str
    is_active: bool
    session_id: int | None = None


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_hex, dk_hex = stored_hash.split("$", 5)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _ip_advisory_lock_key(ip: str) -> int:
    """Derive a deterministic signed 64-bit PostgreSQL advisory lock key per IP address."""
    digest = hashlib.blake2b(f"sf-login-rl:{ip[:64]}".encode("utf-8"), digest_size=8).digest()
    return struct.unpack(">q", digest)[0]


class DatabaseIpRateLimiter:
    """Atomic PostgreSQL-backed sliding-window IP rate limiter (per-IP lock, multi-process & restart safe)."""

    def __init__(self, max_attempts: int = 15, window_seconds: int = 300) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds

    def consume_if_allowed(
        self,
        ip: str,
        *,
        window_seconds: int | None = None,
        max_attempts: int | None = None,
    ) -> bool:
        """Atomically check the IP rate limit and record the attempt under a per-IP PostgreSQL advisory lock.

        Returns True if the attempt is permitted (and recorded), or False if the IP has reached the limit.
        Different IP addresses use distinct advisory lock keys and never block each other.
        """
        win = self.window_seconds if window_seconds is None else window_seconds
        limit = self.max_attempts if max_attempts is None else max_attempts
        norm_ip = ip[:64]
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=win)
        lock_key = _ip_advisory_lock_key(norm_ip)

        with db_connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))
            conn.execute(
                "DELETE FROM login_rate_limits WHERE ip_address = %s AND attempted_at < %s",
                (norm_ip, cutoff),
            )
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM login_rate_limits
                WHERE ip_address = %s AND attempted_at >= %s
                """,
                (norm_ip, cutoff),
            ).fetchone()
            if int(row["cnt"]) >= limit:
                return False
            conn.execute(
                "INSERT INTO login_rate_limits (ip_address, attempted_at) VALUES (%s, NOW())",
                (norm_ip,),
            )
            return True

    def is_limited(self, ip: str, *, window_seconds: int | None = None, max_attempts: int | None = None) -> bool:
        win = self.window_seconds if window_seconds is None else window_seconds
        limit = self.max_attempts if max_attempts is None else max_attempts
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=win)
        with db_connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM login_rate_limits
                WHERE ip_address = %s AND attempted_at >= %s
                """,
                (ip[:64], cutoff),
            ).fetchone()
            return int(row["cnt"]) >= limit

    def record_failure(self, ip: str) -> None:
        norm_ip = ip[:64]
        prune_before = datetime.now(timezone.utc) - timedelta(seconds=max(self.window_seconds * 2, 600))
        lock_key = _ip_advisory_lock_key(norm_ip)
        with db_connection(as_dict=False) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))
            conn.execute(
                "INSERT INTO login_rate_limits (ip_address, attempted_at) VALUES (%s, NOW())",
                (norm_ip,),
            )
            conn.execute(
                "DELETE FROM login_rate_limits WHERE ip_address = %s AND attempted_at < %s",
                (norm_ip, prune_before),
            )

    def clear(self, ip: str) -> None:
        norm_ip = ip[:64]
        lock_key = _ip_advisory_lock_key(norm_ip)
        with db_connection(as_dict=False) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))
            conn.execute("DELETE FROM login_rate_limits WHERE ip_address = %s", (norm_ip,))


login_ip_limiter = DatabaseIpRateLimiter()


class AuthStore:
    """PostgreSQL-backed user & session store."""

    def has_any_users(self) -> bool:
        with db_connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
            return int(row["cnt"]) > 0

    def bootstrap_first_admin(
        self,
        *,
        username: str,
        full_name: str,
        password: str,
        branch_id: str = LOCAL_BRANCH_ID,
        ip_address: str = "",
        user_agent: str = "",
    ) -> tuple[str, AuthenticatedUser, datetime]:
        """Atomically create the first system_admin using a PostgreSQL advisory lock."""
        uname = username.strip().lower()
        pw_hash = hash_password(password)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(hours=SESSION_TTL_HOURS)
        raw_token = secrets.token_urlsafe(32)
        token_hash = hash_session_token(raw_token)

        with db_connection() as conn:
            # Serialize concurrent bootstrap attempts across all workers/connections
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (BOOTSTRAP_ADVISORY_LOCK_KEY,))
            cnt_row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
            if int(cnt_row["cnt"]) > 0:
                raise BootstrapAlreadyInitializedError("System already initialized.")

            user_row = conn.execute(
                """
                INSERT INTO users (username, full_name, role, password_hash, branch_id, scope, is_active)
                VALUES (%s, %s, 'system_admin', %s, %s, 'branch', TRUE)
                RETURNING id, username, full_name, role, branch_id, scope, is_active
                """,
                (uname, full_name.strip(), pw_hash, branch_id),
            ).fetchone()

            sess_row = conn.execute(
                """
                INSERT INTO user_sessions (token_hash, user_id, branch_id, ip_address, user_agent, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (token_hash, user_row["id"], user_row["branch_id"], ip_address[:64], user_agent[:200], expires_at),
            ).fetchone()

            auth_user = AuthenticatedUser(
                user_id=int(user_row["id"]),
                username=str(user_row["username"]),
                full_name=str(user_row["full_name"]),
                role=str(user_row["role"]),
                branch_id=str(user_row["branch_id"]),
                scope=str(user_row["scope"]),
                is_active=True,
                session_id=int(sess_row["id"]),
            )
            return raw_token, auth_user, expires_at

    def create_user(
        self,
        *,
        username: str,
        full_name: str,
        role: str,
        password: str,
        branch_id: str = LOCAL_BRANCH_ID,
        scope: str = "branch",
        is_active: bool = True,
    ) -> dict[str, Any]:
        uname = username.strip().lower()
        pw_hash = hash_password(password)
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO users (username, full_name, role, password_hash, branch_id, scope, is_active)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, username, full_name, role, branch_id, scope, is_active, created_at
                """,
                (uname, full_name.strip(), role, pw_hash, branch_id, scope, is_active),
            ).fetchone()
            return self._serialize_user(row)

    def ensure_env_bootstrap_admin(self) -> bool:
        """Optionally create initial admin from env vars ONLY if DB has 0 users."""
        init_user = os.getenv("INITIAL_ADMIN_USERNAME", "").strip()
        init_pass = os.getenv("INITIAL_ADMIN_PASSWORD", "").strip()
        if not init_user or not init_pass or not is_db_configured():
            return False
        try:
            self.bootstrap_first_admin(
                username=init_user,
                full_name=os.getenv("INITIAL_ADMIN_FULLNAME", "System Administrator"),
                password=init_pass,
                branch_id=LOCAL_BRANCH_ID,
            )
            return True
        except BootstrapAlreadyInitializedError:
            return False

    def list_users(self, *, branch_id: str | None = None) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, username, full_name, role, branch_id, scope, is_active,
                           failed_login_attempts, locked_until, created_at, updated_at
                    FROM users
                    WHERE branch_id = %s
                    ORDER BY id ASC
                    """,
                    (branch_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, username, full_name, role, branch_id, scope, is_active,
                           failed_login_attempts, locked_until, created_at, updated_at
                    FROM users
                    ORDER BY id ASC
                    """
                ).fetchall()
            return [self._serialize_user(r) for r in rows]

    def get_user_by_id(self, user_id: int, *, branch_id: str | None = None) -> dict[str, Any] | None:
        with db_connection() as conn:
            if branch_id is not None:
                row = conn.execute(
                    """
                    SELECT id, username, full_name, role, branch_id, scope, is_active,
                           failed_login_attempts, locked_until, created_at, updated_at
                    FROM users
                    WHERE id = %s AND branch_id = %s
                    """,
                    (user_id, branch_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT id, username, full_name, role, branch_id, scope, is_active,
                           failed_login_attempts, locked_until, created_at, updated_at
                    FROM users
                    WHERE id = %s
                    """,
                    (user_id,),
                ).fetchone()
            return self._serialize_user(row) if row else None

    def update_user(
        self,
        user_id: int,
        *,
        full_name: str | None = None,
        role: str | None = None,
        is_active: bool | None = None,
        branch_id: str | None = None,
        scope: str | None = None,
        new_password: str | None = None,
        required_branch_id: str | None = None,
    ) -> dict[str, Any] | None:
        fields: list[str] = []
        values: list[Any] = []
        if full_name is not None:
            fields.append("full_name = %s")
            values.append(full_name.strip())
        if role is not None:
            fields.append("role = %s")
            values.append(role)
        if is_active is not None:
            fields.append("is_active = %s")
            values.append(is_active)
            if is_active:
                fields.append("failed_login_attempts = 0")
                fields.append("locked_until = NULL")
        if branch_id is not None and required_branch_id is None:
            fields.append("branch_id = %s")
            values.append(branch_id)
        if scope is not None and required_branch_id is None:
            fields.append("scope = %s")
            values.append(scope)
        if new_password is not None:
            fields.append("password_hash = %s")
            values.append(hash_password(new_password))

        if not fields:
            return None
        fields.append("updated_at = NOW()")
        where_clause = "WHERE id = %s"
        values.append(user_id)
        if required_branch_id is not None:
            where_clause += " AND branch_id = %s"
            values.append(required_branch_id)

        with db_connection() as conn:
            row = conn.execute(
                f"""
                UPDATE users
                SET {', '.join(fields)}
                {where_clause}
                RETURNING id, username, full_name, role, branch_id, scope, is_active,
                          failed_login_attempts, locked_until, created_at, updated_at
                """,
                values,
            ).fetchone()
            if row is None:
                return None
            if is_active is False or new_password is not None:
                conn.execute(
                    "UPDATE user_sessions SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
                    (user_id,),
                )
            return self._serialize_user(row)

    def authenticate_and_create_session(
        self,
        *,
        username: str,
        password: str,
        ip_address: str = "",
        user_agent: str = "",
    ) -> tuple[str, AuthenticatedUser, datetime]:
        """Verify credentials, commit failed-attempt lockout cleanly, and create a revocable DB session."""
        uname = username.strip().lower()
        now = datetime.now(timezone.utc)
        failure_code: str | None = None
        result: tuple[str, AuthenticatedUser, datetime] | None = None

        with db_connection() as conn:
            user = conn.execute(
                """
                SELECT id, username, full_name, role, password_hash, branch_id, scope,
                       is_active, failed_login_attempts, locked_until
                FROM users
                WHERE username = %s
                """,
                (uname,),
            ).fetchone()

            if user is None:
                failure_code = "INVALID_CREDENTIALS"
            elif not user["is_active"]:
                failure_code = "ACCOUNT_DISABLED"
            elif user["locked_until"] is not None and user["locked_until"] > now:
                failure_code = "ACCOUNT_LOCKED"
            elif not verify_password(password, user["password_hash"]):
                # If an old lock already expired, restart failure count from 1
                prev_attempts = 0 if (user["locked_until"] is not None and user["locked_until"] <= now) else int(user["failed_login_attempts"] or 0)
                attempts = prev_attempts + 1
                new_lock = (now + timedelta(minutes=LOCKOUT_MINUTES)) if attempts >= MAX_FAILED_LOGINS else None
                conn.execute(
                    """
                    UPDATE users
                    SET failed_login_attempts = %s, locked_until = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (attempts, new_lock, user["id"]),
                )
                # Exit `with db_connection()` normally so PostgreSQL COMMITS the lockout update!
                failure_code = "ACCOUNT_LOCKED" if new_lock else "INVALID_CREDENTIALS"
            else:
                conn.execute(
                    "UPDATE users SET failed_login_attempts = 0, locked_until = NULL, updated_at = NOW() WHERE id = %s",
                    (user["id"],),
                )
                raw_token = secrets.token_urlsafe(32)
                token_hash = hash_session_token(raw_token)
                expires_at = now + timedelta(hours=SESSION_TTL_HOURS)
                sess_row = conn.execute(
                    """
                    INSERT INTO user_sessions (token_hash, user_id, branch_id, ip_address, user_agent, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (token_hash, user["id"], user["branch_id"], ip_address[:64], user_agent[:200], expires_at),
                ).fetchone()

                auth_user = AuthenticatedUser(
                    user_id=int(user["id"]),
                    username=str(user["username"]),
                    full_name=str(user["full_name"]),
                    role=str(user["role"]),
                    branch_id=str(user["branch_id"]),
                    scope=str(user["scope"]),
                    is_active=True,
                    session_id=int(sess_row["id"]),
                )
                result = (raw_token, auth_user, expires_at)

        if failure_code is not None:
            raise PermissionError(failure_code)
        assert result is not None
        return result

    def resolve_session(self, raw_token: str | None) -> AuthenticatedUser | None:
        if not raw_token:
            return None
        token_hash = hash_session_token(raw_token.strip())
        now = datetime.now(timezone.utc)
        with db_connection() as conn:
            row = conn.execute(
                """
                SELECT s.id AS session_id, s.expires_at, s.revoked_at,
                       u.id AS user_id, u.username, u.full_name, u.role,
                       u.branch_id, u.scope, u.is_active
                FROM user_sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = %s
                """,
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            if row["revoked_at"] is not None or not row["is_active"] or row["expires_at"] <= now:
                return None
            return AuthenticatedUser(
                user_id=int(row["user_id"]),
                username=str(row["username"]),
                full_name=str(row["full_name"]),
                role=str(row["role"]),
                branch_id=str(row["branch_id"]),
                scope=str(row["scope"]),
                is_active=True,
                session_id=int(row["session_id"]),
            )

    def revoke_session(self, raw_token: str | None) -> None:
        if not raw_token:
            return
        token_hash = hash_session_token(raw_token.strip())
        with db_connection(as_dict=False) as conn:
            conn.execute(
                "UPDATE user_sessions SET revoked_at = NOW() WHERE token_hash = %s AND revoked_at IS NULL",
                (token_hash,),
            )

    def change_own_password(
        self,
        *,
        user_id: int,
        current_password: str,
        new_password: str,
        keep_session_id: int | None = None,
    ) -> None:
        with db_connection() as conn:
            row = conn.execute("SELECT password_hash FROM users WHERE id = %s", (user_id,)).fetchone()
            if row is None or not verify_password(current_password, row["password_hash"]):
                raise PermissionError("INVALID_CURRENT_PASSWORD")
            new_hash = hash_password(new_password)
            conn.execute(
                "UPDATE users SET password_hash = %s, updated_at = NOW() WHERE id = %s",
                (new_hash, user_id),
            )
            if keep_session_id is not None:
                conn.execute(
                    "UPDATE user_sessions SET revoked_at = NOW() WHERE user_id = %s AND id <> %s AND revoked_at IS NULL",
                    (user_id, keep_session_id),
                )
            else:
                conn.execute(
                    "UPDATE user_sessions SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL",
                    (user_id,),
                )

    @staticmethod
    def _serialize_user(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "full_name": str(row["full_name"]),
            "role": str(row["role"]),
            "branch_id": str(row["branch_id"]),
            "scope": str(row["scope"]),
            "is_active": bool(row["is_active"]),
            "failed_login_attempts": int(row.get("failed_login_attempts") or 0),
            "locked_until": row["locked_until"].isoformat() if row.get("locked_until") else None,
            "created_at": row["created_at"].isoformat() if hasattr(row.get("created_at"), "isoformat") else str(row.get("created_at", "")),
        }
