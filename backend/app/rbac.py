"""Role-Based Access Control (RBAC) and Audit Logging for MINJ Stack.

Roles (per doc 08_SECURITY_AND_RELIABILITY_PLAN.md):
- operator: View live dashboards and machine telemetry; cannot modify targets or view audit logs.
- maintenance_tech: View machines/faults and log maintenance notes; cannot modify OEE targets or view audit logs.
- production_eng: View OEE/lines, decode protocol frames, and update ideal cycle time / shift targets.
- plant_manager: View all plant KPIs, OEE, and audit summaries.
- system_admin: Full administrative access including audit logs, system health, and spool flush.
"""
from __future__ import annotations

import hmac
import os
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import Header, HTTPException, Request

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover
    psycopg = None
    dict_row = None

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "operator": {
        "telemetry:read",
        "downtime:annotate",
    },
    "maintenance_tech": {
        "telemetry:read",
        "maintenance:log",
        "protocol:decode",
    },
    "production_eng": {
        "telemetry:read",
        "protocol:decode",
        "oee:configure",
        "telemetry:ingest",
    },
    "plant_manager": {
        "telemetry:read",
        "audit:read",
    },
    "system_admin": {
        "telemetry:read",
        "telemetry:ingest",
        "protocol:decode",
        "oee:configure",
        "maintenance:log",
        "downtime:annotate",
        "audit:read",
        "spool:manage",
    },
}


@dataclass(frozen=True)
class Principal:
    actor: str
    role: str

    def has_permission(self, permission: str) -> bool:
        return permission in ROLE_PERMISSIONS.get(self.role, set())


def _load_api_keys() -> dict[str, Principal]:
    """Load role API keys from environment variables with lab defaults."""
    return {
        os.getenv("RBAC_KEY_OPERATOR", "sf-operator-lab-key"): Principal("operator-01", "operator"),
        os.getenv("RBAC_KEY_MAINTENANCE", "sf-maint-lab-key"): Principal("maint-01", "maintenance_tech"),
        os.getenv("RBAC_KEY_ENGINEER", "sf-eng-lab-key"): Principal("eng-01", "production_eng"),
        os.getenv("RBAC_KEY_MANAGER", "sf-mgr-lab-key"): Principal("manager-01", "plant_manager"),
        os.getenv("RBAC_KEY_ADMIN", "sf-admin-lab-key"): Principal("admin-01", "system_admin"),
    }


class AuditTrail:
    """Persistent PostgreSQL + in-memory ring buffer audit log."""

    def __init__(self, database_url: str, max_memory_entries: int = 200) -> None:
        self.database_url = database_url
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
        }
        self._memory.appendleft(entry)
        if psycopg is not None:
            try:
                with psycopg.connect(self.database_url, connect_timeout=2) as conn:
                    conn.execute(
                        """
                        INSERT INTO audit_logs (ts, actor, role, action, resource, outcome, detail)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (ts, actor, role, action, resource, outcome, detail),
                    )
                    conn.commit()
            except Exception:
                pass
        return entry

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        if psycopg is not None and dict_row is not None:
            try:
                with psycopg.connect(self.database_url, connect_timeout=2, row_factory=dict_row) as conn:
                    rows = conn.execute(
                        """
                        SELECT ts, actor, role, action, resource, outcome, detail
                        FROM audit_logs
                        ORDER BY ts DESC, id DESC
                        LIMIT %s
                        """,
                        (limit,),
                    ).fetchall()
                    if rows:
                        return [
                            {
                                **row,
                                "ts": row["ts"].isoformat() if hasattr(row["ts"], "isoformat") else str(row["ts"]),
                            }
                            for row in rows
                        ]
            except Exception:
                pass
        return list(self._memory)[:limit]


def resolve_principal(x_api_key: str | None) -> Principal | None:
    if not x_api_key:
        return None
    key_map = _load_api_keys()
    for candidate_key, principal in key_map.items():
        if hmac.compare_digest(x_api_key.strip(), candidate_key):
            return principal
    return None


def require_permission(permission: str, audit: AuditTrail):
    """FastAPI dependency enforcing RBAC permission and recording an audit trail entry."""

    def _dependency(
        request: Request,
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    ) -> Principal:
        resource = f"{request.method} {request.url.path}"
        principal = resolve_principal(x_api_key)
        if principal is None:
            audit.record(
                actor="anonymous",
                role="unauthenticated",
                action=permission,
                resource=resource,
                outcome="DENIED_UNAUTHENTICATED",
                detail="Missing or invalid X-API-Key",
            )
            raise HTTPException(
                status_code=401,
                detail="Authentication required: provide a valid X-API-Key header.",
            )
        if not principal.has_permission(permission):
            audit.record(
                actor=principal.actor,
                role=principal.role,
                action=permission,
                resource=resource,
                outcome="DENIED_FORBIDDEN",
                detail=f"Role '{principal.role}' lacks permission '{permission}'",
            )
            raise HTTPException(
                status_code=403,
                detail=f"RBAC violation: role '{principal.role}' is not permitted to perform '{permission}'.",
            )
        return principal

    return _dependency
