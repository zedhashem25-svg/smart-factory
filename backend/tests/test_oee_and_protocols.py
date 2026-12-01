from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import (
    Telemetry,
    app,
    apply_stale_watchdog,
    compute_oee_metrics,
    counts,
    handle_gateway_lwt,
    latest,
    runtime_settings,
)
from app.protocols import (
    ReadOnlyProtocolViolationError,
    decode_modbus_holding_registers,
    decode_s7_db_payload,
)

ENG_HEADERS = {"X-API-Key": "sf-eng-lab-key"}
OP_HEADERS = {"X-API-Key": "sf-operator-lab-key"}
ADMIN_HEADERS = {"X-API-Key": "sf-admin-lab-key"}
MGR_HEADERS = {"X-API-Key": "sf-mgr-lab-key"}


def test_oee_reconciliation_single_snapshot_apq() -> None:
    """Verify A x P x Q mathematical reconciliation for 5 machines."""
    t0 = datetime(2026, 11, 27, 18, 0, 0, tzinfo=timezone.utc)
    samples = [
        Telemetry(ts=t0, machine_id="M-001", status=1, state_desc="RUNNING", total_count=1000, good_count=990, reject_count=10, cycle_time_ms=4200),
        Telemetry(ts=t0, machine_id="M-002", status=1, state_desc="RUNNING", total_count=1000, good_count=990, reject_count=10, cycle_time_ms=4200),
        Telemetry(ts=t0, machine_id="M-003", status=1, state_desc="RUNNING", total_count=1000, good_count=990, reject_count=10, cycle_time_ms=4200),
        Telemetry(ts=t0, machine_id="M-004", status=0, state_desc="FAULT", total_count=1000, good_count=990, reject_count=10, cycle_time_ms=4200),
        Telemetry(ts=t0, machine_id="M-005", status=1, state_desc="RUNNING", total_count=1000, good_count=990, reject_count=10, cycle_time_ms=4200),
    ]
    result = compute_oee_metrics(samples, ideal_cycle_time_ms=4000.0)
    assert result["availability_pct"] == 80.0
    assert result["performance_pct"] == 95.2
    assert result["quality_pct"] == 99.0
    assert result["oee_pct"] == 75.4


def test_oee_reconciliation_timeseries_shift_window() -> None:
    """Verify OEE reconciliation over a time-series shift window using counter deltas and run_time_ms."""
    t0 = datetime(2026, 11, 27, 8, 0, 0, tzinfo=timezone.utc)
    samples = [
        Telemetry(ts=t0, machine_id="M-001", status=1, state_desc="RUNNING", total_count=1000, good_count=990, reject_count=10, cycle_time_ms=5000),
        Telemetry(ts=t0 + timedelta(seconds=50), machine_id="M-001", status=1, state_desc="RUNNING", total_count=1010, good_count=1000, reject_count=10, cycle_time_ms=5000),
        Telemetry(ts=t0 + timedelta(seconds=100), machine_id="M-001", status=1, state_desc="RUNNING", total_count=1020, good_count=1008, reject_count=12, cycle_time_ms=5000),
    ]
    result = compute_oee_metrics(samples, ideal_cycle_time_ms=4000.0)
    assert result["availability_pct"] == 100.0
    assert result["performance_pct"] == 80.0
    assert result["quality_pct"] == 98.8
    assert result["oee_pct"] == 79.1


def test_modbus_read_only_decoder_and_write_rejection() -> None:
    """Verify Modbus FC03/FC04 decoding and strict rejection of write function codes (FC05/FC06/FC15/FC16)."""
    regs = [1, 0, 1500, 0, 1490, 0, 10, 4100, 1850, 3420, 3850, (88 << 8) | 122]
    decoded = decode_modbus_holding_registers(regs, machine_id="M-001", function_code=3)
    assert decoded["machine_id"] == "M-001"
    assert decoded["state_desc"] == "RUNNING"
    assert decoded["total_count"] == 1500
    assert decoded["good_count"] == 1490
    assert decoded["reject_count"] == 10
    assert decoded["cycle_time_ms"] == 4100.0
    assert decoded["power_kw"] == 18.5
    assert decoded["pf"] == 0.88
    assert decoded["temp_c"] == 61.0

    for forbidden_fc in (5, 6, 15, 16, 23):
        with pytest.raises(ReadOnlyProtocolViolationError):
            decode_modbus_holding_registers(regs, machine_id="M-001", function_code=forbidden_fc)


def test_s7_read_only_decoder_and_write_rejection() -> None:
    """Verify Siemens S7 DB100 read decoding and strict rejection of write or non-DB operations."""
    s7_db = {
        "DBW0_Status": 1,
        "DBD2_TotalCount": 2400,
        "DBD6_GoodCount": 2388,
        "DBD10_RejectCount": 12,
        "DBD14_CycleTimeMs": 4050.0,
        "DBD18_PowerKw": 19.25,
        "DBD22_CurrentA": 35.4,
        "DBD26_VoltageV": 386.0,
        "DBD30_PowerFactor": 0.89,
        "DBD34_TempC": 62.0,
    }
    decoded = decode_s7_db_payload(s7_db, machine_id="M-003", operation="READ_DB", area="DB")
    assert decoded["machine_id"] == "M-003"
    assert decoded["total_count"] == 2400
    assert decoded["good_count"] == 2388
    assert decoded["power_kw"] == 19.25

    with pytest.raises(ReadOnlyProtocolViolationError):
        decode_s7_db_payload(s7_db, machine_id="M-003", operation="WRITE_DB", area="DB")

    with pytest.raises(ReadOnlyProtocolViolationError):
        decode_s7_db_payload(s7_db, machine_id="M-003", operation="READ_DB", area="Q")


def test_protocol_api_endpoints_enforce_read_only() -> None:
    client = TestClient(app)
    saved_latest = dict(latest)
    saved_counts = dict(counts)
    try:
        regs = [1, 0, 1200, 0, 1195, 0, 5, 4000, 1750, 3200, 3850, (88 << 8) | 120]
        resp = client.post(
            "/api/v1/protocols/modbus/decode",
            headers=ENG_HEADERS,
            json={"machine_id": "M-001", "function_code": 3, "registers": regs},
        )
        assert resp.status_code == 200
        assert resp.json()["telemetry"]["total_count"] == 1200

        bad_resp = client.post(
            "/api/v1/protocols/modbus/decode",
            headers=ENG_HEADERS,
            json={"machine_id": "M-001", "function_code": 6, "registers": regs},
        )
        assert bad_resp.status_code == 403

        bad_s7 = client.post(
            "/api/v1/protocols/s7/decode",
            headers=ENG_HEADERS,
            json={"machine_id": "M-003", "operation": "WRITE_DB", "area": "DB", "fields": {"DBW0_Status": 1}},
        )
        assert bad_s7.status_code == 403
    finally:
        latest.clear()
        latest.update(saved_latest)
        counts.clear()
        counts.update(saved_counts)


def test_rbac_permissions_and_audit_trail() -> None:
    """Verify RBAC role matrix: operator cannot change OEE target or read audit logs; engineer/admin can."""
    client = TestClient(app)
    saved_cycle = runtime_settings["ideal_cycle_time_ms"]
    try:
        unauth = client.put("/api/v1/oee/target", json={"ideal_cycle_time_ms": 3800.0, "reason": "Unauthorized test"})
        assert unauth.status_code == 401

        op_forbidden = client.put(
            "/api/v1/oee/target",
            headers=OP_HEADERS,
            json={"ideal_cycle_time_ms": 3800.0, "reason": "Operator override attempt"},
        )
        assert op_forbidden.status_code == 403

        op_allowed = client.post(
            "/api/v1/downtime/annotate",
            headers=OP_HEADERS,
            json={"machine_id": "M-004", "reason_code": "MOLD_CLEANING", "note": "Routine 5m cleaning"},
        )
        assert op_allowed.status_code == 201

        eng_allowed = client.put(
            "/api/v1/oee/target",
            headers=ENG_HEADERS,
            json={"ideal_cycle_time_ms": 4000.0, "reason": "Calibrated shift standard"},
        )
        assert eng_allowed.status_code == 200
        assert eng_allowed.json()["ideal_cycle_time_ms"] == 4000.0

        op_audit = client.get("/api/v1/audit-logs", headers=OP_HEADERS)
        assert op_audit.status_code == 403

        mgr_audit = client.get("/api/v1/audit-logs?limit=10", headers=MGR_HEADERS)
        assert mgr_audit.status_code == 200
        logs = mgr_audit.json()["logs"]
        assert len(logs) >= 3
        outcomes = {entry["outcome"] for entry in logs}
        assert "DENIED_FORBIDDEN" in outcomes
        assert "ALLOWED" in outcomes
    finally:
        runtime_settings["ideal_cycle_time_ms"] = saved_cycle


def test_plc_stale_watchdog_and_mqtt_lwt() -> None:
    """Verify PLC timeout watchdog and MQTT LWT transition machines to DISCONNECTED (-1)."""
    saved_latest = dict(latest)
    try:
        latest.clear()
        t_old = datetime.now(timezone.utc) - timedelta(seconds=30)
        t_fresh = datetime.now(timezone.utc)
        latest["M-001"] = Telemetry(ts=t_old, machine_id="M-001", status=1, state_desc="RUNNING", power_kw=18.5)
        latest["M-002"] = Telemetry(ts=t_fresh, machine_id="M-002", status=1, state_desc="RUNNING", power_kw=17.2)

        # Watchdog marks M-001 stale (> 15s), keeps M-002 RUNNING
        stale = apply_stale_watchdog(timeout_sec=15.0)
        assert stale == ["M-001"]
        assert latest["M-001"].status == -1
        assert latest["M-001"].state_desc == "DISCONNECTED"
        assert latest["M-001"].power_kw == 0.0
        assert latest["M-002"].state_desc == "RUNNING"

        # LWT message marks remaining line l1 machines DISCONNECTED
        lwt_affected = handle_gateway_lwt({"event": "GATEWAY_LWT", "factory_id": "f1", "line_id": "l1", "machine_id": "ALL"})
        assert "M-002" in lwt_affected
        assert latest["M-002"].status == -1
        assert latest["M-002"].state_desc == "DISCONNECTED"
    finally:
        latest.clear()
        latest.update(saved_latest)


def test_commercial_financial_intelligence_and_roi_calculator() -> None:
    """Verify Commercial v1.0 financial engine, speed loss, ROI payback calculator, and Dynamics AX CSV export."""
    client = TestClient(app)
    saved_latest = dict(latest)
    try:
        t0 = datetime.now(timezone.utc)
        # M-002 running with speed loss (4600ms vs 4000ms ideal) and high temp (63.8C)
        latest["M-002"] = Telemetry(
            ts=t0,
            machine_id="M-002",
            status=1,
            state_desc="RUNNING",
            total_count=5000,
            good_count=4960,
            reject_count=40,
            cycle_time_ms=4600.0,
            power_kw=21.2,
            current_a=38.0,
            voltage_v=385.0,
            pf=0.88,
            temp_c=63.8,
        )
        # M-005 in IDLE drawing 5.8 kW heater power
        latest["M-005"] = Telemetry(
            ts=t0,
            machine_id="M-005",
            status=0,
            state_desc="IDLE",
            total_count=4200,
            good_count=4180,
            reject_count=20,
            cycle_time_ms=0.0,
            power_kw=5.8,
            current_a=11.0,
            voltage_v=385.0,
            pf=0.88,
            temp_c=61.0,
        )

        # 1. Commercial dashboard snapshot
        dash = client.get("/api/v1/dashboard/commercial")
        assert dash.status_code == 200
        payload = dash.json()
        assert payload["financial_kpis"]["total_shift_loss_egp"] > 0
        assert payload["financial_kpis"]["speed_loss_parts"] > 0
        assert len(payload["downtime_pareto"]) >= 3
        categories = {a["category"] for a in payload["alerts"]}
        assert "CYCLE_SLOWDOWN" in categories
        assert "HIGH_TEMPERATURE" in categories
        assert "IDLE_ENERGY_WASTE" in categories

        # 2. Interactive B2B ROI Calculator
        roi_resp = client.post(
            "/api/v1/roi/calculate",
            json={
                "machines_count": 10,
                "unplanned_downtime_hours_month": 35.0,
                "downtime_hour_cost_egp": 6500.0,
                "idle_power_kw": 30.0,
                "idle_hours_month": 40.0,
                "electricity_tariff_egp": 2.65,
                "engineers_count": 3,
                "engineer_monthly_salary_egp": 10000.0,
            },
        )
        assert roi_resp.status_code == 200
        roi_data = roi_resp.json()
        assert roi_data["savings_breakdown_monthly_egp"]["total_monthly_savings_egp"] > 40000
        assert 3.0 <= roi_data["roi_metrics"]["payback_period_months"] <= 5.0

        # 3. Dynamics AX Shift CSV Export
        csv_resp = client.get("/api/v1/reports/shift.csv")
        assert csv_resp.status_code == 200
        assert "AX-WO-26102" in csv_resp.text
    finally:
        latest.clear()
        latest.update(saved_latest)


def test_enterprise_11_modules_erp_cmms_control_and_ai() -> None:
    """Verify Enterprise v2.0 11-module suite: Universal ERP connectors, CMMS, Safety Interlocks, and AI Assistant."""
    client = TestClient(app)
    saved_latest = dict(latest)
    try:
        t0 = datetime.now(timezone.utc)
        latest["M-001"] = Telemetry(
            ts=t0,
            machine_id="M-001",
            status=1,
            state_desc="RUNNING",
            total_count=6000,
            good_count=5970,
            reject_count=30,
            cycle_time_ms=4020.0,
            power_kw=18.4,
            current_a=33.1,
            voltage_v=385.0,
            pf=0.88,
            temp_c=59.2,
        )

        # 1. Full Enterprise Suite Payload
        suite_resp = client.get("/api/v1/enterprise/suite")
        assert suite_resp.status_code == 200
        suite = suite_resp.json()
        assert suite["platform_version"] == "2.0.0-Enterprise"
        assert len(suite["integrations"]["erp_connectors"]) >= 9
        erp_types = {c["erp_type"] for c in suite["integrations"]["erp_connectors"]}
        for expected_erp in ("Odoo", "ERPNext", "SAP", "Oracle", "Microsoft Dynamics", "Infor", "Sage"):
            assert expected_erp in erp_types

        # 2. Universal ERP Connector registration & fault-tolerant sync
        new_erp = client.post(
            "/api/v1/integrations/erp",
            headers=ENG_HEADERS,
            json={
                "erp_type": "Odoo",
                "display_name": "Odoo 18 Production MRP",
                "endpoint_url": "https://odoo.plant.local/jsonrpc",
                "auth_mode": "API Key",
                "sync_schedule": "Every 10m",
            },
        )
        assert new_erp.status_code == 201
        conn_id = new_erp.json()["connector"]["conn_id"]

        sync_resp = client.post(f"/api/v1/integrations/erp/{conn_id}/sync", headers=ENG_HEADERS)
        assert sync_resp.status_code == 200
        assert sync_resp.json()["sync_log"]["status"] == "SUCCESS"

        # 3. Industrial Control Center Safety Interlock enforcement (PLC_START must be blocked)
        ctrl_resp = client.post(
            "/api/v1/control/command",
            headers=ENG_HEADERS,
            json={
                "machine_id": "M-001",
                "command_type": "PLC_START",
                "target_parameter": "CPU_RUN_COIL",
                "requested_value": "1",
            },
        )
        assert ctrl_resp.status_code == 200
        assert ctrl_resp.json()["command"]["status"] == "BLOCKED_BY_SAFETY_INTERLOCK"

        # 4. CMMS Work Order creation (requires maintenance_tech or system_admin role)
        cmms_resp = client.post(
            "/api/v1/cmms/work-orders",
            headers=ADMIN_HEADERS,
            json={
                "machine_id": "M-002",
                "maintenance_type": "PREVENTIVE",
                "priority": "HIGH",
                "title_ar": "فحص مبادل التبريد وضغط طلمبة الهيدروليك",
                "assigned_tech": "م. طارق حسن",
                "estimated_cost_egp": 1500.0,
            },
        )
        assert cmms_resp.status_code == 201

        # 5. AI Industrial Assistant real-data query
        ai_resp = client.post("/api/v1/ai/ask", json={"question": "ما سبب انخفاض OEE وأكثر ماكينة تستهلك كهرباء؟"})
        assert ai_resp.status_code == 200
        assert "PostgreSQL" in ai_resp.json()["data_source"]
    finally:
        latest.clear()
        latest.update(saved_latest)
