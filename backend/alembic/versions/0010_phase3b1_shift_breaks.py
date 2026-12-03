"""Phase 3B.1: explicit time-interval shift_breaks table and downtime interval integrity constraint.

Revision ID: 0010_phase3b1_shift_breaks
Revises: 0009_phase3b_closure_integrity
Create Date: 2026-12-04 00:55:00.000000
"""
from __future__ import annotations

from alembic import op

revision = "0010_phase3b1_shift_breaks"
down_revision = "0009_phase3b_closure_integrity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Explicit time-windowed shift breaks (supports multiple breaks per shift & overnight shifts)
    op.execute("""
        CREATE TABLE IF NOT EXISTS shift_breaks (
            id BIGSERIAL PRIMARY KEY,
            branch_id TEXT NOT NULL,
            shift_code TEXT NOT NULL,
            break_name TEXT NOT NULL DEFAULT 'Planned Break',
            start_time_local TIME NOT NULL,
            end_time_local TIME NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            FOREIGN KEY (branch_id, shift_code)
                REFERENCES shifts (branch_id, shift_code)
                ON DELETE CASCADE,
            UNIQUE (branch_id, shift_code, start_time_local, end_time_local)
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_shift_breaks_branch_shift
        ON shift_breaks (branch_id, shift_code)
    """)

    # Seed explicit break intervals for default f1 shifts only if they exist and have no breaks yet
    op.execute("""
        INSERT INTO shift_breaks (branch_id, shift_code, break_name, start_time_local, end_time_local)
        SELECT s.branch_id, s.shift_code, v.break_name, v.start_t::TIME, v.end_t::TIME
        FROM shifts s
        JOIN (VALUES
            ('f1', 'SHIFT-1', 'Mid-Shift Break', '12:00:00', '12:30:00'),
            ('f1', 'SHIFT-2', 'Mid-Shift Break', '20:00:00', '20:30:00'),
            ('f1', 'SHIFT-3', 'Mid-Shift Break', '04:00:00', '04:30:00')
        ) AS v(branch_id, shift_code, break_name, start_t, end_t)
          ON s.branch_id = v.branch_id AND s.shift_code = v.shift_code
        ON CONFLICT (branch_id, shift_code, start_time_local, end_time_local) DO NOTHING
    """)

    # 2. Enforce chronological validity on downtime_events (ended_at > started_at when both set)
    # First normalize any legacy corrupted row non-destructively (swap or repair only if invalid)
    op.execute("""
        UPDATE downtime_events
        SET ended_at = started_at + (GREATEST(duration_min, 1.0) * INTERVAL '1 minute')
        WHERE started_at IS NOT NULL AND ended_at IS NOT NULL AND ended_at <= started_at
    """)
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = 'chk_downtime_events_valid_interval'
            ) THEN
                ALTER TABLE downtime_events
                ADD CONSTRAINT chk_downtime_events_valid_interval
                CHECK (started_at IS NULL OR ended_at IS NULL OR ended_at > started_at);
            END IF;
        END $$;
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE downtime_events DROP CONSTRAINT IF EXISTS chk_downtime_events_valid_interval")
    op.execute("DROP INDEX IF EXISTS ix_shift_breaks_branch_shift")
    op.execute("DROP TABLE IF EXISTS shift_breaks")
