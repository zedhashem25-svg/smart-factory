"""Authentication, password hashing (scrypt), session lifecycle, and brute-force protection.

Architecture:
- Passwords hashed with OpenSSL scrypt (memory-hard KDF, 16-byte random salt, constant-time verify).
- Revocable database-backed opaque session tokens (256-bit random, stored as SHA-256 hash only).
- Delivered via HttpOnly SameSite=Lax cookie (`sf_session`) and optional `Authorization: Bearer`.
- Sliding-window brute-force lockout per username (DB-backed) and per client IP (in-memory).
- Zero hardcoded passwords or lab keys in source code.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db import db_connection, is_db_configured

SESSION_COOKIE_NAME = "sf_session"
SESSION_TTL_HOURS = int(os.getenv("SESSION_TTL_HOURS", "12"))
MAX_FAILED_LOGINS = int(os.getenv("MAX_FAILED_LOGINS", "5"))
LOCKOUT_MINUTES = int(os.getenv("LOCKOUT_MINUTES", "5"))
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
LOCAL_BRANCH_ID = os.getenv("LOCAL_BRANCH_ID", "f1")

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32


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


class IpRateLimiter:
    """In-memory sliding window limiter to protect /auth/login from IP flooding."""

    def __init__(self, max_attempts: int = 15, window_seconds: int = 300) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def is_limited(self, ip: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            q = self._hits[ip]
            while q and q[0] < cutoff:
                q.popleft()
            return len(q) >= self.max_attempts

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._hits[ip].append(now)

    def clear(self, ip: str) -> None:
        with self._lock:
            self._hits.pop(ip, None)


login_ip_limiter = IpRateLimiter()


class AuthStore:
    """PostgreSQL-backed user & session store."""

    def has_any_users(self) -> bool:
        if not is_db_configured():
            return False
        with db_connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
            return int(row["cnt"]) > 0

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
        if self.has_any_users():
            return False
        self.create_user(
            username=init_user,
            full_name=os.getenv("INITIAL_ADMIN_FULLNAME", "System Administrator"),
            role="system_admin",
            password=init_pass,
            branch_id=LOCAL_BRANCH_ID,
            scope="branch",
            is_active=True,
        )
        return True

    def list_users(self) -> list[dict[str, Any]]:
        with db_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, username, full_name, role, branch_id, scope, is_active,
                       failed_login_attempts, locked_until, created_at, updated_at
                FROM users
                ORDER BY id ASC
                """
            ).fetchall()
            return [self._serialize_user(r) for r in rows]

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
        if branch_id is not None:
            fields.append("branch_id = %s")
            values.append(branch_id)
        if scope is not None:
            fields.append("scope = %s")
            values.append(scope)
        if new_password is not None:
            fields.append("password_hash = %s")
            values.append(hash_password(new_password))

        if not fields:
            return None
        fields.append("updated_at = NOW()")
        values.append(user_id)

        with db_connection() as conn:
            row = conn.execute(
                f"""
                UPDATE users
                SET {', '.join(fields)}
                WHERE id = %s
                RETURNING id, username, full_name, role, branch_id, scope, is_active,
                          failed_login_attempts, locked_until, created_at, updated_at
                """,
                values,
            ).fetchone()
            if row is None:
                return None
            # Immediately revoke sessions if user is deactivated or password is reset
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
        """Verify credentials, enforce lockout, and create a revocable DB session."""
        uname = username.strip().lower()
        now = datetime.now(timezone.utc)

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
                raise PermissionError("INVALID_CREDENTIALS")

            if not user["is_active"]:
                raise PermissionError("ACCOUNT_DISABLED")

            locked_until = user["locked_until"]
            if locked_until is not None and locked_until > now:
                raise PermissionError("ACCOUNT_LOCKED")

            if not verify_password(password, user["password_hash"]):
                attempts = int(user["failed_login_attempts"] or 0) + 1
                new_lock = (now + timedelta(minutes=LOCKOUT_MINUTES)) if attempts >= MAX_FAILED_LOGINS else None
                conn.execute(
                    """
                    UPDATE users
                    SET failed_login_attempts = %s, locked_until = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (attempts, new_lock, user["id"]),
                )
                raise PermissionError("ACCOUNT_LOCKED" if new_lock else "INVALID_CREDENTIALS")

            # Valid credentials: reset lockout counters and mint session token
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
            return raw_token, auth_user, expires_at

    def resolve_session(self, raw_token: str | None) -> AuthenticatedUser | None:
        if not raw_token or not is_db_configured():
            return None
        token_hash = hash_session_token(raw_token.strip())
        now = datetime.now(timezone.utc)
        try:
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
        except Exception:
            return None

    def revoke_session(self, raw_token: str | None) -> None:
        if not raw_token or not is_db_configured():
            return
        token_hash = hash_session_token(raw_token.strip())
        with db_connection() as conn:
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
