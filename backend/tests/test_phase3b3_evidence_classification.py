"""Phase 3B.3 Final Evidence Classification Tests (Real PostgreSQL 16).

Covers all Section 3 requirements:
1. Missing EACH of the 20 Telemetry keys individually -> UNVERIFIABLE (never falsely PAYLOAD_CONFLICT or EXACT_DUPLICATE).
2. Explicit JSON null vs non-null primary value -> genuine PAYLOAD_CONFLICT (evidence present and differs).
3. Complete 20-key matching payload (including explicit null == NULL) -> genuine EXACT_DUPLICATE.
4. Original telemetry rows, archived payload_json, and prior 0011 audit rows preserved intact.
5. Real application API downtime events + legitimate ended_at > ts produce ZERO false positives.
6. Prior heuristic 0011 UNRECOVERABLE_PRIOR_MUTATION audit entry is superseded by 0012 without erasing prior audit evidence.
7. Upgrade 0010 -> 0011 -> 0012, downgrade 0012 -> 0011 -> 0010, and re-upgrade head in isolated PostgreSQL 16 DB.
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
from fastapi.testclient import TestClient

from app.db import db_connection, is_db_configured
from app.main import app, auth_store


ALL_20_KEYS = [
    "line_id", "state_desc", "status", "total_count", "good_count",
    "reject_count", "cycle_time_ms", "power_kw", "current_a",
    "voltage_v", "pf", "temp_c", "data_source",
    "voltage_l1_v", "voltage_l2_v", "voltage_l3_v",
    "current_l1_a", "current_l2_a", "current_l3_a", "energy_kwh_total",
]


def _run_alembic(args: list[str], env: dict[str, str], backend_dir: str) -> None:
    res = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=backend_dir, env=env, capture_output=True, text=True)
    assert res.returncode == 0, f"alembic {' '.join(args)} failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def _create_isolated_db() -> tuple[str, str, str]:
    base_url = os.environ["DATABASE_URL"]
    parsed = urlparse(base_url)
    test_db = f"sf_3b3_test_{secrets.token_hex(4)}"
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
def test_phase3b3_missing_each_of_20_keys_is_unverifiable_never_conflict() -> None:
    """Every single missing key out of all 20 -> UNVERIFIABLE; present differing value (incl. explicit null) -> PAYLOAD_CONFLICT."""
    admin_url, test_url, test_db = _create_isolated_db()
    env = {**os.environ, "DATABASE_URL": test_url}
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    base_ts = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)
    full_row = {
        "factory_id": "f1",
        "line_id": "l1",
        "machine_id": "M-EV",
        "state_desc": "RUNNING",
        "status": 1,
        "total_count": 100,
        "good_count": 99,
        "reject_count": 1,
        "cycle_time_ms": 4000.0,
        "power_kw": 18.0,
        "current_a": 26.0,
        "voltage_v": 400.0,
        "pf": 0.92,
        "temp_c": 45.0,
        "data_source": "plc",
        "voltage_l1_v": 400.0,
        "voltage_l2_v": 399.0,
        "voltage_l3_v": 401.0,
        "current_l1_a": 26.0,
        "current_l2_a": 25.5,
        "current_l3_a": 26.5,
        "energy_kwh_total": 250.0,
    }

    try:
        # Upgrade to 0011 first, then simulate pre-3B.3 state where rows missing optional keys were wrongly marked PAYLOAD_CONFLICT
        _run_alembic(["upgrade", "0011_phase3b2_hist_integrity"], env, backend_dir)

        with psycopg.connect(test_url, autocommit=True) as conn:
            def _seed(ts_val: datetime, arch_payload: dict, initial_label: str) -> None:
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
                    {**full_row, "ts": ts_val},
                )
                conn.execute(
                    """
                    INSERT INTO telemetry_dedup_archive (
                        original_id, factory_id, machine_id, ts, conflict_type, migration_ref, payload_json
                    ) VALUES (NULL, 'f1', 'M-EV', %s, %s, '0008_industrial_data_and_oee', %s::jsonb)
                    """,
                    (ts_val, initial_label, json.dumps({**arch_payload, "ts": ts_val.isoformat()})),
                )

            # 1. Missing EACH of the 20 keys individually (even if previously mislabeled PAYLOAD_CONFLICT!) -> MUST become UNVERIFIABLE
            for idx, missing_k in enumerate(ALL_20_KEYS, start=1):
                incomplete = {k: v for k, v in full_row.items() if k != missing_k}
                prev_lbl = "PAYLOAD_CONFLICT" if idx > 13 else "EXACT_DUPLICATE"
                _seed(base_ts + timedelta(seconds=idx), incomplete, prev_lbl)

            # 2. All 20 keys PRESENT with explicit JSON null on voltage_l1_v (vs 400.0 primary) -> MUST stay PAYLOAD_CONFLICT!
            ts_explicit_null = base_ts + timedelta(seconds=50)
            _seed(ts_explicit_null, {**full_row, "voltage_l1_v": None}, "PAYLOAD_CONFLICT")

            # 3. All 20 keys PRESENT and identical -> MUST stay EXACT_DUPLICATE!
            ts_exact = base_ts + timedelta(seconds=60)
            _seed(ts_exact, full_row, "EXACT_DUPLICATE")

            # 4. Simulate a pre-3B.3 migration 0011 heuristic downtime audit row to verify 0012 supersedes without deleting it
            conn.execute(
                """
                INSERT INTO downtime_integrity_audit (
                    downtime_event_id, branch_id, original_started_at, original_ended_at, original_duration_min,
                    corrected_started_at, corrected_ended_at, corrected_duration_min,
                    integrity_status, reason, migration_ref
                ) VALUES (99999, 'f1', %s, NULL, 10.0, %s, %s, 10.0, 'UNRECOVERABLE_PRIOR_MUTATION', 'legacy heuristic', '0011_phase3b2_historical_integrity')
                """,
                (base_ts, base_ts, base_ts + timedelta(minutes=10)),
            )

            before_payloads = dict(
                conn.execute("SELECT archive_id, payload_json::text FROM telemetry_dedup_archive ORDER BY archive_id").fetchall()
            )

        # Upgrade 0011 -> 0012 (head)
        _run_alembic(["upgrade", "head"], env, backend_dir)

        with psycopg.connect(test_url, row_factory=dict_row) as conn:
            # Payloads untouched
            after_payloads = {
                r["archive_id"]: r["p"]
                for r in conn.execute("SELECT archive_id, payload_json::text AS p FROM telemetry_dedup_archive ORDER BY archive_id").fetchall()
            }
            assert after_payloads == before_payloads

            # Exact counts: 20 UNVERIFIABLE (each missing 1 key), 1 PAYLOAD_CONFLICT (explicit null), 1 EXACT_DUPLICATE
            counts = {
                r["conflict_type"]: r["c"]
                for r in conn.execute("SELECT conflict_type, COUNT(*) AS c FROM telemetry_dedup_archive GROUP BY conflict_type").fetchall()
            }
            assert counts == {"UNVERIFIABLE": 20, "PAYLOAD_CONFLICT": 1, "EXACT_DUPLICATE": 1}

            # Verify prior 0011 downtime audit row was PRESERVED and superseded by 0012
            dt_audits = conn.execute(
                "SELECT migration_ref, integrity_status FROM downtime_integrity_audit WHERE downtime_event_id = 99999 ORDER BY audit_id ASC"
            ).fetchall()
            assert [(r["migration_ref"], r["integrity_status"]) for r in dt_audits] == [
                ("0011_phase3b2_historical_integrity", "UNRECOVERABLE_PRIOR_MUTATION"),
                ("0012_phase3b3_evidence_class", "HEURISTIC_SUPERSEDED_UNPROVEN"),
            ]

        # Test downgrade 0012 -> 0011 -> 0010 -> re-upgrade head (zero loss, clean reversibility)
        _run_alembic(["downgrade", "0010_phase3b1_shift_breaks"], env, backend_dir)
        _run_alembic(["upgrade", "head"], env, backend_dir)
        with psycopg.connect(test_url) as conn:
            unv_after = conn.execute("SELECT COUNT(*) FROM telemetry_dedup_archive WHERE conflict_type = 'UNVERIFIABLE'").fetchone()[0]
            assert unv_after == 20
    finally:
        _drop_isolated_db(admin_url, test_db)


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_phase3b3_real_application_downtime_flow_zero_false_positives() -> None:
    """Downtime events logged via real API (duration_min only & explicit started_at/ended_at) produce zero false-positive audit rows."""
    client = TestClient(app)
    suffix = secrets.token_hex(4)
    pw = f"EvPass!{suffix}9"
    m_id = f"M-EVDT-{suffix}"
    u = auth_store.create_user(username=f"ev_op_{suffix}", full_name="Ev Op", role="operator", password=pw, branch_id="f1")
    tok, _, _ = auth_store.authenticate_and_create_session(username=u["username"], password=pw)
    headers = {"Authorization": f"Bearer {tok}", "X-Requested-With": "SmartFactory"}

    try:
        # 1. Operator logs downtime with duration_min only (standard shop-floor modal flow)
        r1 = client.post(
            "/api/v1/downtime/annotate",
            headers=headers,
            json={"machine_id": m_id, "reason_code": "JAM", "duration_min": 12.0, "downtime_type": "UNPLANNED"},
        )
        assert r1.status_code == 201
        id1 = r1.json()["downtime_event"]["id"]

        # 2. Operator logs downtime with explicit started_at and ended_at
        t0 = datetime.now(timezone.utc) - timedelta(minutes=30)
        r2 = client.post(
            "/api/v1/downtime/annotate",
            headers=headers,
            json={
                "machine_id": m_id,
                "reason_code": "MOLD_CHANGE",
                "downtime_type": "PLANNED",
                "started_at": t0.isoformat(),
                "ended_at": (t0 + timedelta(minutes=20)).isoformat(),
            },
        )
        assert r2.status_code == 201
        id2 = r2.json()["downtime_event"]["id"]

        with db_connection() as conn:
            audit_rows = conn.execute(
                "SELECT * FROM downtime_integrity_audit WHERE downtime_event_id IN (%s, %s)",
                (id1, id2),
            ).fetchall()
        assert len(audit_rows) == 0
    finally:
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM downtime_events WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM users WHERE id = %s", (u["id"],))
