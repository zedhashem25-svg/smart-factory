"""Crash-Safe SQLite Store-and-Forward Edge Spool (Phase 3C).

Design Guarantees:
1. Durable WAL mode (`PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL`) so unsent industrial
   readings survive process crashes, power loss, and container restarts.
2. Idempotent deduplication inside the spool via `UNIQUE (target, dedup_key)` where
   `dedup_key = "{factory_id}|{machine_id}|{ts_iso}"` — prevents duplicate queuing.
3. Explicit Capacity Management (`PRESERVE_UNSENT_REJECT_NEW`):
   When `pending >= max_rows`, NEVER silently deletes unsent industrial readings!
   Rejects new writes with explicit `SPOOL_CAPACITY_EXCEEDED` warning and increments
   `capacity_rejects` so operators are alerted while already-buffered data stays intact.
4. Dead-Letter Preservation (`retry_spool_dead_letter`):
   Corrupt/unparseable payloads are moved to dead-letter rather than silently dropped.
5. Chronological Flush (`ORDER BY event_ts ASC, id ASC`) + full observability:
   Tracks `oldest_pending_age_sec`, `capacity_pct`, `last_flush_at`, `last_flush_delivered`,
   and `last_flush_error`.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.runtime_obs import log_event


class SpoolBuffer:
    """Durable SQLite store-and-forward queue with dedup, capacity guard, and dead-lettering."""

    def __init__(self, db_path: str, *, max_rows: int | None = None) -> None:
        self.db_path = db_path
        self.max_rows = max(int(max_rows if max_rows is not None else os.getenv("SPOOL_MAX_ROWS", "50000")), 10)
        self._lock = threading.Lock()
        self._ready = False
        self._capacity_rejects = 0
        self._last_flush_at: str | None = None
        self._last_flush_delivered: int = 0
        self._last_flush_error: str | None = None

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def init(self) -> None:
        try:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self._connect() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS retry_spool (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        target TEXT NOT NULL,
                        dedup_key TEXT NULL,
                        event_ts TEXT NULL,
                        payload TEXT NOT NULL,
                        retry_count INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    )
                """)
                # Backwards-compatible migration for existing SQLite spool DBs from Phase 1-3B
                cols = {row[1] for row in conn.execute("PRAGMA table_info(retry_spool)").fetchall()}
                if "dedup_key" not in cols:
                    conn.execute("ALTER TABLE retry_spool ADD COLUMN dedup_key TEXT NULL")
                if "event_ts" not in cols:
                    conn.execute("ALTER TABLE retry_spool ADD COLUMN event_ts TEXT NULL")
                if "retry_count" not in cols:
                    conn.execute("ALTER TABLE retry_spool ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
                conn.execute("""
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_retry_spool_target_dedup
                    ON retry_spool (target, dedup_key)
                    WHERE dedup_key IS NOT NULL
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS retry_spool_dead_letter (
                        dl_id INTEGER PRIMARY KEY AUTOINCREMENT,
                        target TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        error_reason TEXT NOT NULL,
                        moved_at TEXT NOT NULL
                    )
                """)
                conn.commit()
            self._ready = True
        except Exception as exc:
            self._ready = False
            log_event("ERROR", "spool.init_failed", db_path=self.db_path, error=type(exc).__name__)

    def enqueue(self, target: str, item: Any) -> dict[str, Any]:
        """Enqueue a telemetry reading durably. Returns status dict (accepted/deduplicated/capacity_exceeded)."""
        if not self._ready:
            self.init()
        if not self._ready:
            return {"accepted": False, "reason": "SPOOL_NOT_READY"}

        dumped = item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item)
        event_ts = str(dumped.get("ts") or datetime.now(timezone.utc).isoformat())
        factory_id = str(dumped.get("factory_id") or "f1")
        machine_id = str(dumped.get("machine_id") or "unknown")
        dedup_key = f"{factory_id}|{machine_id}|{event_ts}"
        payload = json.dumps(dumped)
        now = datetime.now(timezone.utc).isoformat()

        try:
            with self._lock, self._connect() as conn:
                # Check if already queued (idempotent dedup check before capacity gate)
                exists = conn.execute(
                    "SELECT 1 FROM retry_spool WHERE target = ? AND dedup_key = ?",
                    (target, dedup_key),
                ).fetchone()
                if exists:
                    return {"accepted": True, "deduplicated": True}

                current_total = int(conn.execute("SELECT COUNT(*) FROM retry_spool").fetchone()[0])
                if current_total >= self.max_rows:
                    self._capacity_rejects += 1
                    log_event(
                        "WARNING",
                        "spool.capacity_exceeded",
                        target=target,
                        pending=current_total,
                        max_rows=self.max_rows,
                        policy="PRESERVE_UNSENT_REJECT_NEW",
                        machine_id=machine_id,
                        branch_id=factory_id,
                    )
                    return {"accepted": False, "reason": "SPOOL_CAPACITY_EXCEEDED", "pending": current_total}

                conn.execute(
                    """
                    INSERT OR IGNORE INTO retry_spool (target, dedup_key, event_ts, payload, retry_count, created_at)
                    VALUES (?, ?, ?, ?, 0, ?)
                    """,
                    (target, dedup_key, event_ts, payload, now),
                )
                conn.commit()
            return {"accepted": True, "deduplicated": False}
        except Exception as exc:
            log_event("ERROR", "spool.enqueue_failed", target=target, error=type(exc).__name__)
            return {"accepted": False, "reason": type(exc).__name__}

    def count(self) -> dict[str, int]:
        if not self._ready:
            return {"postgres": 0, "victoriametrics": 0, "total": 0}
        try:
            with self._lock, self._connect() as conn:
                rows = conn.execute("SELECT target, COUNT(*) FROM retry_spool GROUP BY target").fetchall()
            by_target = {str(target): int(cnt) for target, cnt in rows}
            pg = by_target.get("postgres", 0)
            vm = by_target.get("victoriametrics", 0)
            return {"postgres": pg, "victoriametrics": vm, "total": pg + vm}
        except Exception:
            return {"postgres": 0, "victoriametrics": 0, "total": 0}

    def fetch_batch(self, limit: int = 100) -> list[tuple[int, str, str]]:
        if not self._ready:
            return []
        try:
            with self._lock, self._connect() as conn:
                return conn.execute(
                    """
                    SELECT id, target, payload
                    FROM retry_spool
                    ORDER BY COALESCE(event_ts, created_at) ASC, id ASC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        except Exception:
            return []

    def mark_retry_failed(self, row_id: int) -> None:
        if not self._ready:
            return
        try:
            with self._lock, self._connect() as conn:
                conn.execute("UPDATE retry_spool SET retry_count = retry_count + 1 WHERE id = ?", (row_id,))
                conn.commit()
        except Exception:
            return

    def move_to_dead_letter(self, row_id: int, target: str, payload: str, reason: str) -> None:
        if not self._ready:
            return
        now = datetime.now(timezone.utc).isoformat()
        try:
            with self._lock, self._connect() as conn:
                conn.execute(
                    "INSERT INTO retry_spool_dead_letter (target, payload, error_reason, moved_at) VALUES (?, ?, ?, ?)",
                    (target, payload, reason[:250], now),
                )
                conn.execute("DELETE FROM retry_spool WHERE id = ?", (row_id,))
                conn.commit()
            log_event("WARNING", "spool.dead_lettered", row_id=row_id, target=target, reason=reason[:120])
        except Exception:
            return

    def delete_ids(self, ids: list[int]) -> None:
        if not ids or not self._ready:
            return
        placeholders = ",".join("?" for _ in ids)
        try:
            with self._lock, self._connect() as conn:
                conn.execute(f"DELETE FROM retry_spool WHERE id IN ({placeholders})", ids)
                conn.commit()
        except Exception:
            return

    def record_flush_result(self, delivered: int, error: str | None = None) -> None:
        self._last_flush_at = datetime.now(timezone.utc).isoformat()
        self._last_flush_delivered = delivered
        self._last_flush_error = error

    def stats(self) -> dict[str, Any]:
        counts = self.count()
        total = counts["total"]
        oldest_created: str | None = None
        oldest_age_sec: float | None = None
        dead_letter_count = 0
        if self._ready:
            try:
                with self._lock, self._connect() as conn:
                    row = conn.execute("SELECT MIN(created_at) FROM retry_spool").fetchone()
                    if row and row[0]:
                        oldest_created = str(row[0])
                        dt_old = datetime.fromisoformat(oldest_created.replace("Z", "+00:00"))
                        oldest_age_sec = round(max((datetime.now(timezone.utc) - dt_old).total_seconds(), 0.0), 1)
                    dl_row = conn.execute("SELECT COUNT(*) FROM retry_spool_dead_letter").fetchone()
                    dead_letter_count = int(dl_row[0]) if dl_row else 0
            except Exception:
                pass

        cap_pct = round(min((total / max(self.max_rows, 1)) * 100.0, 100.0), 1)
        if not self._ready or total >= self.max_rows:
            status = "UNAVAILABLE"
        elif total > 0 and self._last_flush_delivered > 0 and self._last_flush_error is None:
            status = "RECOVERING"
        elif total > 0 or dead_letter_count > 0 or self._capacity_rejects > 0:
            status = "DEGRADED"
        else:
            status = "HEALTHY"

        return {
            "status": status,
            "ready": self._ready,
            "postgres_pending": counts["postgres"],
            "victoriametrics_pending": counts["victoriametrics"],
            "total_pending": total,
            "dead_letter_count": dead_letter_count,
            "max_rows": self.max_rows,
            "capacity_pct": cap_pct,
            "capacity_policy": "PRESERVE_UNSENT_REJECT_NEW",
            "capacity_rejects": self._capacity_rejects,
            "oldest_pending_created_at": oldest_created,
            "oldest_pending_age_sec": oldest_age_sec,
            "last_flush_at": self._last_flush_at,
            "last_flush_delivered": self._last_flush_delivered,
            "last_flush_error": self._last_flush_error,
        }
