"""Phase 3B.3 Final Closure: Separate `missing_keys` from `diff_fields` and enforce append-only audit evidence.

Revision ID: 0013_phase3b3_audit_evidence
Revises: 0012_phase3b3_evidence_class
Create Date: 2026-12-04 01:30:00.000000

Forward-Only Guarantees (for databases already at 0012):
1. Adds dedicated `missing_keys TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[]` column to
   `telemetry_dedup_reclassification_audit`, semantically and structurally separating
   absent evidence (`missing_keys`) from actual value conflicts (`diff_fields`).
2. Migrates any pre-existing `UNVERIFIABLE` audit rows that stored missing keys in `diff_fields`
   into `missing_keys` (resetting `diff_fields = ARRAY[]::TEXT[]`) without losing any evidence.
3. Backfills `missing_keys` on any historical `UNVERIFIABLE` audit rows whose `payload_json`
   lacked one or more of the 20 Telemetry keys, without altering `telemetry` or `payload_json`.
4. Enforces `chk_reclass_audit_semantic_separation` at PostgreSQL level so `UNVERIFIABLE` rows
   can NEVER store missing keys inside `diff_fields`.
5. Downgrade Policy (Evidence Preservation):
   `downgrade()` drops ONLY the CHECK constraint while preserving `missing_keys` and ALL
   historical audit records intact (never silently deleting audit evidence).
"""
from __future__ import annotations

from alembic import op

revision = "0013_phase3b3_audit_evidence"
down_revision = "0012_phase3b3_evidence_class"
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
    # 1. Add dedicated `missing_keys` column (idempotent)
    op.execute("""
        ALTER TABLE telemetry_dedup_reclassification_audit
        ADD COLUMN IF NOT EXISTS missing_keys TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[]
    """)

    # 2. Migrate any historical UNVERIFIABLE audit rows where prior 0012 placed missing keys into `diff_fields`
    op.execute("""
        UPDATE telemetry_dedup_reclassification_audit
        SET missing_keys = diff_fields,
            diff_fields = ARRAY[]::TEXT[]
        WHERE new_conflict_type = 'UNVERIFIABLE'
          AND cardinality(diff_fields) > 0
          AND cardinality(missing_keys) = 0
    """)

    # 3. Backfill `missing_keys` for any historical UNVERIFIABLE audit rows whose `payload_json` lacks keys
    #    (never modifies telemetry or payload_json!)
    op.execute(f"""
        UPDATE telemetry_dedup_reclassification_audit r
        SET missing_keys = ARRAY(
            SELECT k FROM unnest({ALL_20_KEYS_SQL}) AS k
            WHERE NOT (a.payload_json ? k)
        )
        FROM telemetry_dedup_archive a
        WHERE r.archive_id = a.archive_id
          AND r.new_conflict_type = 'UNVERIFIABLE'
          AND cardinality(r.missing_keys) = 0
          AND NOT (a.payload_json ?& {ALL_20_KEYS_SQL})
    """)

    # 4. Enforce DB-level semantic separation: UNVERIFIABLE rows must NEVER store entries in `diff_fields`
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = 'chk_reclass_audit_semantic_separation'
            ) THEN
                ALTER TABLE telemetry_dedup_reclassification_audit
                ADD CONSTRAINT chk_reclass_audit_semantic_separation
                CHECK (
                    NOT (new_conflict_type = 'UNVERIFIABLE' AND cardinality(diff_fields) > 0)
                );
            END IF;
        END $$;
    """)


def downgrade() -> None:
    """Evidence-preserving downgrade: drops only the CHECK constraint while retaining `missing_keys` and all audit rows."""
    op.execute(
        "ALTER TABLE telemetry_dedup_reclassification_audit DROP CONSTRAINT IF EXISTS chk_reclass_audit_semantic_separation"
    )
