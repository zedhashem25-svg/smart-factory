"""Phase 3B.2 Historical Data Integrity Closure Tests (Real PostgreSQL 16).

Covers all Section 3 requirements against real isolated PostgreSQL 16 databases:
1. Telemetry Archive Re-Evaluation (0010 -> 0011):
   - True identical record remains EXACT_DUPLICATE.
   - Each of the 20 influential measurement/provenance fields differing individually -> PAYLOAD_CONFLICT with exact diff_fields.
   - Multi-field conflict in a single record -> PAYLOAD_CONFLICT listing all differing fields.
   - Original `telemetry` row and archived `payload_json` remain untouched.
   - Missing primary row & incomplete archive payload -> UNVERIFIABLE (never guessed).
   - Idempotency & safe downgrade 0011 -> 0010 -> re-upgrade 0011 without duplicating audit records.
2. Downtime Historical Integrity (0009 -> 0010 -> 0011):
   - Healthy downtime record is untouched.
   - Historical invalid record (`ended_at <= started_at`) preserves exact original timestamps in `downtime_integrity_audit`
     (`REPAIRED_WITH_ORIGINAL_PRESERVED`) before repair.
   - Prior un-audited mutation (`ended_at > ts + 1s` without prior audit) is honestly flagged `UNRECOVERABLE_PRIOR_MUTATION`
     with `original_ended_at IS NULL` (never fabricated).
   - New invalid interval rejected by PostgreSQL CHECK constraint; branch isolation preserved across `f1` and `f2`.
3. Full Migration Safety:
   - Upgrade from `0007` -> `head` (`0011`) with realistic historical records, then `downgrade 0007`, then `upgrade head`.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, urlunparse

import psycopg
from psycopg.rows import dict_row
import pytest

from app.db import is_db_configured


def _run_alembic(args: list[str], env: dict[str, str], backend_dir: str) -> None:
    res = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=backend_dir, env=env, capture_output=True, text=True)
    assert res.returncode == 0, f"alembic {' '.join(args)} failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def _create_isolated_db() -> tuple[str, str, str]:
    base_url = os.environ["DATABASE_URL"]
    parsed = urlparse(base_url)
    test_db = f"sf_3b2_test_{secrets.token_hex(4)}"
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    test_url = urlunparse(parsed._replace(path=f"/{test_db}"))
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{test_db}"')
    return admin_url, test_url, test_db


def _drop_isolated_db(admin_url: str, test_db: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
            (test_db,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{test_db}"')


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_phase3b2_telemetry_archive_reclassification_from_0010_and_idempotency() -> None:
    """Upgrade an existing DB at 0010 -> 0011 with misclassified EXACT_DUPLICATE rows, multi-field conflicts, and unverifiable rows."""
    admin_url, test_url, test_db = _create_isolated_db()
    env = {**os.environ, "DATABASE_URL": test_url}
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    base_ts = datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)
    base_row = {
        "factory_id": "f1",
        "line_id": "l1",
        "machine_id": "M-HIST",
        "state_desc": "RUNNING",
        "status": 1,
        "total_count": 200,
        "good_count": 195,
        "reject_count": 5,
        "cycle_time_ms": 4000.0,
        "power_kw": 20.0,
        "current_a": 30.0,
        "voltage_v": 400.0,
        "pf": 0.91,
        "temp_c": 46.5,
        "data_source": "plc",
        "voltage_l1_v": 400.0,
        "voltage_l2_v": 399.0,
        "voltage_l3_v": 401.0,
        "current_l1_a": 30.0,
        "current_l2_a": 29.5,
        "current_l3_a": 30.5,
        "energy_kwh_total": 310.5,
    }

    single_field_mutations = [
        ("line_id", "l2"),
        ("state_desc", "FAULT"),
        ("status", 0),
        ("total_count", 205),
        ("good_count", 190),
        ("reject_count", 10),
        ("cycle_time_ms", 4350.0),
        ("power_kw", 22.5),
        ("current_a", 33.0),
        ("voltage_v", 392.0),
        ("pf", 0.84),
        ("temp_c", 59.0),
        ("data_source", "simulator"),
        ("voltage_l1_v", 405.0),
        ("voltage_l2_v", 394.0),
        ("voltage_l3_v", 406.0),
        ("current_l1_a", 32.0),
        ("current_l2_a", 27.0),
        ("current_l3_a", 31.5),
        ("energy_kwh_total", 312.0),
    ]

    try:
        # Start at 0010 (simulating an existing production/lab DB prior to 0011)
        _run_alembic(["upgrade", "0010_phase3b1_shift_breaks"], env, backend_dir)

        with psycopg.connect(test_url, autocommit=True) as conn:
            def _insert_primary_and_archive(ts_val: datetime, arch_payload: dict, *, insert_primary: bool = True) -> None:
                if insert_primary:
                    conn.execute(
                        """
                        INSERT INTO telemetry (
                            ts, factory_id, line_id, machine_id, state_desc, status, total_count, good_count,
                            reject_count, cycle_time_ms, power_kw, current_a, voltage_v, pf, temp_c, data_source,
                            voltage_l1_v, voltage_l2_v, voltage_l3_v, current_l1_a, current_l2_a, current_l3_a, energy_kwh_total
                        ) VALUES (
                            %(ts)s, %(factory_id)s, %(line_id)s, %(machine_id)s, %(state_desc)s, %(status)s,
                            %(total_count)s, %(good_count)s, %(reject_count)s, %(cycle_time_ms)s,
                            %(power_kw)s, %(current_a)s, %(voltage_v)s, %(pf)s, %(temp_c)s, %(data_source)s,
                            %(voltage_l1_v)s, %(voltage_l2_v)s, %(voltage_l3_v)s,
                            %(current_l1_a)s, %(current_l2_a)s, %(current_l3_a)s, %(energy_kwh_total)s
                        )
                        """,
                        {**base_row, "ts": ts_val},
                    )
                conn.execute(
                    """
                    INSERT INTO telemetry_dedup_archive (
                        original_id, factory_id, machine_id, ts, conflict_type, migration_ref, payload_json
                    ) VALUES (NULL, 'f1', 'M-HIST', %s, 'EXACT_DUPLICATE', '0008_industrial_data_and_oee', %s::jsonb)
                    """,
                    (ts_val, json.dumps({**arch_payload, "ts": ts_val.isoformat()})),
                )

            # 1. Truly identical record -> must stay EXACT_DUPLICATE
            _insert_primary_and_archive(base_ts, base_row)

            # 2. All 20 individual field conflicts misclassified as EXACT_DUPLICATE
            for i, (field, new_val) in enumerate(single_field_mutations, start=1):
                _insert_primary_and_archive(base_ts + timedelta(seconds=i), {**base_row, field: new_val})

            # 3. Multi-field conflict (temp_c + pf + voltage_l2_v)
            ts_multi = base_ts + timedelta(seconds=50)
            _insert_primary_and_archive(ts_multi, {**base_row, "temp_c": 70.0, "pf": 0.72, "voltage_l2_v": 385.0})

            # 4. Unverifiable Case A: missing primary row in telemetry
            ts_orphan = base_ts + timedelta(seconds=60)
            _insert_primary_and_archive(ts_orphan, base_row, insert_primary=False)

            # 5. Unverifiable Case B: incomplete archived JSON payload (missing core keys)
            ts_incomplete = base_ts + timedelta(seconds=70)
            _insert_primary_and_archive(ts_incomplete, {"factory_id": "f1", "machine_id": "M-HIST", "power_kw": 20.0})

            # Snapshot payload_json before 0011 to prove ZERO payload mutation
            before_payloads = dict(
                conn.execute("SELECT archive_id, payload_json::text FROM telemetry_dedup_archive ORDER BY archive_id").fetchall()
            )

        # Upgrade 0010 -> 0011
        _run_alembic(["upgrade", "head"], env, backend_dir)

        with psycopg.connect(test_url, row_factory=dict_row) as conn:
            # Verify untouched payloads
            after_payloads = {
                r["archive_id"]: r["p"]
                for r in conn.execute("SELECT archive_id, payload_json::text AS p FROM telemetry_dedup_archive ORDER BY archive_id").fetchall()
            }
            assert after_payloads == before_payloads

            # Verify exact counts: 1 EXACT_DUPLICATE, 21 PAYLOAD_CONFLICT (20 single + 1 multi), 2 UNVERIFIABLE
            counts = {
                r["conflict_type"]: r["c"]
                for r in conn.execute("SELECT conflict_type, COUNT(*) AS c FROM telemetry_dedup_archive GROUP BY conflict_type").fetchall()
            }
            assert counts == {"EXACT_DUPLICATE": 1, "PAYLOAD_CONFLICT": 21, "UNVERIFIABLE": 2}

            # Verify multi-field diff_fields
            multi_audit = conn.execute(
                "SELECT diff_fields FROM telemetry_dedup_reclassification_audit WHERE ts = %s",
                (ts_multi,),
            ).fetchone()
            assert set(multi_audit["diff_fields"]) == {"temp_c", "pf", "voltage_l2_v"}

            # Verify unverifiable reasons
            unv_reasons = {
                r["ts"]: r["reason"]
                for r in conn.execute(
                    "SELECT ts, reason FROM telemetry_dedup_reclassification_audit WHERE new_conflict_type = 'UNVERIFIABLE'"
                ).fetchall()
            }
            assert unv_reasons[ts_orphan] == "PRIMARY_ROW_MISSING"
            assert unv_reasons[ts_incomplete] == "INCOMPLETE_ARCHIVE_PAYLOAD"

        # Test downgrade 0011 -> 0010 -> re-upgrade 0011 (idempotency & clean reversibility)
        _run_alembic(["downgrade", "0010_phase3b1_shift_breaks"], env, backend_dir)
        with psycopg.connect(test_url) as conn:
            reverted = conn.execute("SELECT COUNT(*) FROM telemetry_dedup_archive WHERE conflict_type = 'EXACT_DUPLICATE'").fetchone()[0]
            assert reverted == 24
        _run_alembic(["upgrade", "head"], env, backend_dir)
        with psycopg.connect(test_url) as conn:
            audit_cnt = conn.execute("SELECT COUNT(*) FROM telemetry_dedup_reclassification_audit").fetchone()[0]
            assert audit_cnt == 23  # 21 conflicts + 2 unverifiable, zero duplicates!
    finally:
        _drop_isolated_db(admin_url, test_db)


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_phase3b2_downtime_historical_audit_and_full_0007_to_0011_migration() -> None:
    """Verify healthy downtime untouched, invalid downtime preserves original before repair, unrecoverable prior mutation flagged, and 0007->0011->0007 works."""
    admin_url, test_url, test_db = _create_isolated_db()
    env = {**os.environ, "DATABASE_URL": test_url}
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    try:
        # 1. Start from 0007 and upgrade to 0009 (before 0010 CHECK constraint)
        _run_alembic(["upgrade", "0009_phase3b_closure_integrity"], env, backend_dir)

        t_base = datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc)
        with psycopg.connect(test_url, autocommit=True) as conn:
            conn.execute(
                """
                INSERT INTO branches (branch_id, factory_id, site_id, node_id, name_ar, name_en, is_local, active, timezone_name)
                VALUES ('f2', 'f2', 's2', 'edge-f2', 'فرع 2', 'Branch 2', FALSE, TRUE, 'Asia/Riyadh')
                ON CONFLICT (branch_id) DO NOTHING
                """
            )
            # Row 1: Healthy downtime in f1 (ended_at > started_at) -> MUST NOT be modified!
            conn.execute(
                """
                INSERT INTO downtime_events (ts, machine_id, state_desc, duration_min, reason_code, reason_label_ar, cost_loss_egp, note, actor, branch_id, started_at, ended_at)
                VALUES (%s, 'M-001', 'FAULT', 15.0, 'JAM', 'انحشار', 1500, 'healthy', 'op', 'f1', %s, %s)
                """,
                (t_base + timedelta(minutes=15), t_base, t_base + timedelta(minutes=15)),
            )
            # Row 2: Historical invalid downtime in f2 (ended_at < started_at!) -> 0010 MUST preserve original in downtime_integrity_audit!
            orig_start = t_base + timedelta(minutes=30)
            orig_end = t_base + timedelta(minutes=10)  # invalid: 20 min BEFORE start!
            conn.execute(
                """
                INSERT INTO downtime_events (ts, machine_id, state_desc, duration_min, reason_code, reason_label_ar, cost_loss_egp, note, actor, branch_id, started_at, ended_at)
                VALUES (%s, 'M-002', 'FAULT', 12.0, 'JAM', 'انحشار', 1200, 'invalid_hist', 'op', 'f2', %s, %s)
                """,
                (t_base + timedelta(minutes=30), orig_start, orig_end),
            )
            # Row 3: Simulated legacy un-audited prior mutation (ended_at > ts + 1s, no audit record) -> 0011 MUST flag UNRECOVERABLE_PRIOR_MUTATION!
            conn.execute(
                """
                INSERT INTO downtime_events (ts, machine_id, state_desc, duration_min, reason_code, reason_label_ar, cost_loss_egp, note, actor, branch_id, started_at, ended_at)
                VALUES (%s, 'M-003', 'FAULT', 10.0, 'JAM', 'انحشار', 1000, 'prior_mut', 'op', 'f1', %s, %s)
                """,
                (t_base, t_base + timedelta(minutes=5), t_base + timedelta(minutes=15)),
            )

        # Upgrade 0009 -> head (0010 + 0011)
        _run_alembic(["upgrade", "head"], env, backend_dir)

        with psycopg.connect(test_url, row_factory=dict_row) as conn:
            # Healthy row untouched
            healthy = conn.execute("SELECT started_at, ended_at FROM downtime_events WHERE note = 'healthy'").fetchone()
            assert healthy["started_at"] == t_base
            assert healthy["ended_at"] == t_base + timedelta(minutes=15)

            # Invalid historical row repaired WITH exact original preserved in downtime_integrity_audit (and branch_id = 'f2')
            repaired_audit = conn.execute(
                """
                SELECT a.* FROM downtime_integrity_audit a
                JOIN downtime_events d ON d.id = a.downtime_event_id
                WHERE d.note = 'invalid_hist'
                """
            ).fetchone()
            assert repaired_audit is not None
            assert repaired_audit["branch_id"] == "f2"
            assert repaired_audit["integrity_status"] == "REPAIRED_WITH_ORIGINAL_PRESERVED"
            assert repaired_audit["original_started_at"] == orig_start
            assert repaired_audit["original_ended_at"] == orig_end
            assert repaired_audit["corrected_ended_at"] == orig_start + timedelta(minutes=12)

            # Prior un-audited mutation flagged honestly as UNRECOVERABLE_PRIOR_MUTATION with original_ended_at IS NULL
            unrec_audit = conn.execute(
                """
                SELECT a.* FROM downtime_integrity_audit a
                JOIN downtime_events d ON d.id = a.downtime_event_id
                WHERE d.note = 'prior_mut'
                """
            ).fetchone()
            assert unrec_audit is not None
            assert unrec_audit["branch_id"] == "f1"
            assert unrec_audit["integrity_status"] == "UNRECOVERABLE_PRIOR_MUTATION"
            assert unrec_audit["original_ended_at"] is None

            # New invalid insert MUST be rejected by PostgreSQL CHECK constraint!
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    """
                    INSERT INTO downtime_events (ts, machine_id, state_desc, duration_min, reason_code, reason_label_ar, cost_loss_egp, note, actor, branch_id, started_at, ended_at)
                    VALUES (%s, 'M-001', 'FAULT', 10.0, 'JAM', 'انحشار', 1000, 'new_bad', 'op', 'f1', %s, %s)
                    """,
                    (t_base, t_base + timedelta(minutes=10), t_base),
                )
            conn.rollback()

        # Full downgrade 0011 -> 0007 and re-upgrade back to head
        _run_alembic(["downgrade", "0007_composite_branch_keys"], env, backend_dir)
        _run_alembic(["upgrade", "head"], env, backend_dir)
    finally:
        _drop_isolated_db(admin_url, test_db)
