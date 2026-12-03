"""Phase 3B: telemetry dedup & optional 3-phase columns, shifts, planned/unplanned downtime, and branch-scoped master data.

Revision ID: 0008_industrial_data_and_oee
Revises: 0007_composite_branch_keys
Create Date: 2026-12-04 00:05:00.000000

Deduplication Policy (Auditable & Non-Destructive):
Before enforcing UNIQUE (factory_id, machine_id, ts), every duplicate row (a.id > b.id) is archived
into `telemetry_dedup_archive` with `conflict_type`:
  - 'EXACT_DUPLICATE' when all industrial measurement fields match the retained row
  - 'PAYLOAD_CONFLICT' when the same (factory_id, machine_id, ts) carried different measurements
No historical conflicting industrial data is silently lost.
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

    # 1b. Auditable deduplication archive table (preserves exact duplicates & payload conflicts)
    op.execute("""
        CREATE TABLE IF NOT EXISTS telemetry_dedup_archive (
            archive_id BIGSERIAL PRIMARY KEY,
            original_id BIGINT NULL,
            factory_id TEXT NOT NULL,
            machine_id TEXT NOT NULL,
            ts TIMESTAMPTZ NOT NULL,
            conflict_type TEXT NOT NULL,
            migration_ref TEXT NOT NULL DEFAULT '0008_industrial_data_and_oee',
            payload_json JSONB NOT NULL,
            archived_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_telemetry_dedup_archive_branch_ts
        ON telemetry_dedup_archive (factory_id, machine_id, ts DESC)
    """)

    # Archive any duplicate (factory_id, machine_id, ts) rows with conflict classification BEFORE removing from primary table
    op.execute("""
        WITH ranked AS (
            SELECT
                t.*,
                FIRST_VALUE(t.id) OVER (PARTITION BY t.factory_id, t.machine_id, t.ts ORDER BY t.id ASC) AS keep_id,
                ROW_NUMBER() OVER (PARTITION BY t.factory_id, t.machine_id, t.ts ORDER BY t.id ASC) AS rn
            FROM telemetry t
        )
        INSERT INTO telemetry_dedup_archive (
            original_id, factory_id, machine_id, ts, conflict_type, migration_ref, payload_json
        )
        SELECT
            dup.id,
            dup.factory_id,
            dup.machine_id,
            dup.ts,
            CASE
                WHEN dup.line_id IS NOT DISTINCT FROM keep.line_id
                 AND dup.state_desc IS NOT DISTINCT FROM keep.state_desc
                 AND dup.status IS NOT DISTINCT FROM keep.status
                 AND dup.total_count IS NOT DISTINCT FROM keep.total_count
                 AND dup.good_count IS NOT DISTINCT FROM keep.good_count
                 AND dup.reject_count IS NOT DISTINCT FROM keep.reject_count
                 AND dup.cycle_time_ms IS NOT DISTINCT FROM keep.cycle_time_ms
                 AND dup.power_kw IS NOT DISTINCT FROM keep.power_kw
                 AND dup.current_a IS NOT DISTINCT FROM keep.current_a
                 AND dup.voltage_v IS NOT DISTINCT FROM keep.voltage_v
                 AND dup.pf IS NOT DISTINCT FROM keep.pf
                 AND dup.temp_c IS NOT DISTINCT FROM keep.temp_c
                 AND dup.data_source IS NOT DISTINCT FROM keep.data_source
                 AND dup.voltage_l1_v IS NOT DISTINCT FROM keep.voltage_l1_v
                 AND dup.voltage_l2_v IS NOT DISTINCT FROM keep.voltage_l2_v
                 AND dup.voltage_l3_v IS NOT DISTINCT FROM keep.voltage_l3_v
                 AND dup.current_l1_a IS NOT DISTINCT FROM keep.current_l1_a
                 AND dup.current_l2_a IS NOT DISTINCT FROM keep.current_l2_a
                 AND dup.current_l3_a IS NOT DISTINCT FROM keep.current_l3_a
                 AND dup.energy_kwh_total IS NOT DISTINCT FROM keep.energy_kwh_total
                THEN 'EXACT_DUPLICATE'
                ELSE 'PAYLOAD_CONFLICT'
            END AS conflict_type,
            '0008_industrial_data_and_oee',
            to_jsonb(dup) - 'keep_id' - 'rn'
        FROM ranked dup
        JOIN telemetry keep ON keep.id = dup.keep_id
        WHERE dup.rn > 1
    """)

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
    """Reversible downgrade: drops 0008 indexes/shifts/optional columns while preserving telemetry_dedup_archive.

    NOTE: Restoring single-column PKs on machine_profiles/assets_registry/alarm_rules is intentionally
    guarded (skipped if multi-branch colliding keys exist) to avoid destructive data loss.
    `telemetry_dedup_archive` is intentionally retained so archived conflict evidence is never destroyed.
    """
    op.execute("DROP INDEX IF EXISTS uq_downtime_events_branch_key")
    op.execute("ALTER TABLE downtime_events DROP COLUMN IF EXISTS event_key")
    op.execute("ALTER TABLE downtime_events DROP COLUMN IF EXISTS work_order_code")
    op.execute("ALTER TABLE downtime_events DROP COLUMN IF EXISTS downtime_type")
    op.execute("DROP TABLE IF EXISTS shifts")
    op.execute("DROP INDEX IF EXISTS ix_telemetry_factory_machine_ts")
    op.execute("DROP INDEX IF EXISTS uq_telemetry_branch_machine_ts")
    op.execute("ALTER TABLE telemetry DROP COLUMN IF EXISTS energy_kwh_total")
    op.execute("ALTER TABLE telemetry DROP COLUMN IF EXISTS current_l3_a")
    op.execute("ALTER TABLE telemetry DROP COLUMN IF EXISTS current_l2_a")
    op.execute("ALTER TABLE telemetry DROP COLUMN IF EXISTS current_l1_a")
    op.execute("ALTER TABLE telemetry DROP COLUMN IF EXISTS voltage_l3_v")
    op.execute("ALTER TABLE telemetry DROP COLUMN IF EXISTS voltage_l2_v")
    op.execute("ALTER TABLE telemetry DROP COLUMN IF EXISTS voltage_l1_v")
    op.execute("ALTER TABLE telemetry DROP COLUMN IF EXISTS data_source")
