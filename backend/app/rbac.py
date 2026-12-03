"""Role-Based Access Control (RBAC), CSRF guard, and Persistent Audit Trail.

Phase 3A Security Hardening:
- Zero hardcoded API keys or default passwords.
- Strict Deny-by-Default: every protected route requires a valid DB-backed session
  (HttpOnly `sf_session` cookie or `Authorization: Bearer <token>`) and an explicit permission.
- Cookie-authenticated state-changing requests (POST/PUT/PATCH/DELETE) require
  `X-Requested-With: SmartFactory` header as a CSRF barrier.
"""
from __future__ import annotations

import hmac
import os
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import Cookie, Header, HTTPException, Request

from app.auth import AuthStore, AuthenticatedUser, LOCAL_BRANCH_ID, SESSION_COOKIE_NAME
from app.db import db_connection, is_db_configured

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "operator": {
        "telemetry:read",
        "downtime:annotate",
        "alerts:ack",
    },
    "maintenance_tech": {
        "telemetry:read",
        "maintenance:log",
        "protocol:decode",
        "alerts:ack",
    },
    "production_eng": {
        "telemetry:read",
        "protocol:decode",
        "oee:configure",
        "telemetry:ingest",
        "downtime:annotate",
        "alerts:ack",
        "erp:manage",
    },
    "plant_manager": {
        "telemetry:read",
        "audit:read",
        "alerts:ack",
    },
    "system_admin": {
        "telemetry:read",
        "telemetry:ingest",
        "protocol:decode",
        "oee:configure",
        "maintenance:log",
        "downtime:annotate",
        "alerts:ack",
        "erp:manage",
        "audit:read",
        "spool:manage",
        "user:manage",
    },
}

VALID_ROLES = frozenset(ROLE_PERMISSIONS.keys())
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass(frozen=True)
class Principal:
    actor: str
    role: str
    user_id: int | None = None
    full_name: str = ""
    branch_id: str = LOCAL_BRANCH_ID
    scope: str = "branch"
    session_id: int | None = None

    def has_permission(self, permission: str) -> bool:
        return permission in ROLE_PERMISSIONS.get(self.role, set())

    def effective_branch(self) -> str | None:
        """Return branch_id filter for branch-scoped users, or None for global-scope users."""
        return None if self.scope == "global" else self.branch_id


class AuditTrail:
    """Persistent PostgreSQL + bounded in-memory fallback audit log."""

    def __init__(self, max_memory_entries: int = 200) -> None:
        self._memory: deque[dict[str, Any]] = deque(maxlen=max_memory_entries)

    def record(
        self,
        *,
        actor: str,
        role: str,
        action: str,
        resource: str,
        outcome: str,
        detail: str = "",
        branch_id: str = LOCAL_BRANCH_ID,
    ) -> dict[str, Any]:
        ts = datetime.now(timezone.utc)
        entry = {
            "ts": ts.isoformat(),
            "actor": actor,
            "role": role,
            "action": action,
            "resource": resource,
            "outcome": outcome,
            "detail": detail,
            "branch_id": branch_id,
        }
        self._memory.appendleft(entry)
        if is_db_configured():
            try:
                with db_connection(timeout=2, as_dict=False) as conn:
                    conn.execute(
                        """
                        INSERT INTO audit_logs (ts, actor, role, action, resource, outcome, detail, branch_id)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (ts, actor, role, action, resource, outcome, detail, branch_id),
                    )
            except Exception:
                pass
        return entry

    def recent(self, limit: int = 50, *, branch_id: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        with db_connection(timeout=2, as_dict=True) as conn:
            if branch_id is not None:
                rows = conn.execute(
                    """
                    SELECT ts, actor, role, action, resource, outcome, detail, branch_id
                    FROM audit_logs
                    WHERE branch_id = %s
                    ORDER BY ts DESC, id DESC
                    LIMIT %s
                    """,
                    (branch_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT ts, actor, role, action, resource, outcome, detail, branch_id
                    FROM audit_logs
                    ORDER BY ts DESC, id DESC
                    LIMIT %s
                    """,
                    (limit,),
                ).fetchall()
            return [
                {
                    **row,
                    "ts": row["ts"].isoformat() if hasattr(row["ts"], "isoformat") else str(row["ts"]),
                }
                for row in rows
            ]


def extract_session_token(
    authorization: str | None,
    cookie_token: str | None,
) -> tuple[str | None, bool]:
    """Return (raw_token, from_cookie)."""
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip(), False
    if cookie_token:
        return cookie_token.strip(), True
    return None, False


def _to_principal(user: AuthenticatedUser) -> Principal:
    return Principal(
        actor=user.username,
        role=user.role,
        user_id=user.user_id,
        full_name=user.full_name,
        branch_id=user.branch_id,
        scope=user.scope,
        session_id=user.session_id,
    )


def require_authenticated(auth_store: AuthStore, audit: AuditTrail):
    """FastAPI dependency requiring a valid authenticated session (any role)."""

    def _dependency(
        request: Request,
        authorization: str | None = Header(default=None, alias="Authorization"),
        sf_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
        x_requested_with: str | None = Header(default=None, alias="X-Requested-With"),
    ) -> Principal:
        resource = f"{request.method} {request.url.path}"
        token, from_cookie = extract_session_token(authorization, sf_session)
        user = auth_store.resolve_session(token)
        if user is None:
            audit.record(
                actor="anonymous",
                role="unauthenticated",
                action="auth:session_required",
                resource=resource,
                outcome="DENIED_UNAUTHENTICATED",
                detail="Missing, expired, or revoked session",
            )
            raise HTTPException(
                status_code=401,
                detail="Authentication required. Please sign in.",
            )
        if from_cookie and request.method.upper() in MUTATING_METHODS:
            if (x_requested_with or "").strip() != "SmartFactory":
                audit.record(
                    actor=user.username,
                    role=user.role,
                    action="security:csrf_check",
                    resource=resource,
                    outcome="DENIED_CSRF",
                    detail="Missing X-Requested-With CSRF header on cookie-authenticated mutation",
                    branch_id=user.branch_id,
                )
                raise HTTPException(
                    status_code=403,
                    detail="CSRF verification failed.",
                )
        return _to_principal(user)

    return _dependency


def require_permission(permission: str, auth_store: AuthStore, audit: AuditTrail):
    """FastAPI dependency enforcing Deny-by-Default RBAC permission + audit logging."""
    auth_dep = require_authenticated(auth_store, audit)

    def _dependency(
        request: Request,
        authorization: str | None = Header(default=None, alias="Authorization"),
        sf_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
        x_requested_with: str | None = Header(default=None, alias="X-Requested-With"),
    ) -> Principal:
        principal = auth_dep(
            request=request,
            authorization=authorization,
            sf_session=sf_session,
            x_requested_with=x_requested_with,
        )
        if not principal.has_permission(permission):
            resource = f"{request.method} {request.url.path}"
            audit.record(
                actor=principal.actor,
                role=principal.role,
                action=permission,
                resource=resource,
                outcome="DENIED_FORBIDDEN",
                detail=f"Role '{principal.role}' lacks permission '{permission}'",
                branch_id=principal.branch_id,
            )
            raise HTTPException(
                status_code=403,
                detail="Forbidden: insufficient role permissions.",
            )
        return principal

    return _dependency


def require_telemetry_ingest(auth_store: AuthStore, audit: AuditTrail):
    """Allow either dedicated X-Gateway-Key (for edge gateways) or authenticated telemetry:ingest user."""

    def _dependency(
        request: Request,
        x_gateway_key: str | None = Header(default=None, alias="X-Gateway-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
        sf_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
        x_requested_with: str | None = Header(default=None, alias="X-Requested-With"),
    ) -> Principal:
        expected_gw_key = os.getenv("TELEMETRY_INGEST_KEY", "").strip()
        if expected_gw_key and x_gateway_key and hmac.compare_digest(x_gateway_key.strip(), expected_gw_key):
            return Principal(actor="edge-gateway", role="production_eng", branch_id=LOCAL_BRANCH_ID)

        perm_dep = require_permission("telemetry:ingest", auth_store, audit)
        return perm_dep(
            request=request,
            authorization=authorization,
            sf_session=sf_session,
            x_requested_with=x_requested_with,
        )

    return _dependency
