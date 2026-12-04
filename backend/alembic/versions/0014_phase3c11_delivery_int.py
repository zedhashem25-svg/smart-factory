"""Phase 3C.1.1: Idempotent conflict_key on telemetry_dedup_archive and durable gateway_events table.

Revision ID: 0014_phase3c11_delivery_int
Revises: 0013_phase3b3_audit_evidence
Create Date: 2026-12-04 03:05:00.000000

Guarantees:
1. Adds `conflict_key TEXT NULL` and partial unique index `uq_telemetry_dedup_archive_conflict_key`
   on `(factory_id, conflict_key) WHERE conflict_key IS NOT NULL` so spool-to-PostgreSQL conflict
   archival is strictly idempotent even if Backend crashes after PostgreSQL commit and before
   SQLite deletion.
2. Creates `gateway_events` table with `UNIQUE (branch_id, event_key)` for durable, deduplicated
   storage of `GATEWAY_LWT` disconnect/recovery events before MQTT PUBACK is sent.
"""
from __future__ import annotations

from alembic import op

revision = "0014_phase3c11_delivery_int"
down_revision = "0013_phase3b3_audit_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Idempotent conflict_key on telemetry_dedup_archive (DB-level deduplication for conflict flushes)
    op.execute("ALTER TABLE telemetry_dedup_archive ADD COLUMN IF NOT EXISTS conflict_key TEXT NULL")
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_telemetry_dedup_archive_conflict_key
        ON telemetry_dedup_archive (factory_id, conflict_key)
        WHERE conflict_key IS NOT NULL
    """)

    # 2. Durable Gateway LWT / connectivity events table (branch-scoped & idempotent)
    op.execute("""
        CREATE TABLE IF NOT EXISTS gateway_events (
            id BIGSERIAL PRIMARY KEY,
            branch_id TEXT NOT NULL,
            gateway_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            event_ts TIMESTAMPTZ NOT NULL,
            event_key TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'mqtt',
            payload_json JSONB NOT NULL,
            recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (branch_id, event_key)
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_gateway_events_branch_ts
        ON gateway_events (branch_id, event_ts DESC)
    """)


def downgrade() -> None:
    """Preserves historical audit/gateway tables; drops only the optional index if empty."""
    op.execute("DROP INDEX IF EXISTS ix_gateway_events_branch_ts")
    op.execute("DROP INDEX IF EXISTS uq_telemetry_dedup_archive_conflict_key")
