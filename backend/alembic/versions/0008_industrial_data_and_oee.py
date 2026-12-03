"""Phase 3B: telemetry dedup & optional 3-phase columns, shifts, planned/unplanned downtime, and branch-scoped master data.

Revision ID: 0008_industrial_data_and_oee
Revises: 0007_composite_branch_keys
Create Date: 2026-12-04 00:05:00.000000
"""
from __future__ import annotations

from alembic import op

revision = "0008_industrial_data_and_oee"
down_revision = "0007_composite_branch_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Telemetry data provenance + optional real 3-phase metering columns (NULL = not metered)
    op.execute("ALTER TABLE telemetry ADD COLUMN IF NOT EXISTS data_source TEXT NOT NULL DEFAULT 'stream'")
    op.execute("ALTER TABLE telemetry ADD COLUMN IF NOT EXISTS voltage_l1_v DOUBLE PRECISION NULL")
    op.execute("ALTER TABLE telemetry ADD COLUMN IF NOT EXISTS voltage_l2_v DOUBLE PRECISION NULL")
    op.execute("ALTER TABLE telemetry ADD COLUMN IF NOT EXISTS voltage_l3_v DOUBLE PRECISION NULL")
    op.execute("ALTER TABLE telemetry ADD COLUMN IF NOT EXISTS current_l1_a DOUBLE PRECISION NULL")
    op.execute("ALTER TABLE telemetry ADD COLUMN IF NOT EXISTS current_l2_a DOUBLE PRECISION NULL")
    op.execute("ALTER TABLE telemetry ADD COLUMN IF NOT EXISTS current_l3_a DOUBLE PRECISION NULL")
    op.execute("ALTER TABLE telemetry ADD COLUMN IF NOT EXISTS energy_kwh_total DOUBLE PRECISION NULL")

    # Remove any exact duplicate (factory_id, machine_id, ts) rows before adding unique dedup index
    op.execute("""
        DELETE FROM telemetry a
        USING telemetry b
        WHERE a.id > b.id
          AND a.factory_id = b.factory_id
          AND a.machine_id = b.machine_id
          AND a.ts = b.ts
    """)
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_telemetry_branch_machine_ts
        ON telemetry (factory_id, machine_id, ts)
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_telemetry_factory_machine_ts
        ON telemetry (factory_id, machine_id, ts DESC)
    """)

    # 2. Configurable Shifts table (per branch, no hardcoded plant schedules)
    op.execute("""
        CREATE TABLE IF NOT EXISTS shifts (
            id BIGSERIAL PRIMARY KEY,
            branch_id TEXT NOT NULL DEFAULT 'f1' REFERENCES branches(branch_id),
            shift_code TEXT NOT NULL,
            name_ar TEXT NOT NULL,
            name_en TEXT NOT NULL,
            start_time_local TIME NOT NULL,
            end_time_local TIME NOT NULL,
            planned_break_min DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (branch_id, shift_code)
        )
    """)
    op.execute("""
        INSERT INTO shifts (branch_id, shift_code, name_ar, name_en, start_time_local, end_time_local, planned_break_min, active)
        VALUES
            ('f1', 'SHIFT-1', 'الوردية الأولى (صباحية)', 'Shift 1 (Morning)', '08:00:00', '16:00:00', 30.0, TRUE),
            ('f1', 'SHIFT-2', 'الوردية الثانية (مسائية)', 'Shift 2 (Evening)', '16:00:00', '00:00:00', 30.0, TRUE),
            ('f1', 'SHIFT-3', 'الوردية الثالثة (ليلية)', 'Shift 3 (Night)', '00:00:00', '08:00:00', 30.0, TRUE)
        ON CONFLICT (branch_id, shift_code) DO NOTHING
    """)

    # 3. Downtime events: Planned vs Unplanned classification, work order link, and deduplication key
    op.execute("ALTER TABLE downtime_events ADD COLUMN IF NOT EXISTS downtime_type TEXT NOT NULL DEFAULT 'UNPLANNED'")
    op.execute("ALTER TABLE downtime_events ADD COLUMN IF NOT EXISTS work_order_code TEXT NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE downtime_events ADD COLUMN IF NOT EXISTS event_key TEXT NULL")
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_downtime_events_branch_key
        ON downtime_events (branch_id, event_key)
        WHERE event_key IS NOT NULL
    """)

    # 4. Branch-scoped composite PKs for industrial master data: machine_profiles, assets_registry, alarm_rules
    op.execute("ALTER TABLE machine_profiles ADD COLUMN IF NOT EXISTS branch_id TEXT NOT NULL DEFAULT 'f1'")
    op.execute("ALTER TABLE machine_profiles ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()")
    op.execute("ALTER TABLE machine_profiles DROP CONSTRAINT IF EXISTS machine_profiles_pkey")
    op.execute("ALTER TABLE machine_profiles ADD CONSTRAINT machine_profiles_pkey PRIMARY KEY (branch_id, machine_id)")

    op.execute("ALTER TABLE assets_registry ADD COLUMN IF NOT EXISTS branch_id TEXT NOT NULL DEFAULT 'f1'")
    op.execute("ALTER TABLE assets_registry ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()")
    op.execute("ALTER TABLE assets_registry DROP CONSTRAINT IF EXISTS assets_registry_pkey")
    op.execute("ALTER TABLE assets_registry ADD CONSTRAINT assets_registry_pkey PRIMARY KEY (branch_id, asset_code)")

    op.execute("ALTER TABLE alarm_rules ADD COLUMN IF NOT EXISTS branch_id TEXT NOT NULL DEFAULT 'f1'")
    op.execute("ALTER TABLE alarm_rules ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()")
    op.execute("ALTER TABLE alarm_rules DROP CONSTRAINT IF EXISTS alarm_rules_pkey")
    op.execute("ALTER TABLE alarm_rules ADD CONSTRAINT alarm_rules_pkey PRIMARY KEY (branch_id, rule_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_downtime_events_branch_key")
    op.execute("DROP TABLE IF EXISTS shifts")
    op.execute("DROP INDEX IF EXISTS ix_telemetry_factory_machine_ts")
    op.execute("DROP INDEX IF EXISTS uq_telemetry_branch_machine_ts")
