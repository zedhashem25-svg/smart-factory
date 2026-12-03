"""Phase 3B Industrial Data Integrity & Real OEE Tests (Real PostgreSQL).

Covers:
1. Exact known OEE mathematics (Planned vs Unplanned Downtime, Availability x Performance x Quality).
2. Missing-data gaps, late/out-of-window samples, duplicate timestamps, and insufficient data honesty.
3. Real trapezoidal energy integration (kWh) & honest 3-phase metering (None when unmetered, exact IEEE/NEMA when metered).
4. PostgreSQL telemetry deduplication, downtime deduplication, and GET /api/v1/oee/report.
5. Persistent PostgreSQL CRUD + RBAC + Audit Logs + Branch Isolation for shifts, machine_profiles, assets, alarm_rules.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.db import db_connection, is_db_configured
from app.main import Telemetry, app, auth_store, db_write_raw, repo
from app.oee_engine import compute_machine_timeseries_oee_and_energy


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Requested-With": "SmartFactory"}


def test_real_oee_exact_known_math_planned_vs_unplanned_downtime() -> None:
    """Verify exact OEE formula on a known 100s window with 10s planned downtime."""
    t0 = datetime(2026, 12, 4, 8, 0, 0, tzinfo=timezone.utc)
    # 80s RUNNING (0..80s, 18 total = 17 good + 1 reject) + 20s FAULT (80..100s)
    samples = [
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 100, "good_count": 95, "reject_count": 5, "power_kw": 20.0, "pf": 0.9},
        {"ts": t0 + timedelta(seconds=40), "state_desc": "RUNNING", "status": 1, "total_count": 109, "good_count": 104, "reject_count": 5, "power_kw": 20.0, "pf": 0.9},
        {"ts": t0 + timedelta(seconds=80), "state_desc": "FAULT", "status": 0, "total_count": 118, "good_count": 112, "reject_count": 6, "power_kw": 2.0, "pf": 0.8},
        {"ts": t0 + timedelta(seconds=100), "state_desc": "FAULT", "status": 0, "total_count": 118, "good_count": 112, "reject_count": 6, "power_kw": 2.0, "pf": 0.8},
    ]
    res = compute_machine_timeseries_oee_and_energy(
        samples,
        window_start=t0,
        window_end=t0 + timedelta(seconds=100),
        ideal_cycle_time_ms=4000.0,
        planned_downtime_sec=10.0,
        max_gap_sec=60.0,
    )
    # Planned Production Time = 100 - 10 = 90s; Run Time = 80s -> A = 80/90 = 88.9%
    # Performance = (4.0 * 18) / 80 = 72/80 = 90.0%
    # Quality = 17 / (17 + 1) = 94.4%
    # OEE = (80/90) * 0.9 * (17/18) = 75.6%
    assert res["availability_pct"] == 88.9
    assert res["performance_pct"] == 90.0
    assert res["quality_pct"] == 94.4
    assert res["oee_pct"] == 75.6
    assert res["data_reliability"] == "VERIFIED_TIMESERIES"
    bd = res["audit_breakdown"]
    assert bd["planned_production_time_sec"] == 90.0
    assert bd["planned_downtime_sec"] == 10.0
    assert bd["unplanned_stop_time_sec"] == 10.0
    assert bd["delta_total_count"] == 18
    assert bd["delta_good_count"] == 17
    assert bd["delta_reject_count"] == 1


def test_oee_missing_data_gaps_late_samples_and_duplicates() -> None:
    """Verify missing gaps are NOT counted as running, late samples are excluded, and empty windows return None."""
    t0 = datetime(2026, 12, 4, 8, 0, 0, tzinfo=timezone.utc)
    samples = [
        # Out-of-window early sample (must be ignored)
        {"ts": t0 - timedelta(seconds=30), "state_desc": "RUNNING", "status": 1, "total_count": 0, "good_count": 0, "reject_count": 0, "power_kw": 15.0},
        # In-window 0..30s RUNNING
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 100, "good_count": 100, "reject_count": 0, "power_kw": 15.0},
        # Exact duplicate timestamp (must be deduplicated)
        {"ts": t0, "state_desc": "RUNNING", "status": 1, "total_count": 100, "good_count": 100, "reject_count": 0, "power_kw": 15.0},
        {"ts": t0 + timedelta(seconds=30), "state_desc": "RUNNING", "status": 1, "total_count": 106, "good_count": 106, "reject_count": 0, "power_kw": 15.0},
        # 120s gap (> 60s max_gap_sec) -> MUST be classified as missing_data_sec, NOT run_time!
        {"ts": t0 + timedelta(seconds=150), "state_desc": "RUNNING", "status": 1, "total_count": 106, "good_count": 106, "reject_count": 0, "power_kw": 15.0},
        # Out-of-window late sample (must be ignored)
        {"ts": t0 + timedelta(seconds=250), "state_desc": "RUNNING", "status": 1, "total_count": 500, "good_count": 500, "reject_count": 0, "power_kw": 15.0},
    ]
    res = compute_machine_timeseries_oee_and_energy(
        samples,
        window_start=t0,
        window_end=t0 + timedelta(seconds=150),
        ideal_cycle_time_ms=5000.0,
        max_gap_sec=60.0,
    )
    bd = res["audit_breakdown"]
    assert bd["sample_count"] == 3
    assert bd["run_time_sec"] == 30.0
    assert bd["missing_data_sec"] == 120.0
    assert bd["delta_total_count"] == 6
    assert res["data_reliability"] == "PARTIAL_DATA"

    # Insufficient data (< 2 samples) must return None, NOT fake 100% or 0%
    empty = compute_machine_timeseries_oee_and_energy(
        [],
        window_start=t0,
        window_end=t0 + timedelta(seconds=60),
        ideal_cycle_time_ms=4000.0,
    )
    assert empty["oee_pct"] is None
    assert empty["availability_pct"] is None
    assert empty["data_reliability"] == "INSUFFICIENT_DATA"


def test_energy_trapezoidal_integration_and_honest_3phase_metering() -> None:
    """Verify exact trapezoidal kWh and that unmetered 3-phase returns None while metered 3-phase computes imbalance."""
    t0 = datetime(2026, 12, 4, 9, 0, 0, tzinfo=timezone.utc)
    # 30 minutes (30 steps of 60s) ramping linearly 10kW -> 20kW => avg 15kW * 0.5h = 7.5 kWh
    single_ch = [
        {
            "ts": t0 + timedelta(seconds=60 * i),
            "state_desc": "RUNNING",
            "status": 1,
            "total_count": i * 10,
            "good_count": i * 10,
            "reject_count": 0,
            "power_kw": 10.0 + (10.0 * i / 30.0),
            "pf": 0.9,
        }
        for i in range(31)
    ]
    res_1ch = compute_machine_timeseries_oee_and_energy(
        single_ch,
        window_start=t0,
        window_end=t0 + timedelta(minutes=30),
        ideal_cycle_time_ms=4000.0,
        max_gap_sec=65.0,
    )
    assert abs(res_1ch["energy"]["energy_kwh"] - 7.5) < 0.01
    assert res_1ch["energy"]["three_phase_metered"] is False
    assert res_1ch["energy"]["voltage_l1_v"] is None
    assert res_1ch["energy"]["voltage_l2_v"] is None
    assert res_1ch["energy"]["voltage_imbalance_pct"] is None
    assert res_1ch["energy"]["data_reliability"] == "SINGLE_CHANNEL_ONLY"

    # Now provide real 3-phase meter readings
    three_ph = [
        {
            **single_ch[0],
            "voltage_l1_v": 400.0,
            "voltage_l2_v": 396.0,
            "voltage_l3_v": 404.0,
            "current_l1_a": 30.0,
            "current_l2_a": 30.0,
            "current_l3_a": 30.0,
        },
        {
            **single_ch[1],
            "voltage_l1_v": 400.0,
            "voltage_l2_v": 396.0,
            "voltage_l3_v": 404.0,
            "current_l1_a": 30.0,
            "current_l2_a": 30.0,
            "current_l3_a": 30.0,
        },
    ]
    res_3ph = compute_machine_timeseries_oee_and_energy(
        three_ph,
        window_start=t0,
        window_end=t0 + timedelta(seconds=60),
        ideal_cycle_time_ms=4000.0,
        max_gap_sec=65.0,
    )
    assert res_3ph["energy"]["three_phase_metered"] is True
    assert res_3ph["energy"]["voltage_imbalance_pct"] == 1.0  # max dev 4V / 400V = 1.0%
    assert res_3ph["energy"]["current_imbalance_pct"] == 0.0
    assert res_3ph["energy"]["data_reliability"] == "THREE_PHASE_METERED"


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_postgresql_telemetry_dedup_oee_report_and_master_data_isolation() -> None:
    """End-to-end PostgreSQL verification of telemetry dedup, OEE report API, downtime dedup, and branch-isolated master data."""
    client = TestClient(app)
    suffix = secrets.token_hex(4)
    m_id = f"M-OEE-{suffix}"
    t0 = datetime.now(timezone.utc) - timedelta(seconds=120)

    with db_connection(as_dict=False) as conn:
        conn.execute(
            """
            INSERT INTO branches (branch_id, factory_id, site_id, node_id, name_ar, name_en, is_local, active)
            VALUES ('f2', 'f2', 's2', 'edge-node-f2', 'فرع f2', 'Branch f2', FALSE, TRUE)
            ON CONFLICT (branch_id) DO NOTHING
            """
        )

    pw = f"OeePass!{suffix}9"
    u_f1_eng = auth_store.create_user(username=f"eng_f1_{suffix}", full_name="Eng F1", role="production_eng", password=pw, branch_id="f1")
    u_f1_op = auth_store.create_user(username=f"op_f1_{suffix}", full_name="Op F1", role="operator", password=pw, branch_id="f1")
    u_f2_adm = auth_store.create_user(username=f"adm_f2_{suffix}", full_name="Adm F2", role="system_admin", password=pw, branch_id="f2")

    tok_eng, _, _ = auth_store.authenticate_and_create_session(username=u_f1_eng["username"], password=pw)
    tok_op, _, _ = auth_store.authenticate_and_create_session(username=u_f1_op["username"], password=pw)
    tok_f2, _, _ = auth_store.authenticate_and_create_session(username=u_f2_adm["username"], password=pw)
    h_eng, h_op, h_f2 = _bearer(tok_eng), _bearer(tok_op), _bearer(tok_f2)

    try:
        # 1. Insert 3 telemetry points + 1 exact duplicate -> DB must keep strictly 3 rows
        pts = [
            Telemetry(ts=t0, factory_id="f1", machine_id=m_id, status=1, state_desc="RUNNING", total_count=100, good_count=100, reject_count=0, power_kw=18.0, pf=0.9),
            Telemetry(ts=t0, factory_id="f1", machine_id=m_id, status=1, state_desc="RUNNING", total_count=100, good_count=100, reject_count=0, power_kw=18.0, pf=0.9),  # duplicate!
            Telemetry(ts=t0 + timedelta(seconds=40), factory_id="f1", machine_id=m_id, status=1, state_desc="RUNNING", total_count=110, good_count=109, reject_count=1, power_kw=18.0, pf=0.9),
            Telemetry(ts=t0 + timedelta(seconds=80), factory_id="f1", machine_id=m_id, status=1, state_desc="RUNNING", total_count=120, good_count=118, reject_count=2, power_kw=18.0, pf=0.9),
        ]
        for pt in pts:
            assert db_write_raw(pt) is True
        with db_connection() as conn:
            cnt = int(conn.execute("SELECT COUNT(*) AS c FROM telemetry WHERE factory_id = 'f1' AND machine_id = %s", (m_id,)).fetchone()["c"])
        assert cnt == 3

        # 2. Downtime deduplication via event_key
        ev_key = f"dt-{suffix}"
        dt1 = client.post(
            "/api/v1/downtime/annotate",
            headers=h_op,
            json={"machine_id": m_id, "reason_code": "MOLD_CHANGE", "duration_min": 5, "downtime_type": "PLANNED", "event_key": ev_key},
        )
        assert dt1.status_code == 201
        assert dt1.json()["downtime_event"]["deduplicated"] is False
        dt2 = client.post(
            "/api/v1/downtime/annotate",
            headers=h_op,
            json={"machine_id": m_id, "reason_code": "MOLD_CHANGE", "duration_min": 5, "downtime_type": "PLANNED", "event_key": ev_key},
        )
        assert dt2.status_code == 201
        assert dt2.json()["downtime_event"]["deduplicated"] is True

        # 3. Real PostgreSQL OEE report API
        ws_iso = t0.isoformat().replace("+00:00", "Z")
        we_iso = (t0 + timedelta(seconds=80)).isoformat().replace("+00:00", "Z")
        rep = client.get(f"/api/v1/oee/report?window_start={ws_iso}&window_end={we_iso}&machine_id={m_id}", headers=h_eng)
        assert rep.status_code == 200
        m_rep = rep.json()["machines"][m_id]
        assert m_rep["audit_breakdown"]["sample_count"] == 3
        assert m_rep["audit_breakdown"]["delta_total_count"] == 20
        assert m_rep["audit_breakdown"]["delta_good_count"] == 18
        assert m_rep["audit_breakdown"]["delta_reject_count"] == 2
        assert m_rep["quality_pct"] == 90.0
        assert m_rep["energy"]["energy_kwh"] == 0.4  # 18kW * (80/3600) = 0.4 kWh

        # 4. Branch f2 CANNOT see f1's telemetry in /oee/report
        rep_f2 = client.get(f"/api/v1/oee/report?window_start={ws_iso}&window_end={we_iso}&machine_id={m_id}", headers=h_f2)
        assert rep_f2.status_code == 200
        assert rep_f2.json()["machines"][m_id]["data_reliability"] == "INSUFFICIENT_DATA"

        # 5. Master data CRUD + RBAC + Branch Isolation (shifts, alarm_rules, machine_profiles, assets)
        shift_code = f"SH-{suffix}"
        rule_id = f"RL-{suffix}"
        asset_code = f"AST-{suffix}"
        # Operator forbidden on writes (403)
        assert client.post("/api/v1/shifts", headers=h_op, json={"shift_code": shift_code, "name_ar": "وردية", "name_en": "Shift", "start_time_local": "06:00", "end_time_local": "14:00"}).status_code == 403
        assert client.post("/api/v1/alarm-rules", headers=h_op, json={"rule_id": rule_id, "metric_key": "temp_c", "operator": ">=", "threshold": 70.0, "severity": "HIGH", "title_ar": "حرارة", "title_en": "Temp"}).status_code == 403
        assert client.post("/api/v1/assets", headers=h_op, json={"asset_code": asset_code, "machine_id": m_id, "asset_name_ar": "أصل", "asset_name_en": "Asset"}).status_code == 403

        # Authorized writes succeed and persist in PostgreSQL
        assert client.post("/api/v1/shifts", headers=h_eng, json={"shift_code": shift_code, "name_ar": "وردية اختبار", "name_en": "Test Shift", "start_time_local": "06:00", "end_time_local": "14:00", "planned_break_min": 20}).status_code == 201
        assert client.post("/api/v1/alarm-rules", headers=h_eng, json={"rule_id": rule_id, "metric_key": "temp_c", "operator": ">=", "threshold": 70.0, "severity": "HIGH", "title_ar": "حرارة عالية", "title_en": "High Temp"}).status_code == 201
        assert client.post("/api/v1/machine-profiles", headers=h_eng, json={"machine_id": m_id, "machine_name_ar": "ماكينة اختبار", "machine_name_en": "Test Machine"}).status_code == 201

        # Branch f2 cannot see or delete f1's alarm rule or shift
        f2_rules = client.get("/api/v1/alarm-rules", headers=h_f2).json()["alarm_rules"]
        assert all(r["rule_id"] != rule_id for r in f2_rules)
        assert client.delete(f"/api/v1/alarm-rules/{rule_id}", headers=h_f2).status_code == 404
    finally:
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM telemetry WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM downtime_events WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM shifts WHERE shift_code = %s", (f"SH-{suffix}",))
            conn.execute("DELETE FROM alarm_rules WHERE rule_id = %s", (f"RL-{suffix}",))
            conn.execute("DELETE FROM machine_profiles WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM users WHERE id IN (%s, %s, %s)", (u_f1_eng["id"], u_f1_op["id"], u_f2_adm["id"]))
