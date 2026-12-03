from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, hash_password, login_ip_limiter, verify_password
from app.db import is_db_configured
from app.main import (
    Telemetry,
    app,
    apply_stale_watchdog,
    auth_store,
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


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Requested-With": "SmartFactory"}


@pytest.fixture(scope="module")
def role_tokens() -> dict[str, str]:
    """Create temporary test users in PostgreSQL, yield live Bearer tokens, and clean up afterwards."""
    if not is_db_configured():
        pytest.skip("DATABASE_URL not configured for integration tests")

    from app.db import db_connection

    suffix = secrets.token_hex(4)
    tokens: dict[str, str] = {}
    created_ids: list[int] = []
    for role in ("operator", "maintenance_tech", "production_eng", "plant_manager", "system_admin"):
        uname = f"test_{role}_{suffix}"
        pw = f"TestPass!{suffix}99"
        u = auth_store.create_user(
            username=uname,
            full_name=f"Test {role}",
            role=role,
            password=pw,
            branch_id="f1",
            scope="branch",
            is_active=True,
        )
        created_ids.append(u["id"])
        raw_token, _, _ = auth_store.authenticate_and_create_session(
            username=uname,
            password=pw,
            ip_address="127.0.0.1",
            user_agent="pytest",
        )
        tokens[role] = raw_token
    try:
        yield tokens
    finally:
        with db_connection(as_dict=False) as conn:
            for uid in created_ids:
                conn.execute("DELETE FROM users WHERE id = %s", (uid,))


def test_password_hashing_scrypt_roundtrip() -> None:
    hashed = hash_password("StrongFactory#2026")
    assert hashed.startswith("scrypt$")
    assert verify_password("StrongFactory#2026", hashed) is True
    assert verify_password("WrongPassword", hashed) is False
    with pytest.raises(ValueError):
        hash_password("short")


def test_oee_reconciliation_single_snapshot_apq() -> None:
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


def test_modbus_and_s7_read_only_decoders() -> None:
    regs = [1, 0, 1500, 0, 1490, 0, 10, 4100, 1850, 3420, 3850, (88 << 8) | 122]
    decoded = decode_modbus_holding_registers(regs, machine_id="M-001", function_code=3)
    assert decoded["total_count"] == 1500
    assert decoded["power_kw"] == 18.5
    for forbidden_fc in (5, 6, 15, 16, 23):
        with pytest.raises(ReadOnlyProtocolViolationError):
            decode_modbus_holding_registers(regs, machine_id="M-001", function_code=forbidden_fc)

    s7 = decode_s7_db_payload({"DBW0_Status": 1, "DBD2_TotalCount": 2400, "DBD6_GoodCount": 2388, "DBD10_RejectCount": 12}, machine_id="M-003")
    assert s7["total_count"] == 2400
    with pytest.raises(ReadOnlyProtocolViolationError):
        decode_s7_db_payload({}, machine_id="M-003", operation="WRITE_DB", area="DB")
    with pytest.raises(ReadOnlyProtocolViolationError):
        decode_s7_db_payload({}, machine_id="M-003", operation="READ_DB", area="Q")


def test_plc_stale_watchdog_and_mqtt_lwt() -> None:
    saved_latest = dict(latest)
    try:
        latest.clear()
        latest["M-001"] = Telemetry(ts=datetime.now(timezone.utc) - timedelta(seconds=30), machine_id="M-001", status=1, state_desc="RUNNING", power_kw=18.5)
        latest["M-002"] = Telemetry(ts=datetime.now(timezone.utc), machine_id="M-002", status=1, state_desc="RUNNING", power_kw=17.2)
        stale = apply_stale_watchdog(timeout_sec=15.0)
        assert stale == ["M-001"]
        assert latest["M-001"].status == -1
        lwt_affected = handle_gateway_lwt({"event": "GATEWAY_LWT", "factory_id": "f1", "line_id": "l1", "machine_id": "ALL"})
        assert "M-002" in lwt_affected
        assert latest["M-002"].status == -1
    finally:
        latest.clear()
        latest.update(saved_latest)


def test_deny_by_default_unauthenticated_access_blocked() -> None:
    """Every protected API and WebSocket must reject unauthenticated requests."""
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/auth/status").status_code == 200

    for method, path in (
        ("GET", "/api/v1/auth/me"),
        ("GET", "/api/v1/enterprise/suite"),
        ("GET", "/api/v1/dashboard/commercial"),
        ("GET", "/api/v1/machines"),
        ("GET", "/api/v1/summary"),
        ("GET", "/api/v1/reports/shift.csv"),
        ("GET", "/api/v1/audit-logs"),
        ("GET", "/api/v1/users"),
        ("POST", "/api/v1/telemetry"),
        ("POST", "/api/v1/alerts/ALT-M-001-FAULT/ack"),
        ("POST", "/api/v1/ai/ask"),
    ):
        resp = client.request(method, path, json={"machine_id": "M-001", "question": "test"} if method == "POST" else None)
        assert resp.status_code == 401, f"Expected 401 for unauthenticated {method} {path}, got {resp.status_code}"


def test_login_logout_csrf_and_lockout_lifecycle() -> None:
    if not is_db_configured():
        pytest.skip("DATABASE_URL not configured")
    client = TestClient(app)
    suffix = secrets.token_hex(4)
    uname = f"lifecycle_{suffix}"
    pw = f"ValidPass!{suffix}1"
    created = auth_store.create_user(username=uname, full_name="Lifecycle User", role="operator", password=pw)

    try:
        # 1. Invalid password -> 401
        bad = client.post("/api/v1/auth/login", json={"username": uname, "password": "wrong"})
        assert bad.status_code == 401

        # 2. Valid login -> sets HttpOnly cookie
        login_ip_limiter.clear("testclient")
        ok = client.post("/api/v1/auth/login", json={"username": uname, "password": pw})
        assert ok.status_code == 200
        assert ok.json()["user"]["username"] == uname
        assert "sf_session" in ok.cookies

        # 3. Authenticated GET works with cookie
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["user"]["role"] == "operator"

        # 4. Cookie-authenticated POST WITHOUT CSRF header -> 403
        csrf_fail = client.post("/api/v1/alerts/ALT-TEST-1/ack")
        assert csrf_fail.status_code == 403

        # 5. Cookie-authenticated POST WITH CSRF header -> 200
        csrf_ok = client.post("/api/v1/alerts/ALT-TEST-1/ack", headers={"X-Requested-With": "SmartFactory"})
        assert csrf_ok.status_code == 200

        # 6. Logout revokes session -> subsequent /me returns 401
        lo = client.post("/api/v1/auth/logout", headers={"X-Requested-With": "SmartFactory"})
        assert lo.status_code == 200
        after = client.get("/api/v1/auth/me")
        assert after.status_code == 401
    finally:
        from app.db import db_connection
        login_ip_limiter.clear("testclient")
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM users WHERE id = %s", (created["id"],))


def test_rbac_matrix_and_audit_leak_closed(role_tokens: dict[str, str]) -> None:
    client = TestClient(app)
    op = _bearer(role_tokens["operator"])
    maint = _bearer(role_tokens["maintenance_tech"])
    eng = _bearer(role_tokens["production_eng"])
    mgr = _bearer(role_tokens["plant_manager"])
    admin = _bearer(role_tokens["system_admin"])

    # Operator can read suite, but MUST NOT receive audit logs (closes Phase 1 leak)
    op_suite = client.get("/api/v1/enterprise/suite", headers=op)
    assert op_suite.status_code == 200
    assert op_suite.json()["alarms_center"]["event_logs"] == []

    # Operator cannot read /audit-logs, cannot change OEE target, cannot manage users
    assert client.get("/api/v1/audit-logs", headers=op).status_code == 403
    assert client.put("/api/v1/oee/target", headers=op, json={"ideal_cycle_time_ms": 3900.0, "reason": "No perm"}).status_code == 403
    assert client.get("/api/v1/users", headers=op).status_code == 403
    assert client.post("/api/v1/cmms/work-orders", headers=op, json={"machine_id": "M-001", "title_ar": "غير مصرح"}).status_code == 403

    # Operator CAN annotate downtime
    dt_resp = client.post("/api/v1/downtime/annotate", headers=op, json={"machine_id": "M-004", "reason_code": "MOLD_CHANGE", "duration_min": 10, "note": "Shift test"})
    assert dt_resp.status_code == 201

    # Maintenance tech CAN create CMMS order, CANNOT configure OEE or manage users
    cmms_resp = client.post("/api/v1/cmms/work-orders", headers=maint, json={"machine_id": "M-002", "maintenance_type": "PREVENTIVE", "priority": "HIGH", "title_ar": "اختبار صيانة وقائية"})
    assert cmms_resp.status_code == 201
    assert client.put("/api/v1/oee/target", headers=maint, json={"ideal_cycle_time_ms": 3900.0, "reason": "No perm"}).status_code == 403

    # Production engineer CAN configure OEE & decode read-only protocols, PLC write still BLOCKED
    assert client.put("/api/v1/oee/target", headers=eng, json={"ideal_cycle_time_ms": 4000.0, "reason": "Calibrated"}).status_code == 200
    ctrl = client.post("/api/v1/control/command", headers=eng, json={"machine_id": "M-001", "command_type": "PLC_START", "target_parameter": "COIL", "requested_value": "1"})
    assert ctrl.status_code == 200
    assert ctrl.json()["command"]["status"] == "BLOCKED_BY_SAFETY_INTERLOCK"
    regs = [1, 0, 1200, 0, 1195, 0, 5, 4000, 1750, 3200, 3850, (88 << 8) | 120]
    assert client.post("/api/v1/protocols/modbus/decode", headers=eng, json={"machine_id": "M-001", "function_code": 6, "registers": regs}).status_code == 403

    # Plant manager CAN read audit logs, CANNOT manage users
    assert client.get("/api/v1/audit-logs?limit=10", headers=mgr).status_code == 200
    assert client.get("/api/v1/users", headers=mgr).status_code == 403

    # System admin CAN list users
    users_resp = client.get("/api/v1/users", headers=admin)
    assert users_resp.status_code == 200
    assert len(users_resp.json()["users"]) >= 5
