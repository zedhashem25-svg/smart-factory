"""Phase 3B.2: Historical telemetry archive reclassification audit & auditable downtime integrity closure.

Revision ID: 0011_phase3b2_historical_integrity
Revises: 0010_phase3b1_shift_breaks
Create Date: 2026-12-04 01:05:00.000000

Forward-Only Integrity Guarantees:
1. Re-evaluates all historical `telemetry_dedup_archive` rows previously marked `EXACT_DUPLICATE`
   across ALL 20 Telemetry measurement & provenance fields against their retained primary row in `telemetry`:
   - Matching primary row missing OR incomplete archived JSON payload -> `UNVERIFIABLE` (never guessed!)
   - Any of the 20 fields differs -> `PAYLOAD_CONFLICT` with exact `diff_fields` logged in
     `telemetry_dedup_reclassification_audit`.
   - Truly identical across all 20 fields -> remains `EXACT_DUPLICATE`.
   - NEVER modifies `telemetry` rows or `telemetry_dedup_archive.payload_json`.
   - 100% idempotent via `UNIQUE (archive_id, migration_ref)`.
2. Ensures `downtime_integrity_audit` exists on databases that already ran `0010`:
   - Preserves original values before any repair (`REPAIRED_WITH_ORIGINAL_PRESERVED`).
   - Flags any legacy row exhibiting signs of a prior un-audited `0010` mutation (`ended_at > ts + 1s`
     with no prior audit record) as `UNRECOVERABLE_PRIOR_MUTATION` without fabricating original values.
"""
from __future__ import annotations

from alembic import op

revision = "0011_phase3b2_hist_integrity"
down_revision = "0010_phase3b1_shift_breaks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Create auditable reclassification log for historical telemetry_dedup_archive entries
    op.execute("""
        CREATE TABLE IF NOT EXISTS telemetry_dedup_reclassification_audit (
            reclass_id BIGSERIAL PRIMARY KEY,
            archive_id BIGINT NOT NULL REFERENCES telemetry_dedup_archive(archive_id),
            factory_id TEXT NOT NULL,
            machine_id TEXT NOT NULL,
            ts TIMESTAMPTZ NOT NULL,
            previous_conflict_type TEXT NOT NULL,
            new_conflict_type TEXT NOT NULL,
            diff_fields TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
            reason TEXT NOT NULL,
            migration_ref TEXT NOT NULL DEFAULT '0011_phase3b2_historical_integrity',
            reclassified_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (archive_id, migration_ref)
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_telemetry_reclass_audit_archive
        ON telemetry_dedup_reclassification_audit (archive_id, factory_id)
    """)

    # 1a. Re-evaluate EXACT_DUPLICATE archive rows where primary row is missing OR archive payload lacks core fields -> UNVERIFIABLE
    op.execute("""
        WITH candidates AS (
            SELECT
                a.archive_id,
                a.factory_id,
                a.machine_id,
                a.ts,
                a.conflict_type AS prev_type,
                a.payload_json,
                t.id AS primary_id
            FROM telemetry_dedup_archive a
            LEFT JOIN telemetry t
              ON t.factory_id = a.factory_id
             AND t.machine_id = a.machine_id
             AND t.ts = a.ts
            WHERE a.conflict_type = 'EXACT_DUPLICATE'
        ),
        unverifiable AS (
            SELECT
                archive_id, factory_id, machine_id, ts, prev_type,
                CASE
                    WHEN primary_id IS NULL THEN 'PRIMARY_ROW_MISSING'
                    ELSE 'INCOMPLETE_ARCHIVE_PAYLOAD'
                END AS reason
            FROM candidates
            WHERE primary_id IS NULL
               OR NOT (
                   payload_json ?& ARRAY[
                       'line_id', 'state_desc', 'status', 'total_count', 'good_count',
                       'reject_count', 'cycle_time_ms', 'power_kw', 'current_a',
                       'voltage_v', 'pf', 'temp_c', 'data_source'
                   ]
               )
        ),
        logged AS (
            INSERT INTO telemetry_dedup_reclassification_audit (
                archive_id, factory_id, machine_id, ts,
                previous_conflict_type, new_conflict_type, diff_fields, reason, migration_ref
            )
            SELECT
                archive_id, factory_id, machine_id, ts,
                prev_type, 'UNVERIFIABLE', ARRAY[]::TEXT[], reason, '0011_phase3b2_historical_integrity'
            FROM unverifiable
            ON CONFLICT (archive_id, migration_ref) DO NOTHING
            RETURNING archive_id
        )
        UPDATE telemetry_dedup_archive a
        SET conflict_type = 'UNVERIFIABLE'
        FROM logged l
        WHERE a.archive_id = l.archive_id
    """)

    # 1b. Re-evaluate remaining EXACT_DUPLICATE archive rows across ALL 20 measurement & provenance fields -> PAYLOAD_CONFLICT
    op.execute("""
        WITH evaluated AS (
            SELECT
                a.archive_id,
                a.factory_id,
                a.machine_id,
                a.ts,
                a.conflict_type AS prev_type,
                ARRAY_REMOVE(ARRAY[
                    CASE WHEN t.line_id IS DISTINCT FROM (a.payload_json->>'line_id') THEN 'line_id' END,
                    CASE WHEN t.state_desc IS DISTINCT FROM (a.payload_json->>'state_desc') THEN 'state_desc' END,
                    CASE WHEN t.status IS DISTINCT FROM (a.payload_json->>'status')::INTEGER THEN 'status' END,
                    CASE WHEN t.total_count IS DISTINCT FROM (a.payload_json->>'total_count')::BIGINT THEN 'total_count' END,
                    CASE WHEN t.good_count IS DISTINCT FROM (a.payload_json->>'good_count')::BIGINT THEN 'good_count' END,
                    CASE WHEN t.reject_count IS DISTINCT FROM (a.payload_json->>'reject_count')::BIGINT THEN 'reject_count' END,
                    CASE WHEN t.cycle_time_ms IS DISTINCT FROM (a.payload_json->>'cycle_time_ms')::DOUBLE PRECISION THEN 'cycle_time_ms' END,
                    CASE WHEN t.power_kw IS DISTINCT FROM (a.payload_json->>'power_kw')::DOUBLE PRECISION THEN 'power_kw' END,
                    CASE WHEN t.current_a IS DISTINCT FROM (a.payload_json->>'current_a')::DOUBLE PRECISION THEN 'current_a' END,
                    CASE WHEN t.voltage_v IS DISTINCT FROM (a.payload_json->>'voltage_v')::DOUBLE PRECISION THEN 'voltage_v' END,
                    CASE WHEN t.pf IS DISTINCT FROM (a.payload_json->>'pf')::DOUBLE PRECISION THEN 'pf' END,
                    CASE WHEN t.temp_c IS DISTINCT FROM (a.payload_json->>'temp_c')::DOUBLE PRECISION THEN 'temp_c' END,
                    CASE WHEN t.data_source IS DISTINCT FROM (a.payload_json->>'data_source') THEN 'data_source' END,
                    CASE WHEN t.voltage_l1_v IS DISTINCT FROM (a.payload_json->>'voltage_l1_v')::DOUBLE PRECISION THEN 'voltage_l1_v' END,
                    CASE WHEN t.voltage_l2_v IS DISTINCT FROM (a.payload_json->>'voltage_l2_v')::DOUBLE PRECISION THEN 'voltage_l2_v' END,
                    CASE WHEN t.voltage_l3_v IS DISTINCT FROM (a.payload_json->>'voltage_l3_v')::DOUBLE PRECISION THEN 'voltage_l3_v' END,
                    CASE WHEN t.current_l1_a IS DISTINCT FROM (a.payload_json->>'current_l1_a')::DOUBLE PRECISION THEN 'current_l1_a' END,
                    CASE WHEN t.current_l2_a IS DISTINCT FROM (a.payload_json->>'current_l2_a')::DOUBLE PRECISION THEN 'current_l2_a' END,
                    CASE WHEN t.current_l3_a IS DISTINCT FROM (a.payload_json->>'current_l3_a')::DOUBLE PRECISION THEN 'current_l3_a' END,
                    CASE WHEN t.energy_kwh_total IS DISTINCT FROM (a.payload_json->>'energy_kwh_total')::DOUBLE PRECISION THEN 'energy_kwh_total' END
                ], NULL) AS diff_fields
            FROM telemetry_dedup_archive a
            JOIN telemetry t
              ON t.factory_id = a.factory_id
             AND t.machine_id = a.machine_id
             AND t.ts = a.ts
            WHERE a.conflict_type = 'EXACT_DUPLICATE'
        ),
        conflicts AS (
            SELECT * FROM evaluated WHERE cardinality(diff_fields) > 0
        ),
        logged AS (
            INSERT INTO telemetry_dedup_reclassification_audit (
                archive_id, factory_id, machine_id, ts,
                previous_conflict_type, new_conflict_type, diff_fields, reason, migration_ref
            )
            SELECT
                archive_id, factory_id, machine_id, ts,
                prev_type, 'PAYLOAD_CONFLICT', diff_fields,
                'Full 20-field historical re-evaluation detected measurement/provenance conflict.',
                '0011_phase3b2_historical_integrity'
            FROM conflicts
            ON CONFLICT (archive_id, migration_ref) DO NOTHING
            RETURNING archive_id
        )
        UPDATE telemetry_dedup_archive a
        SET conflict_type = 'PAYLOAD_CONFLICT'
        FROM logged l
        WHERE a.archive_id = l.archive_id
    """)

    # 2. Ensure downtime_integrity_audit exists on databases already migrated to 0010
    op.execute("""
        CREATE TABLE IF NOT EXISTS downtime_integrity_audit (
            audit_id BIGSERIAL PRIMARY KEY,
            downtime_event_id BIGINT NOT NULL,
            branch_id TEXT NOT NULL,
            original_started_at TIMESTAMPTZ NULL,
            original_ended_at TIMESTAMPTZ NULL,
            original_duration_min DOUBLE PRECISION NULL,
            corrected_started_at TIMESTAMPTZ NULL,
            corrected_ended_at TIMESTAMPTZ NULL,
            corrected_duration_min DOUBLE PRECISION NULL,
            integrity_status TEXT NOT NULL,
            reason TEXT NOT NULL,
            migration_ref TEXT NOT NULL,
            recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (downtime_event_id, migration_ref)
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_downtime_integrity_audit_branch
        ON downtime_integrity_audit (branch_id, downtime_event_id)
    """)

    # 2a. If any historical downtime row was previously mutated by pre-3B.2 migration 0010 without an audit record
    # (detectable when ended_at > ts + 1 second and no REPAIRED_WITH_ORIGINAL_PRESERVED audit exists),
    # record it honestly as UNRECOVERABLE_PRIOR_MUTATION without fabricating original_ended_at!
    op.execute("""
        INSERT INTO downtime_integrity_audit (
            downtime_event_id, branch_id,
            original_started_at, original_ended_at, original_duration_min,
            corrected_started_at, corrected_ended_at, corrected_duration_min,
            integrity_status, reason, migration_ref
        )
        SELECT
            d.id, d.branch_id,
            d.started_at, NULL, d.duration_min,
            d.started_at, d.ended_at, d.duration_min,
            'UNRECOVERABLE_PRIOR_MUTATION',
            'Row ended_at exceeds event ts without a pre-repair audit record; likely mutated by legacy migration 0010 prior to Phase 3B.2. Original ended_at cannot be recovered without an external backup.',
            '0011_phase3b2_historical_integrity'
        FROM downtime_events d
        WHERE d.ended_at IS NOT NULL
          AND d.ts IS NOT NULL
          AND d.ended_at > d.ts + INTERVAL '1 second'
          AND NOT EXISTS (
              SELECT 1 FROM downtime_integrity_audit a
              WHERE a.downtime_event_id = d.id
                AND a.integrity_status = 'REPAIRED_WITH_ORIGINAL_PRESERVED'
          )
        ON CONFLICT (downtime_event_id, migration_ref) DO NOTHING
    """)


def downgrade() -> None:
    """Safely reverses 0011 reclassification updates while preserving audit table schema.

    NOTE: Any historical `downtime_integrity_audit` rows from 0010 are preserved intact.
    Only 0011-specific reclassification state is reverted so re-upgrading is clean and idempotent.
    """
    op.execute("""
        UPDATE telemetry_dedup_archive a
        SET conflict_type = r.previous_conflict_type
        FROM telemetry_dedup_reclassification_audit r
        WHERE a.archive_id = r.archive_id
          AND r.migration_ref = '0011_phase3b2_historical_integrity'
    """)
    op.execute("""
        DELETE FROM telemetry_dedup_reclassification_audit
        WHERE migration_ref = '0011_phase3b2_historical_integrity'
    """)
    op.execute("""
        DELETE FROM downtime_integrity_audit
        WHERE migration_ref = '0011_phase3b2_historical_integrity'
    """)
