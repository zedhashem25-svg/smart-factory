"""Operational structured logging, Correlation ID propagation, and runtime health tracking (Phase 3C).

Design Guarantees:
- Structured JSON operational logs with automatic secret/credential redaction (never logs passwords,
  tokens, cookies, Authorization headers, or secrets).
- Correlation ID (`X-Correlation-ID`) propagated via ContextVar across HTTP requests and background events.
- Explicit service status taxonomy: `HEALTHY`, `DEGRADED`, `UNAVAILABLE`, `RECOVERING`.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")

_SECRET_KEY_RE = re.compile(r"(pass|pwd|secret|token|auth|cookie|key|credential)", re.IGNORECASE)

_logger = logging.getLogger("smartfactory.runtime")
if not _logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _logger.addHandler(_handler)
_logger.setLevel(logging.INFO)
_logger.propagate = False


def redact_sensitive(obj: Any) -> Any:
    """Recursively mask any field whose key looks like a credential, token, or secret."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if _SECRET_KEY_RE.search(str(k)):
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_sensitive(v)
        return out
    if isinstance(obj, list):
        return [redact_sensitive(i) for i in obj]
    return obj


def log_event(level: str, event: str, **fields: Any) -> None:
    """Emit a structured JSON operational log entry with correlation_id and automatic secret redaction."""
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "level": level.upper(),
        "event": event,
        "correlation_id": correlation_id_var.get("-"),
        **redact_sensitive(fields),
    }
    line = json.dumps(record, default=str, ensure_ascii=False)
    lvl = level.upper()
    if lvl == "ERROR":
        _logger.error(line)
    elif lvl == "WARNING":
        _logger.warning(line)
    else:
        _logger.info(line)


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Attach/propagate X-Correlation-ID on every HTTP request and log 5xx/operational failures."""

    async def dispatch(self, request: Request, call_next) -> Response:
        cid = request.headers.get("X-Correlation-ID", "").strip() or f"sf-{secrets.token_hex(6)}"
        token = correlation_id_var.set(cid)
        start = time.monotonic()
        try:
            response = await call_next(request)
            response.headers["X-Correlation-ID"] = cid
            if response.status_code >= 500:
                log_event(
                    "ERROR",
                    "http.server_error",
                    method=request.method,
                    path=request.url.path,
                    status_code=response.status_code,
                    duration_ms=round((time.monotonic() - start) * 1000.0, 1),
                )
            return response
        except Exception as exc:
            log_event(
                "ERROR",
                "http.unhandled_exception",
                method=request.method,
                path=request.url.path,
                error=type(exc).__name__,
                duration_ms=round((time.monotonic() - start) * 1000.0, 1),
            )
            raise
        finally:
            correlation_id_var.reset(token)


class RuntimeHealthTracker:
    """Tracks real service states (HEALTHY, DEGRADED, UNAVAILABLE, RECOVERING) and recovery transitions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = datetime.now(timezone.utc).isoformat()
        self._services: dict[str, dict[str, Any]] = {
            "backend": {"status": "HEALTHY", "last_ok_at": self.started_at, "last_error_at": None, "last_error": None, "recoveries": 0},
            "postgres": {"status": "UNAVAILABLE", "last_ok_at": None, "last_error_at": None, "last_error": None, "recoveries": 0},
            "mqtt": {"status": "UNAVAILABLE", "last_ok_at": None, "last_error_at": None, "last_error": None, "recoveries": 0, "last_rx_at": None, "disconnects": 0},
            "nodered": {"status": "UNAVAILABLE", "last_ok_at": None, "last_error_at": None, "last_error": None, "recoveries": 0},
            "edge_spool": {"status": "HEALTHY", "last_ok_at": self.started_at, "last_error_at": None, "last_error": None, "recoveries": 0},
        }
        self._last_nodered_probe_ts = 0.0

    def record_ok(self, service: str, **extra: Any) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            svc = self._services.setdefault(service, {"status": "UNAVAILABLE", "recoveries": 0})
            prev = svc.get("status")
            if prev in {"UNAVAILABLE", "DEGRADED", "RECOVERING"}:
                svc["recoveries"] = int(svc.get("recoveries", 0)) + 1
                log_event("INFO", f"{service}.recovered", previous_status=prev, **extra)
            svc["status"] = "HEALTHY"
            svc["last_ok_at"] = now_iso
            svc["last_error"] = None
            svc.update(extra)

    def record_state(self, service: str, status: str, error: str | None = None, **extra: Any) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        status_u = status.upper()
        with self._lock:
            svc = self._services.setdefault(service, {"status": "UNAVAILABLE", "recoveries": 0})
            prev = svc.get("status")
            svc["status"] = status_u
            if status_u == "HEALTHY":
                svc["last_ok_at"] = now_iso
                svc["last_error"] = None
            elif error:
                svc["last_error_at"] = now_iso
                svc["last_error"] = error
            svc.update(extra)
            if prev != status_u:
                log_event(
                    "WARNING" if status_u in {"DEGRADED", "RECOVERING"} else "ERROR" if status_u == "UNAVAILABLE" else "INFO",
                    f"{service}.state_changed",
                    previous_status=prev,
                    new_status=status_u,
                    error=error,
                    **extra,
                )

    def record_mqtt_rx(self, machine_id: str, branch_id: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            svc = self._services["mqtt"]
            svc["last_rx_at"] = now_iso
            svc["last_machine_id"] = machine_id
            svc["last_branch_id"] = branch_id

    def record_mqtt_disconnect(self, rc: int) -> None:
        with self._lock:
            svc = self._services["mqtt"]
            svc["disconnects"] = int(svc.get("disconnects", 0)) + 1
        self.record_state("mqtt", "RECOVERING", error=f"MQTT disconnected (rc={rc}); auto-reconnecting")

    def probe_nodered(self, *, force: bool = False) -> dict[str, Any]:
        """Lightweight cached HTTP reachability probe for Node-RED (never assumes Running == Ready)."""
        now_m = time.monotonic()
        if not force and (now_m - self._last_nodered_probe_ts) < 5.0:
            with self._lock:
                return dict(self._services["nodered"])
        self._last_nodered_probe_ts = now_m
        url = os.getenv("NODERED_HEALTH_URL", "http://nodered:1880/auth/login").strip()
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                code = int(getattr(resp, "status", 200))
                if code in {200, 401, 403}:
                    self.record_ok("nodered", http_status=code, auth_protected=(code in {200, 401, 403}))
                else:
                    self.record_state("nodered", "DEGRADED", error=f"Unexpected HTTP {code}")
        except urllib.error.HTTPError as he:
            if he.code in {401, 403}:
                # 401/403 proves Node-RED HTTP Admin API is alive AND authentication-protected!
                self.record_ok("nodered", http_status=he.code, auth_protected=True)
            else:
                self.record_state("nodered", "DEGRADED", error=f"HTTP {he.code}")
        except Exception as exc:
            self.record_state("nodered", "UNAVAILABLE", error=f"Unreachable: {type(exc).__name__}")
        with self._lock:
            return dict(self._services["nodered"])

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._services.items()}
