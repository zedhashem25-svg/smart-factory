"""Phase 3B.3: Complete 20-key telemetry archive evidence validation & evidence-based downtime classification.

Revision ID: 0012_phase3b3_evidence_class
Revises: 0011_phase3b2_hist_integrity
Create Date: 2026-12-04 01:18:00.000000

Forward-Only Guarantees (for databases already at 0011):
1. Telemetry Archive Complete 20-Key Evidence Check:
   - Requires ALL 20 Telemetry measurement & provenance keys to exist in `payload_json`
     before declaring either `EXACT_DUPLICATE` or `PAYLOAD_CONFLICT`.
   - Any archive row missing ANY of the 20 keys (even optional 3-phase or energy_kwh_total keys)
     is reclassified to `UNVERIFIABLE` with `missing_keys` logged in
     `telemetry_dedup_reclassification_audit` (`migration_ref = '0012_phase3b3_evidence_class'`).
   - Preserves ALL prior `0011` audit rows, original `telemetry` rows, and `payload_json` untouched.
   - 100% idempotent via `UNIQUE (archive_id, migration_ref)`.
2. Evidence-Based Downtime Classification:
   - Never classifies a downtime row as mutated based on an unproven `ended_at > ts + 1s` heuristic.
   - If a database previously ran an older `0011` that recorded `UNRECOVERABLE_PRIOR_MUTATION` via
     that heuristic, appends a superseding audit row (`HEURISTIC_SUPERSEDED_UNPROVEN`) while
     retaining the original `0011` audit entry intact for full auditability.
"""
from __future__ import annotations

from alembic import op

revision = "0012_phase3b3_evidence_class"
down_revision = "0011_phase3b2_hist_integrity"
branch_labels = None
depends_on = None

ALL_20_KEYS_SQL = """ARRAY[
    'line_id', 'state_desc', 'status', 'total_count', 'good_count',
    'reject_count', 'cycle_time_ms', 'power_kw', 'current_a',
    'voltage_v', 'pf', 'temp_c', 'data_source',
    'voltage_l1_v', 'voltage_l2_v', 'voltage_l3_v',
    'current_l1_a', 'current_l2_a', 'current_l3_a', 'energy_kwh_total'
]"""


def upgrade() -> None:
    # Ensure dedicated `missing_keys` column exists for fresh upgrades (separated from `diff_fields`)
    op.execute("""
        ALTER TABLE telemetry_dedup_reclassification_audit
        ADD COLUMN IF NOT EXISTS missing_keys TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[]
    """)

    # 1. Re-evaluate any archive row currently labeled EXACT_DUPLICATE or PAYLOAD_CONFLICT
    #    whose archived JSON payload is missing ANY of the 20 required evidence keys (or missing primary row) -> UNVERIFIABLE.
    op.execute(f"""
        WITH candidates AS (
            SELECT
                a.archive_id,
                a.factory_id,
                a.machine_id,
                a.ts,
                a.conflict_type AS prev_type,
                a.payload_json,
                t.id AS primary_id,
                ARRAY(
                    SELECT k FROM unnest({ALL_20_KEYS_SQL}) AS k
                    WHERE NOT (a.payload_json ? k)
                ) AS missing_keys
            FROM telemetry_dedup_archive a
            LEFT JOIN telemetry t
              ON t.factory_id = a.factory_id
             AND t.machine_id = a.machine_id
             AND t.ts = a.ts
            WHERE a.conflict_type IN ('EXACT_DUPLICATE', 'PAYLOAD_CONFLICT')
        ),
        unverifiable AS (
            SELECT
                archive_id, factory_id, machine_id, ts, prev_type, missing_keys,
                CASE
                    WHEN primary_id IS NULL THEN 'PRIMARY_ROW_MISSING'
                    ELSE 'INCOMPLETE_ARCHIVE_PAYLOAD_20_KEYS'
                END AS reason
            FROM candidates
            WHERE primary_id IS NULL
               OR cardinality(missing_keys) > 0
        ),
        logged AS (
            INSERT INTO telemetry_dedup_reclassification_audit (
                archive_id, factory_id, machine_id, ts,
                previous_conflict_type, new_conflict_type, diff_fields, missing_keys, reason, migration_ref
            )
            SELECT
                archive_id, factory_id, machine_id, ts,
                prev_type, 'UNVERIFIABLE', ARRAY[]::TEXT[], missing_keys, reason, '0012_phase3b3_evidence_class'
            FROM unverifiable
            ON CONFLICT (archive_id, migration_ref) DO NOTHING
            RETURNING archive_id
        )
        UPDATE telemetry_dedup_archive a
        SET conflict_type = 'UNVERIFIABLE'
        FROM logged l
        WHERE a.archive_id = l.archive_id
    """)

    # 2. Supersede any prior heuristic-only UNRECOVERABLE_PRIOR_MUTATION entries from pre-3B.3 migration 0011
    #    without deleting the prior audit row (full append-only audit trail preserved).
    op.execute("""
        INSERT INTO downtime_integrity_audit (
            downtime_event_id, branch_id,
            original_started_at, original_ended_at, original_duration_min,
            corrected_started_at, corrected_ended_at, corrected_duration_min,
            integrity_status, reason, migration_ref
        )
        SELECT
            a.downtime_event_id, a.branch_id,
            a.original_started_at, a.original_ended_at, a.original_duration_min,
            a.corrected_started_at, a.corrected_ended_at, a.corrected_duration_min,
            'HEURISTIC_SUPERSEDED_UNPROVEN',
            'Prior 0011 classification relied on ended_at > ts + 1s heuristic which is not proof of mutation; superseded without erasing prior audit record.',
            '0012_phase3b3_evidence_class'
        FROM downtime_integrity_audit a
        WHERE a.migration_ref = '0011_phase3b2_historical_integrity'
          AND a.integrity_status = 'UNRECOVERABLE_PRIOR_MUTATION'
        ON CONFLICT (downtime_event_id, migration_ref) DO NOTHING
    """)


def downgrade() -> None:
    """Append-only evidence-preserving downgrade policy (Phase 3B.3 Closure).

    NEVER deletes rows from `telemetry_dedup_reclassification_audit` or `downtime_integrity_audit`
    (preserving `HEURISTIC_SUPERSEDED_UNPROVEN` and all prior reclassification evidence), and
    NEVER reverts proven archive classifications into an inconsistent state.
    Re-upgrading to 0012 is 100% idempotent.
    """
    pass
