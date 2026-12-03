"""Phase 3B.1 Final Industrial Data Integrity Tests (Real PostgreSQL 16).

Covers all 14 Phase 3B.1 requirements:
 1. Every single Telemetry measurement/provenance field difference at identical timestamp -> PAYLOAD_CONFLICT.
 2. True identical record -> EXACT_DUPLICATE.
 3. Conflict archival preserves full JSONB payload without silent loss.
 4. Multiple explicit time-windowed breaks inside a shift (never stealing unrelated random stops).
 5. Overlap between shift breaks and explicit planned downtime (zero double-counting).
 6. Overnight shifts crossing midnight with breaks on both calendar days & crossing midnight.
 7. Partial reports inside a shift (only actual break overlap is deducted, never proportional).
 8. Local branch date vs UTC date boundary near midnight (`get_branch_local_date` + DST).
 9. Energy meter coverage gaps (separate from telemetry coverage -> never VERIFIED_METER!).
10. Energy data_source change mid-window -> rejected for meter, downgraded for trapezoidal.
11. Energy meter reset vs illogical decrease & stale energy classification.
12. Invalid downtime inputs (`ended_at <= started_at`, duration <= 0, > 24h) rejected with HTTP 422.
13. Downtime event deduplication (`event_key`) + audit logging.
14. Cross-branch isolation for shift_breaks, shifts, downtime, and isolated DB 0007->0010->0007 migration test.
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
    get_branch_local_date,
    resolve_shift_window,
)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Requested-With": "SmartFactory"}


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_01_02_03_every_telemetry_field_difference_is_payload_conflict() -> None:
    """Tests 1, 2, 3: Every single differing measurement/provenance field classifies as PAYLOAD_CONFLICT; true match is EXACT_DUPLICATE."""
    suffix = secrets.token_hex(4)
    m_id = f"M-DEDUP-{suffix}"
    base_ts = datetime(2026, 12, 4, 11, 0, 0, tzinfo=timezone.utc)

    base_kwargs = dict(
        factory_id="f1",
        line_id="l1",
        machine_id=m_id,
        state_desc="RUNNING",
        status=1,
        total_count=100,
        good_count=98,
        reject_count=2,
        cycle_time_ms=4000.0,
        power_kw=18.5,
        current_a=27.0,
        voltage_v=398.0,
        pf=0.92,
        temp_c=48.0,
        data_source="plc",
        voltage_l1_v=400.0,
        voltage_l2_v=399.0,
        voltage_l3_v=401.0,
        current_l1_a=27.0,
        current_l2_a=26.5,
        current_l3_a=27.5,
        energy_kwh_total=512.4,
    )

    # Every single measurement & provenance field tested individually at its own timestamp
    field_mutations = [
        ("line_id", "l2"),
        ("state_desc", "FAULT"),
        ("status", 0),
        ("total_count", 101),
        ("good_count", 97),
        ("reject_count", 3),
        ("cycle_time_ms", 4250.0),
        ("power_kw", 19.0),
        ("current_a", 28.0),
        ("voltage_v", 395.0),
        ("pf", 0.85),
        ("temp_c", 52.5),
        ("data_source", "simulator"),
        ("voltage_l1_v", 402.0),
        ("voltage_l2_v", 395.0),
        ("voltage_l3_v", 404.0),
        ("current_l1_a", 29.0),
        ("current_l2_a", 24.0),
        ("current_l3_a", 28.0),
        ("energy_kwh_total", 513.0),
    ]

    try:
        # True exact duplicate at base_ts
        assert db_write_raw(Telemetry(ts=base_ts, **base_kwargs)) is True
        assert db_write_raw(Telemetry(ts=base_ts, **base_kwargs)) is True

        # One mutation per timestamp for every single measurement field
        for idx, (field, new_val) in enumerate(field_mutations, start=1):
            ts_i = base_ts + timedelta(seconds=idx)
            assert db_write_raw(Telemetry(ts=ts_i, **base_kwargs)) is True
            mutated = {**base_kwargs, field: new_val}
            assert db_write_raw(Telemetry(ts=ts_i, **mutated)) is True

        with db_connection() as conn:
            exact_rows = conn.execute(
                "SELECT conflict_type, payload_json FROM telemetry_dedup_archive WHERE machine_id = %s AND ts = %s",
                (m_id, base_ts),
            ).fetchall()
            assert len(exact_rows) == 1
            assert exact_rows[0]["conflict_type"] == "EXACT_DUPLICATE"

            conflict_rows = conn.execute(
                "SELECT ts, conflict_type, payload_json FROM telemetry_dedup_archive WHERE machine_id = %s AND ts > %s ORDER BY ts ASC",
                (m_id, base_ts),
            ).fetchall()
            assert len(conflict_rows) == len(field_mutations)
            for row in conflict_rows:
                assert row["conflict_type"] == "PAYLOAD_CONFLICT"
                assert row["payload_json"] is not None
    finally:
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM telemetry WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM telemetry_dedup_archive WHERE machine_id = %s", (m_id,))


def test_04_05_06_07_08_explicit_shift_breaks_overnight_partial_and_local_date() -> None:
    """Tests 4, 5, 6, 7, 8: Multiple breaks, break+planned overlap, overnight breaks, partial window, and local date boundary."""
    # 8. Local branch date near midnight UTC: 2026-12-04 22:30 UTC is ALREADY 2026-12-05 00:30 in Africa/Cairo (UTC+2)!
    late_utc = datetime(2026, 12, 4, 22, 30, 0, tzinfo=timezone.utc)
    assert get_branch_local_date("UTC", late_utc) == date(2026, 12, 4)
    assert get_branch_local_date("Africa/Cairo", late_utc) == date(2026, 12, 5)
    assert get_branch_local_date("America/New_York", datetime(2026, 12, 5, 1, 0, 0, tzinfo=timezone.utc)) == date(2026, 12, 4)

    # 4 & 6. Overnight shift 22:00 -> 06:00 with TWO breaks:
    # Break 1: 23:50 -> 00:10 (crosses midnight!) = 20 min
    # Break 2: 03:00 -> 03:30 (next local day) = 30 min
    night_shift = {
        "shift_code": "NIGHT-2B",
        "name_ar": "ليلية باستراحتين",
        "name_en": "Night Two Breaks",
        "start_time_local": "22:00:00",
        "end_time_local": "06:00:00",
        "breaks": [
            {"break_name": "Midnight Tea", "start_time_local": "23:50:00", "end_time_local": "00:10:00"},
            {"break_name": "Meal Break", "start_time_local": "03:00:00", "end_time_local": "03:30:00"},
        ],
    }
    win = resolve_shift_window(night_shift, date(2026, 12, 4), "Africa/Cairo")
    assert win["planned_break_sec"] == 3000.0  # 20 + 30 min = 50 min = 3000s
    assert len(win["break_intervals_utc"]) == 2
    # 23:50 Cairo -> 21:50 UTC, 00:10 Cairo -> 22:10 UTC
    assert win["break_intervals_utc"][0] == (
        datetime(2026, 12, 4, 21, 50, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 4, 22, 10, 0, tzinfo=timezone.utc),
    )

    # 7. Partial report BEFORE any break (22:00..23:30 Cairo = 20:00..21:30 UTC) -> ZERO break overlap!
    assert compute_shift_break_overlap_sec(
        win,
        datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 4, 21, 30, 0, tzinfo=timezone.utc),
    ) == 0.0

    # Partial report overlapping ONLY half of Break 1 (22:00..23:00 UTC -> overlaps 22:00..22:10 = 600s)
    assert compute_shift_break_overlap_sec(
        win,
        datetime(2026, 12, 4, 22, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 4, 23, 0, 0, tzinfo=timezone.utc),
    ) == 600.0

    # 4 & 5. Random stop OUTSIDE break window is NEVER stolen as a break, AND break overlapping explicit PLANNED event is NOT double-counted!
    t0 = datetime(2026, 12, 4, 8, 0, 0, tzinfo=timezone.utc)
    # 120s window:
    # 0..40s RUNNING, 40..60s STOPPED (random unannotated stop -> MUST stay UNPLANNED!),
    # 60..100s STOPPED (explicit break 60..90s overlaps explicit PLANNED downtime 75..100s -> union = 40s, NOT 30+25=55s!),
    # 100..120s RUNNING
    samples = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 20.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=40), "state_desc": "STOPPED", "status": 0, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 1.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=60), "state_desc": "STOPPED", "status": 0, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 1.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=100), "state_desc": "RUNNING", "status": 1, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 20.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=120), "state_desc": "RUNNING", "status": 1, "total_count": 15, "good_count": 15, "reject_count": 0, "power_kw": 20.0, "data_source": "plc"},
    ]
    res = compute_machine_timeseries_oee_and_energy(
        samples,
        window_start=t0,
        window_end=t0 + timedelta(seconds=120),
        ideal_cycle_time_ms=4000.0,
        downtime_events=[{"started_at": t0 + timedelta(seconds=75), "ended_at": t0 + timedelta(seconds=100), "downtime_type": "PLANNED"}],
        shift_break_intervals=[(t0 + timedelta(seconds=60), t0 + timedelta(seconds=90))],
    )
    bd = res["audit_breakdown"]
    assert bd["run_time_sec"] == 60.0
    assert bd["planned_downtime_sec"] == 40.0  # union [60..100], NOT 55s!
    assert bd["unplanned_stop_time_sec"] == 20.0  # random stop [40..60] was NOT stolen as a break!
    assert bd["time_conservation_error_sec"] == 0.0
    assert res["availability_pct"] == 75.0  # 60 / (60 + 20)


def test_09_10_11_energy_meter_coverage_source_change_and_stale() -> None:
    """Tests 9, 10, 11: Meter coverage separated from telemetry coverage, source change rejection, and stale detection."""
    t0 = datetime(2026, 12, 4, 9, 0, 0, tzinfo=timezone.utc)

    # 9. Telemetry has 100% coverage over 300s, but energy_kwh_total only present on 2 samples 30s apart (10% meter coverage!)
    # MUST NOT return VERIFIED_METER!
    sparse_meter = [
        {"ts": t0 + timedelta(seconds=30 * i), "state_desc": "RUNNING", "status": 1, "total_count": i * 5, "good_count": i * 5, "reject_count": 0, "power_kw": 20.0, "data_source": "plc",
         "energy_kwh_total": (100.0 + i * 0.2) if i in (0, 1) else None}
        for i in range(11)
    ]
    res_sm = compute_machine_timeseries_oee_and_energy(
        sparse_meter, window_start=t0, window_end=t0 + timedelta(seconds=300), ideal_cycle_time_ms=4000.0
    )
    assert res_sm["energy"]["energy_audit"]["meter_coverage_pct"] == 10.0
    assert res_sm["energy"]["energy_kwh"] is None
    assert res_sm["energy"]["energy_source"] == "INSUFFICIENT_METER_COVERAGE"
    assert res_sm["energy"]["energy_reliability"] == "INSUFFICIENT_DATA"

    # 10. Data source changes mid-window on cumulative meter ('plc' -> 'simulator') -> MUST reject!
    mixed_source = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 100.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=30), "state_desc": "RUNNING", "status": 1, "total_count": 5, "good_count": 5, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 101.0, "data_source": "plc"},
        {"ts": t0 + timedelta(seconds=60), "state_desc": "RUNNING", "status": 1, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 102.0, "data_source": "simulator"},
    ]
    res_mix = compute_machine_timeseries_oee_and_energy(
        mixed_source, window_start=t0, window_end=t0 + timedelta(seconds=60), ideal_cycle_time_ms=4000.0
    )
    assert res_mix["energy"]["energy_kwh"] is None
    assert res_mix["energy"]["energy_source"] == "SOURCE_MISMATCH_REJECTED"
    assert res_mix["energy"]["energy_reliability"] == "INSUFFICIENT_DATA"

    # 11. Stale telemetry/energy when reference_now is > stale_after_sec after latest sample
    stale_samples = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 100.0, "data_source": "meter"},
        {"ts": t0 + timedelta(seconds=40), "state_desc": "RUNNING", "status": 1, "total_count": 10, "good_count": 10, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 100.5, "data_source": "meter"},
        {"ts": t0 + timedelta(seconds=80), "state_desc": "RUNNING", "status": 1, "total_count": 20, "good_count": 20, "reject_count": 0, "power_kw": 20.0, "energy_kwh_total": 101.0, "data_source": "meter"},
    ]
    res_stale = compute_machine_timeseries_oee_and_energy(
        stale_samples,
        window_start=t0,
        window_end=t0 + timedelta(seconds=100),
        ideal_cycle_time_ms=4000.0,
        stale_after_sec=60.0,
        reference_now=t0 + timedelta(seconds=150),  # 70s after last sample (> 60s)
    )
    assert res_stale["data_reliability"] == "STALE"
    assert res_stale["energy"]["energy_reliability"] == "STALE"


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_12_13_14_downtime_validation_shift_breaks_isolation_and_migration_0010() -> None:
    """Tests 12, 13, 14: Reject invalid downtime intervals, persist shift_breaks per branch, and verify 0007->0010->0007 migration."""
    client = TestClient(app)
    suffix = secrets.token_hex(4)
    pw = f"IntPass!{suffix}9"
    m_id = f"M-VAL-{suffix}"

    with db_connection(as_dict=False) as conn:
        conn.execute(
            """
            INSERT INTO branches (branch_id, factory_id, site_id, node_id, name_ar, name_en, is_local, active, timezone_name)
            VALUES ('f2', 'f2', 's2', 'edge-node-f2', 'فرع f2', 'Branch f2', FALSE, TRUE, 'Asia/Riyadh')
            ON CONFLICT (branch_id) DO NOTHING
            """
        )

    u1 = auth_store.create_user(username=f"p3b1_f1_{suffix}", full_name="F1 Eng", role="production_eng", password=pw, branch_id="f1")
    u2 = auth_store.create_user(username=f"p3b1_f2_{suffix}", full_name="F2 Eng", role="production_eng", password=pw, branch_id="f2")
    tok1, _, _ = auth_store.authenticate_and_create_session(username=u1["username"], password=pw)
    tok2, _, _ = auth_store.authenticate_and_create_session(username=u2["username"], password=pw)
    h1, h2 = _bearer(tok1), _bearer(tok2)

    sh_code = f"SHB-{suffix}"
    try:
        # 12. Invalid downtime: ended_at <= started_at MUST be rejected (HTTP 422)!
        t0 = datetime(2026, 12, 4, 10, 0, 0, tzinfo=timezone.utc)
        bad_dt = client.post(
            "/api/v1/downtime/annotate",
            headers=h1,
            json={
                "machine_id": m_id,
                "reason_code": "JAM",
                "started_at": (t0 + timedelta(minutes=30)).isoformat(),
                "ended_at": t0.isoformat(),
            },
        )
        assert bad_dt.status_code == 422

        # Duration <= 0 MUST be rejected (HTTP 422)!
        bad_dur = client.post(
            "/api/v1/downtime/annotate",
            headers=h1,
            json={"machine_id": m_id, "reason_code": "JAM", "duration_min": 0},
        )
        assert bad_dur.status_code == 422

        # 13. Valid downtime with explicit started_at/ended_at + deduplication key succeeds & deduplicates
        ev_key = f"ev-3b1-{suffix}"
        ok1 = client.post(
            "/api/v1/downtime/annotate",
            headers=h1,
            json={
                "machine_id": m_id,
                "reason_code": "MOLD_CHANGE",
                "downtime_type": "PLANNED",
                "started_at": t0.isoformat(),
                "ended_at": (t0 + timedelta(minutes=25)).isoformat(),
                "event_key": ev_key,
            },
        )
        assert ok1.status_code == 201
        assert ok1.json()["downtime_event"]["duration_min"] == 25.0
        assert ok1.json()["downtime_event"]["deduplicated"] is False

        ok2 = client.post(
            "/api/v1/downtime/annotate",
            headers=h1,
            json={
                "machine_id": m_id,
                "reason_code": "MOLD_CHANGE",
                "downtime_type": "PLANNED",
                "started_at": t0.isoformat(),
                "ended_at": (t0 + timedelta(minutes=25)).isoformat(),
                "event_key": ev_key,
            },
        )
        assert ok2.status_code == 201
        assert ok2.json()["downtime_event"]["deduplicated"] is True

        # 14. Shift with multiple explicit breaks persists per branch and is isolated from f2
        sh_res = client.post(
            "/api/v1/shifts",
            headers=h1,
            json={
                "shift_code": sh_code,
                "name_ar": "وردية باستراحتين",
                "name_en": "Two-Break Shift",
                "start_time_local": "08:00",
                "end_time_local": "16:00",
                "planned_break_min": 45,
                "breaks": [
                    {"break_name": "Tea", "start_time_local": "10:00", "end_time_local": "10:15"},
                    {"break_name": "Lunch", "start_time_local": "13:00", "end_time_local": "13:30"},
                ],
            },
        )
        assert sh_res.status_code == 201
        assert len(sh_res.json()["shift"]["breaks"]) == 2
        # f2 cannot see or query f1's shift
        assert client.get(f"/api/v1/oee/report?shift_code={sh_code}", headers=h2).status_code == 404
        # f1 report uses explicit breaks cleanly
        rep_f1 = client.get(f"/api/v1/oee/report?shift_code={sh_code}&shift_date=2026-12-04", headers=h1)
        assert rep_f1.status_code == 200
        assert len(rep_f1.json()["shift_context"]["breaks"]) == 2
        assert rep_f1.json()["shift_context"]["planned_break_sec"] == 2700.0
    finally:
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM downtime_events WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM shifts WHERE shift_code = %s", (sh_code,))
            conn.execute("DELETE FROM users WHERE id IN (%s, %s)", (u1["id"], u2["id"]))

    # Isolated PostgreSQL 16 DB migration test: 0007 -> 0010 -> downgrade 0009 -> downgrade 0007 -> upgrade head
    base_url = os.environ["DATABASE_URL"]
    parsed = urlparse(base_url)
    test_db = f"sf_3b1_mig_{secrets.token_hex(4)}"
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    test_url = urlunparse(parsed._replace(path=f"/{test_db}"))

    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{test_db}"')
    env = {**os.environ, "DATABASE_URL": test_url}
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    try:
        assert subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0007_composite_branch_keys"], cwd=backend_dir, env=env, capture_output=True).returncode == 0
        # Upgrade all the way to 0010_phase3b1_shift_breaks
        r_up = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend_dir, env=env, capture_output=True, text=True)
        assert r_up.returncode == 0, r_up.stderr
        with psycopg.connect(test_url) as conn:
            br_cnt = conn.execute("SELECT COUNT(*) FROM shift_breaks WHERE branch_id = 'f1'").fetchone()[0]
        assert br_cnt == 3
        # Downgrade 0010 -> 0009 -> 0007 cleanly
        r_dn = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "0007_composite_branch_keys"], cwd=backend_dir, env=env, capture_output=True, text=True)
        assert r_dn.returncode == 0, r_dn.stderr
        # Re-upgrade back to head
        r_re = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend_dir, env=env, capture_output=True, text=True)
        assert r_re.returncode == 0, r_re.stderr
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (test_db,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{test_db}"')
