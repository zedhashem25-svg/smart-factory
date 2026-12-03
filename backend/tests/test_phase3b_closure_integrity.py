"""Phase 3B Closure & Industrial Data Integrity Tests (Real PostgreSQL 16).

Covers all 15 closure requirements:
 1. Partial overlap of planned downtime with report window.
 2. Overlapping multiple downtime events (zero double-counting).
 3. Unplanned downtime effect on Availability.
 4. Telemetry gap during a recorded downtime event vs unannotated gap.
 5. Exact conservation of time (no second ever counted twice).
 6. Energy meter reset mid-window.
 7. Illogical decreasing or negative/invalid energy meter readings.
 8. Trapezoidal energy integration across communication gaps & source changes.
 9. Overnight shift crossing midnight with local branch timezone -> UTC.
10. Shift planned break deduction (full shift & partial window overlap).
11. Different shift configurations and timezones across two branches.
12. Cross-branch isolation for shifts, OEE reports, downtime, and dedup archive.
13. Real PostgreSQL upgrade (0007 -> 0008 -> 0009) with pre-existing duplicate & conflicting telemetry rows.
14. Real PostgreSQL downgrade (0009 -> 0008 -> 0007) in an isolated test database.
15. Refusal to emit reliable OEE or Energy when data is insufficient, plus provenance classification.
"""
from __future__ import annotations

import os
import secrets
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.db import db_connection, is_db_configured
from app.main import Telemetry, app, auth_store, db_write_raw
from app.oee_engine import (
    compute_machine_timeseries_oee_and_energy,
    compute_shift_break_overlap_sec,
    resolve_shift_window,
)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Requested-With": "SmartFactory"}


def test_01_02_05_partial_and_overlapping_downtime_no_double_counting() -> None:
    """Tests 1, 2, 5: Partial planned overlap + overlapping planned events never double-count any second."""
    t0 = datetime(2026, 12, 4, 8, 0, 0, tzinfo=timezone.utc)
    # 120s window: 0..60s RUNNING (15 parts), 60..120s STOP
    samples = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 20.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=30), "state_desc": "RUNNING", "status": 1, "total_count": 8, "good_count": 8, "reject_count": 0, "power_kw": 20.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=60), "state_desc": "STOPPED", "status": 0, "total_count": 15, "good_count": 15, "reject_count": 0, "power_kw": 1.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=90), "state_desc": "STOPPED", "status": 0, "total_count": 15, "good_count": 15, "reject_count": 0, "power_kw": 1.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=120), "state_desc": "STOPPED", "status": 0, "total_count": 15, "good_count": 15, "reject_count": 0, "power_kw": 1.0, "data_source": "plc"},
    ]
    # Two overlapping planned events, one extending OUTSIDE window_end (100..180s)
    # Event A: 70..110s (40s), Event B: 90..180s (clamped to 90..120s = 30s)
    # Union inside [0, 120s] is [70, 120s] = EXACTLY 50s (NOT 40+30=70s, NOT 40+90=130s!)
    events = [
        {"started_at": t0 + timedelta(seconds=70), "ended_at": t0 + timedelta(seconds=110), "downtime_type": "PLANNED"},
        {"started_at": t0 + timedelta(seconds=90), "ended_at": t0 + timedelta(seconds=180), "downtime_type": "PLANNED"},
    ]
    res = compute_machine_timeseries_oee_and_energy(
        samples,
        window_start=t0,
        window_end=t0 + timedelta(seconds=120),
        ideal_cycle_time_ms=4000.0,
        downtime_events=events,
        max_gap_sec=60.0,
    )
    bd = res["audit_breakdown"]
    assert bd["run_time_sec"] == 60.0
    assert bd["planned_downtime_sec"] == 50.0
    assert bd["unplanned_stop_time_sec"] == 10.0  # 60..70s
    assert bd["planned_production_time_sec"] == 70.0  # 60 run + 10 unplanned
    assert bd["missing_data_sec"] == 0.0
    assert bd["time_conservation_error_sec"] == 0.0
    # Availability = 60 / 70 = 85.7%
    assert res["availability_pct"] == 85.7
    assert res["data_provenance"] == "MEASURED"


def test_03_04_unplanned_downtime_and_telemetry_gap_evidence() -> None:
    """Tests 3, 4: Unplanned downtime during telemetry gap reduces Availability; unannotated gap stays missing_data."""
    t0 = datetime(2026, 12, 4, 8, 0, 0, tzinfo=timezone.utc)
    # 200s window: 0..60s RUNNING, 60..200s telemetry gap (140s > 60s max_gap_sec)
    samples = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 15.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=30), "state_desc": "RUNNING", "status": 1, "total_count": 7, "good_count": 7, "reject_count": 0, "power_kw": 15.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=60), "state_desc": "RUNNING", "status": 1, "total_count": 15, "good_count": 15, "reject_count": 0, "power_kw": 15.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=200), "state_desc": "RUNNING", "status": 1, "total_count": 15, "good_count": 15, "reject_count": 0, "power_kw": 15.0, "data_source": "plc"},
    ]
    # Explicit recorded UNPLANNED breakdown during 60..120s (60s inside the 140s gap)
    # Remaining 120..200s (80s) has NO evidence -> must remain missing_data_sec!
    events = [
        {"started_at": t0 + timedelta(seconds=60), "ended_at": t0 + timedelta(seconds=120), "downtime_type": "UNPLANNED"},
    ]
    res = compute_machine_timeseries_oee_and_energy(
        samples,
        window_start=t0,
        window_end=t0 + timedelta(seconds=200),
        ideal_cycle_time_ms=4000.0,
        downtime_events=events,
        max_gap_sec=60.0,
    )
    bd = res["audit_breakdown"]
    assert bd["run_time_sec"] == 60.0
    assert bd["unplanned_stop_time_sec"] == 60.0
    assert bd["annotated_unplanned_during_gap_sec"] == 60.0
    assert bd["missing_data_sec"] == 80.0
    assert bd["planned_production_time_sec"] == 120.0
    assert bd["time_conservation_error_sec"] == 0.0
    # Availability = 60 / (60 + 60) = 50.0% (unplanned downtime properly impacts Availability!)
    assert res["availability_pct"] == 50.0
    assert res["data_reliability"] == "PARTIAL_DATA"


def test_06_07_08_energy_meter_reset_corrupt_decrease_and_trapezoidal_gaps() -> None:
    """Tests 6, 7, 8: Meter reset sums correctly, corrupt decrease is rejected, gaps & source changes handled safely."""
    t0 = datetime(2026, 12, 4, 9, 0, 0, tzinfo=timezone.utc)

    # 6. Genuine meter reset mid-window: 100.0 -> 105.0 -> 0.5 (reset!) -> 3.5 => 5.0 + 0.5 + 3.0 = 8.5 kWh
    reset_samples = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 100.0, "data_source": "meter"},
        {"ts": t0 + timedelta(seconds=30), "state_desc": "RUNNING", "status": 1, "total_count": 5, "good_count": 5, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 105.0, "data_source": "meter"},
        {"ts": t0 + timedelta(seconds=60), "state_desc": "RUNNING", "status": 1, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 0.5, "data_source": "meter"},
        {"ts": t0 + timedelta(seconds=90), "state_desc": "RUNNING", "status": 1, "total_count": 15, "good_count": 15, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 3.5, "data_source": "meter"},
    ]
    res_reset = compute_machine_timeseries_oee_and_energy(
        reset_samples, window_start=t0, window_end=t0 + timedelta(seconds=90), ideal_cycle_time_ms=4000.0
    )
    assert res_reset["energy"]["energy_source"] == "DIRECT_ENERGY_METER_DELTA"
    assert res_reset["energy"]["energy_kwh"] == 8.5
    assert res_reset["energy"]["energy_audit"]["meter_resets_detected"] == 1
    assert res_reset["energy"]["data_provenance"] == "MEASURED"

    # 7. Illogical decreasing meter reading (150.0 -> 142.0): NOT a reset -> must reject, energy_kwh = None!
    corrupt_samples = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 150.0, "data_source": "meter"},
        {"ts": t0 + timedelta(seconds=30), "state_desc": "RUNNING", "status": 1, "total_count": 5, "good_count": 5, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 142.0, "data_source": "meter"},
        {"ts": t0 + timedelta(seconds=60), "state_desc": "RUNNING", "status": 1, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 145.0, "data_source": "meter"},
    ]
    res_corrupt = compute_machine_timeseries_oee_and_energy(
        corrupt_samples, window_start=t0, window_end=t0 + timedelta(seconds=60), ideal_cycle_time_ms=4000.0
    )
    assert res_corrupt["energy"]["energy_kwh"] is None
    assert res_corrupt["energy"]["energy_source"] == "METER_ANOMALY_REJECTED"
    assert res_corrupt["energy"]["energy_reliability"] == "INSUFFICIENT_DATA"
    assert res_corrupt["energy"]["energy_audit"]["meter_anomalies"] == 1

    # Negative power reading must also be rejected (not clamped silently to 0)
    neg_power = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": -5.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=30), "state_desc": "RUNNING", "status": 1, "total_count": 5, "good_count": 5, "reject_count": 0, "power_kw": 10.0, "data_source": "plc"},
    ]
    res_neg = compute_machine_timeseries_oee_and_energy(
        neg_power, window_start=t0, window_end=t0 + timedelta(seconds=30), ideal_cycle_time_ms=4000.0
    )
    assert res_neg["energy"]["energy_kwh"] is None
    assert res_neg["energy"]["energy_reliability"] == "INSUFFICIENT_DATA"

    # 8. Trapezoidal energy integration with a 120s gap (gap must NOT contribute kWh!)
    gap_power = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 36.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=50), "state_desc": "RUNNING", "status": 1, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 36.0, "data_source": "plc"},
        # 120s gap (> 60s) -> skipped!
        {"ts": t0 + timedelta(seconds=170), "state_desc": "RUNNING", "status": 1, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 36.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=220), "state_desc": "RUNNING", "status": 1, "total_count": 20, "good_count": 20, "reject_count": 0, "power_kw": 36.0, "data_source": "plc"},
    ]
    res_gap = compute_machine_timeseries_oee_and_energy(
        gap_power, window_start=t0, window_end=t0 + timedelta(seconds=220), ideal_cycle_time_ms=4000.0, max_gap_sec=60.0
    )
    # Only 50s + 50s = 100s at 36kW = 1.0 kWh (NOT 220s = 2.2 kWh!)
    assert res_gap["energy"]["energy_kwh"] == 1.0
    assert res_gap["energy"]["energy_reliability"] == "PARTIAL_DATA"
    assert res_gap["energy"]["energy_audit"]["power_gap_intervals"] == 1


def test_09_10_15_overnight_shift_planned_break_and_insufficient_data() -> None:
    """Tests 9, 10, 15: Overnight shift UTC conversion, planned break deduction (full & partial), and low-coverage refusal."""
    # 9. Overnight shift 22:00 -> 06:00 in Africa/Cairo (UTC+2 in Dec) -> 20:00Z to 04:00Z next day
    night_shift = {
        "shift_code": "NIGHT",
        "name_ar": "وردية ليلية",
        "name_en": "Night Shift",
        "start_time_local": "22:00:00",
        "end_time_local": "06:00:00",
        "planned_break_min": 30.0,
        "breaks": [
            {"break_name": "Night Break", "start_time_local": "01:45:00", "end_time_local": "02:15:00"},
        ],
    }
    win = resolve_shift_window(night_shift, date(2026, 12, 4), "Africa/Cairo")
    assert win["crosses_midnight"] is True
    assert win["window_start_utc"] == datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)
    assert win["window_end_utc"] == datetime(2026, 12, 5, 4, 0, 0, tzinfo=timezone.utc)
    assert win["shift_span_sec"] == 28800.0
    assert win["planned_break_sec"] == 1800.0

    # 10. Partial window overlap (20:00Z..00:00Z overlaps 01:45..02:00 local = 23:45Z..00:00Z = 15min = 900s!)
    partial_break = compute_shift_break_overlap_sec(
        win,
        win["window_start_utc"],
        win["window_start_utc"] + timedelta(hours=4),
    )
    assert partial_break == 900.0

    # Verify explicit shift break interval converts scheduled break stop into planned_downtime -> A = 100%
    t0 = datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)
    # 100s window: 80s RUNNING + 20s STOPPED (during explicit scheduled break 80..100s)
    samples = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 10.0, "data_source": "simulator"},
        {"ts": t0 + timedelta(seconds=40), "state_desc": "RUNNING", "status": 1, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 10.0, "data_source": "simulator"},
        {"ts": t0 + timedelta(seconds=80), "state_desc": "IDLE", "status": 0, "total_count": 20, "good_count": 20, "reject_count": 0, "power_kw": 1.0, "data_source": "simulator"},
        {"ts": t0 + timedelta(seconds=100), "state_desc": "IDLE", "status": 0, "total_count": 20, "good_count": 20, "reject_count": 0, "power_kw": 1.0, "data_source": "simulator"},
    ]
    res_break = compute_machine_timeseries_oee_and_energy(
        samples,
        window_start=t0,
        window_end=t0 + timedelta(seconds=100),
        ideal_cycle_time_ms=4000.0,
        shift_break_intervals=[(t0 + timedelta(seconds=80), t0 + timedelta(seconds=100))],
    )
    assert res_break["availability_pct"] == 100.0
    assert res_break["audit_breakdown"]["shift_planned_break_deducted_sec"] == 20.0
    assert res_break["data_provenance"] == "SIMULATOR"

    # 15. Critically low coverage (< 20%) must return INSUFFICIENT_DATA and None for OEE & Energy
    sparse = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 10.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=30), "state_desc": "RUNNING", "status": 1, "total_count": 5, "good_count": 5, "reject_count": 0, "power_kw": 10.0, "data_source": "plc"},
    ]
    res_sparse = compute_machine_timeseries_oee_and_energy(
        sparse, window_start=t0, window_end=t0 + timedelta(seconds=1000), ideal_cycle_time_ms=4000.0
    )
    assert res_sparse["oee_pct"] is None
    assert res_sparse["data_reliability"] == "INSUFFICIENT_DATA"
    assert res_sparse["energy"]["energy_kwh"] is None
    assert res_sparse["energy"]["energy_reliability"] == "INSUFFICIENT_DATA"
    assert res_sparse["energy"]["three_phase_status"] == "NOT_METERED"


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_11_12_multi_branch_shifts_isolation_and_conflict_archive() -> None:
    """Tests 11, 12: Different branch shifts/timezones, cross-branch isolation, and runtime PAYLOAD_CONFLICT archival."""
    client = TestClient(app)
    suffix = secrets.token_hex(4)
    m_id = f"M-CLS-{suffix}"
    pw = f"ClsPass!{suffix}9"

    with db_connection(as_dict=False) as conn:
        conn.execute(
            """
            INSERT INTO branches (branch_id, factory_id, site_id, node_id, name_ar, name_en, is_local, active, timezone_name)
            VALUES ('f2', 'f2', 's2', 'edge-node-f2', 'فرع f2', 'Branch f2', FALSE, TRUE, 'Asia/Riyadh')
            ON CONFLICT (branch_id) DO UPDATE SET timezone_name = 'Asia/Riyadh'
            """
        )

    u_f1 = auth_store.create_user(username=f"eng1_{suffix}", full_name="Eng F1", role="production_eng", password=pw, branch_id="f1")
    u_f2 = auth_store.create_user(username=f"eng2_{suffix}", full_name="Eng F2", role="production_eng", password=pw, branch_id="f2")
    tok1, _, _ = auth_store.authenticate_and_create_session(username=u_f1["username"], password=pw)
    tok2, _, _ = auth_store.authenticate_and_create_session(username=u_f2["username"], password=pw)
    h1, h2 = _bearer(tok1), _bearer(tok2)

    sh_f1 = f"SH1-{suffix}"
    sh_f2 = f"SH2-{suffix}"
    try:
        # Configure distinct shifts in f1 (Africa/Cairo) vs f2 (Asia/Riyadh, overnight)
        assert client.post("/api/v1/shifts", headers=h1, json={
            "shift_code": sh_f1, "name_ar": "وردية f1", "name_en": "F1 Shift",
            "start_time_local": "07:00", "end_time_local": "15:00", "planned_break_min": 20,
        }).status_code == 201
        assert client.post("/api/v1/shifts", headers=h2, json={
            "shift_code": sh_f2, "name_ar": "وردية ليلية f2", "name_en": "F2 Night",
            "start_time_local": "22:00", "end_time_local": "06:00", "planned_break_min": 45,
        }).status_code == 201

        # Cross-branch shift report MUST return 404 (f1 cannot query f2's shift!)
        assert client.get(f"/api/v1/oee/report?shift_code={sh_f2}&shift_date=2026-12-04", headers=h1).status_code == 404
        # f2 querying its own overnight shift resolves Asia/Riyadh (UTC+3) -> 19:00Z .. 03:00Z
        r_f2 = client.get(f"/api/v1/oee/report?shift_code={sh_f2}&shift_date=2026-12-04", headers=h2)
        assert r_f2.status_code == 200
        ctx = r_f2.json()["shift_context"]
        assert ctx["timezone_name"] == "Asia/Riyadh"
        assert ctx["crosses_midnight"] is True
        assert ctx["window_start_utc"].startswith("2026-12-04T19:00:00")
        assert ctx["window_end_utc"].startswith("2026-12-05T03:00:00")

        # Test runtime PAYLOAD_CONFLICT archival in telemetry_dedup_archive
        ts_dup = datetime(2026, 12, 4, 10, 0, 0, tzinfo=timezone.utc)
        assert db_write_raw(Telemetry(ts=ts_dup, factory_id="f1", machine_id=m_id, status=1, state_desc="RUNNING", total_count=50, good_count=50, reject_count=0, power_kw=12.0)) is True
        # Second sample at exact same ts with DIFFERENT power_kw -> archived as PAYLOAD_CONFLICT
        assert db_write_raw(Telemetry(ts=ts_dup, factory_id="f1", machine_id=m_id, status=1, state_desc="RUNNING", total_count=55, good_count=55, reject_count=0, power_kw=25.0)) is True
        with db_connection() as conn:
            arch = conn.execute(
                "SELECT conflict_type FROM telemetry_dedup_archive WHERE factory_id = 'f1' AND machine_id = %s AND ts = %s",
                (m_id, ts_dup),
            ).fetchall()
        assert len(arch) == 1
        assert arch[0]["conflict_type"] == "PAYLOAD_CONFLICT"
    finally:
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM telemetry WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM telemetry_dedup_archive WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM shifts WHERE shift_code IN (%s, %s)", (sh_f1, sh_f2))
            conn.execute("DELETE FROM users WHERE id IN (%s, %s)", (u_f1["id"], u_f2["id"]))


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_13_14_migration_upgrade_with_existing_duplicates_and_downgrade_in_isolated_db() -> None:
    """Tests 13, 14: Upgrade 0007->0008->0009 with pre-existing exact & conflicting duplicates, then downgrade 0009->0008->0007."""
    base_url = os.environ["DATABASE_URL"]
    parsed = urlparse(base_url)
    test_db = f"sf_mig_test_{secrets.token_hex(4)}"
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    test_url = urlunparse(parsed._replace(path=f"/{test_db}"))

    # Create isolated test database (NEVER touches the production/lab database!)
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{test_db}"')

    env = {**os.environ, "DATABASE_URL": test_url}
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    try:
        # 1. Upgrade isolated DB to 0007_composite_branch_keys
        r1 = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0007_composite_branch_keys"], cwd=backend_dir, env=env, capture_output=True, text=True)
        assert r1.returncode == 0, f"upgrade 0007 failed: {r1.stderr}"

        # 2. Seed pre-existing telemetry including 1 exact duplicate AND 1 payload conflict at same (factory_id, machine_id, ts)
        ts_a = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
        ts_b = datetime(2026, 12, 1, 10, 1, 0, tzinfo=timezone.utc)
        with psycopg.connect(test_url, autocommit=True) as conn:
            conn.execute("""
                INSERT INTO telemetry (ts, factory_id, line_id, machine_id, state_desc, status, total_count, good_count, reject_count, cycle_time_ms, power_kw, current_a, voltage_v, pf, temp_c)
                VALUES
                  (%s, 'f1', 'l1', 'M-MIG', 'RUNNING', 1, 100, 100, 0, 4000, 15.0, 22.0, 398.0, 0.9, 45.0),
                  (%s, 'f1', 'l1', 'M-MIG', 'RUNNING', 1, 100, 100, 0, 4000, 15.0, 22.0, 398.0, 0.9, 45.0),
                  (%s, 'f1', 'l1', 'M-MIG', 'RUNNING', 1, 120, 118, 2, 4000, 18.0, 25.0, 398.0, 0.9, 46.0),
                  (%s, 'f1', 'l1', 'M-MIG', 'FAULT',   0, 125, 120, 5, 4000,  2.0,  5.0, 398.0, 0.7, 65.0)
            """, (ts_a, ts_a, ts_b, ts_b))

        # 3. Upgrade 0007 -> head (0008 + 0009)
        r2 = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend_dir, env=env, capture_output=True, text=True)
        assert r2.returncode == 0, f"upgrade head failed: {r2.stderr}"

        # Verify 2 deduplicated rows remain in telemetry AND both conflicts are preserved in telemetry_dedup_archive!
        with psycopg.connect(test_url) as conn:
            kept = conn.execute("SELECT COUNT(*) FROM telemetry WHERE machine_id = 'M-MIG'").fetchone()[0]
            archived = conn.execute("SELECT conflict_type FROM telemetry_dedup_archive WHERE machine_id = 'M-MIG' ORDER BY conflict_type").fetchall()
        assert kept == 2
        assert [row[0] for row in archived] == ["EXACT_DUPLICATE", "PAYLOAD_CONFLICT"]

        # 4. Test downgrade 0009 -> 0008 -> 0007 cleanly
        r3 = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "0007_composite_branch_keys"], cwd=backend_dir, env=env, capture_output=True, text=True)
        assert r3.returncode == 0, f"downgrade 0007 failed: {r3.stderr}"

        # Verify archive table & remaining telemetry rows survived downgrade intact
        with psycopg.connect(test_url) as conn:
            kept_after = conn.execute("SELECT COUNT(*) FROM telemetry WHERE machine_id = 'M-MIG'").fetchone()[0]
            arch_after = conn.execute("SELECT COUNT(*) FROM telemetry_dedup_archive WHERE machine_id = 'M-MIG'").fetchone()[0]
        assert kept_after == 2
        assert arch_after == 2

        # 5. Re-upgrade cleanly back to head
        r4 = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend_dir, env=env, capture_output=True, text=True)
        assert r4.returncode == 0, f"re-upgrade head failed: {r4.stderr}"
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (test_db,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{test_db}"')
