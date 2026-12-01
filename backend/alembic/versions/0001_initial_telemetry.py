"""Initial telemetry schema and indexes

Revision ID: 0001_initial_telemetry
Revises:
Create Date: 2026-11-27 18:00:00.000000
"""
from __future__ import annotations

from alembic import op

revision = "0001_initial_telemetry"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS telemetry (
            id BIGSERIAL PRIMARY KEY,
            ts TIMESTAMPTZ NOT NULL,
            factory_id TEXT NOT NULL,
            line_id TEXT NOT NULL,
            machine_id TEXT NOT NULL,
            state_desc TEXT NOT NULL,
            status SMALLINT NOT NULL,
            total_count BIGINT NOT NULL,
            good_count BIGINT NOT NULL,
            reject_count BIGINT NOT NULL,
            cycle_time_ms DOUBLE PRECISION NOT NULL,
            power_kw DOUBLE PRECISION NOT NULL,
            current_a DOUBLE PRECISION NOT NULL,
            voltage_v DOUBLE PRECISION NOT NULL,
            pf DOUBLE PRECISION NOT NULL,
            temp_c DOUBLE PRECISION NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_telemetry_machine_ts
        ON telemetry (machine_id, ts DESC, id DESC)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_telemetry_ts
        ON telemetry (ts DESC)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_telemetry_ts")
    op.execute("DROP INDEX IF EXISTS ix_telemetry_machine_ts")
    op.execute("DROP TABLE IF EXISTS telemetry")
