"""Phase 3B Closure: telemetry dedup archive table, branch timezone_name, and exact downtime start/end timestamps.

Revision ID: 0009_phase3b_closure_integrity
Revises: 0008_industrial_data_and_oee
Create Date: 2026-12-04 00:25:00.000000
"""
from __future__ import annotations

from alembic import op

revision = "0009_phase3b_closure_integrity"
down_revision = "0008_industrial_data_and_oee"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Ensure auditable telemetry_dedup_archive exists on databases already migrated to 0008
    op.execute("""
        CREATE TABLE IF NOT EXISTS telemetry_dedup_archive (
            archive_id BIGSERIAL PRIMARY KEY,
            original_id BIGINT NULL,
            factory_id TEXT NOT NULL,
            machine_id TEXT NOT NULL,
            ts TIMESTAMPTZ NOT NULL,
            conflict_type TEXT NOT NULL,
            migration_ref TEXT NOT NULL DEFAULT 'runtime_ingest',
            payload_json JSONB NOT NULL,
            archived_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_telemetry_dedup_archive_branch_ts
        ON telemetry_dedup_archive (factory_id, machine_id, ts DESC)
    """)

    # 2. Per-branch IANA timezone for accurate local shift resolution -> UTC
    op.execute("ALTER TABLE branches ADD COLUMN IF NOT EXISTS timezone_name TEXT NOT NULL DEFAULT 'UTC'")
    op.execute("UPDATE branches SET timezone_name = 'Africa/Cairo' WHERE branch_id = 'f1' AND timezone_name = 'UTC'")

    # 3. Exact interval timestamps on downtime_events (non-destructive backfill from ts & duration_min)
    op.execute("ALTER TABLE downtime_events ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ NULL")
    op.execute("ALTER TABLE downtime_events ADD COLUMN IF NOT EXISTS ended_at TIMESTAMPTZ NULL")
    op.execute("""
        UPDATE downtime_events
        SET ended_at = COALESCE(ended_at, ts),
            started_at = COALESCE(started_at, ts - (GREATEST(duration_min, 0.0) * INTERVAL '1 minute'))
        WHERE started_at IS NULL OR ended_at IS NULL
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_downtime_events_branch_window
        ON downtime_events (branch_id, machine_id, started_at, ended_at)
    """)


def downgrade() -> None:
    """Cleanly reverses 0009 additions while preserving telemetry_dedup_archive evidence."""
    op.execute("DROP INDEX IF EXISTS ix_downtime_events_branch_window")
    op.execute("ALTER TABLE downtime_events DROP COLUMN IF EXISTS ended_at")
    op.execute("ALTER TABLE downtime_events DROP COLUMN IF EXISTS started_at")
    op.execute("ALTER TABLE branches DROP COLUMN IF EXISTS timezone_name")
