"""Phase 3A Security & Reliability Closure Tests (Real PostgreSQL).

Proves all 5 closure review points against live PostgreSQL:
1. Login lockout transaction commits failed_login_attempts & locked_until and expires properly.
2. PostgreSQL-backed IP rate limiting works across multiple worker instances / restarts and recovers.
3. Strict branch data isolation across two branches (f1 vs f2) on reads and writes.
4. Database failure handling differentiates DB outage (HTTP 503 / DatabaseUnavailableError) from empty results.
5. Atomic first-admin bootstrap under concurrent threads allows strictly one winner.
"""
from __future__ import annotations

import os
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.auth import (
    BootstrapAlreadyInitializedError,
    DatabaseIpRateLimiter,
    MAX_FAILED_LOGINS,
    login_ip_limiter,
)
from app.db import DatabaseUnavailableError, db_connection, is_db_configured
from app.main import app, auth_store, commercial, enterprise, latest, repo


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Requested-With": "SmartFactory"}


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_login_lockout_persists_and_expires() -> None:
    """Verify failed_login_attempts & locked_until COMMIT in PostgreSQL (no rollback) and expire cleanly."""
    client = TestClient(app)
    suffix = secrets.token_hex(4)
    uname = f"lockout_{suffix}"
    pw = f"LockPass!{suffix}1"
    created = auth_store.create_user(username=uname, full_name="Lockout Test", role="operator", password=pw)
    login_ip_limiter.clear("testclient")

    try:
        # 1..(MAX_FAILED_LOGINS - 1) wrong attempts -> 401 and counter MUST persist in DB
        for expected_attempt in range(1, MAX_FAILED_LOGINS):
            resp = client.post("/api/v1/auth/login", json={"username": uname, "password": "wrong-password"})
            assert resp.status_code == 401
            u = auth_store.get_user_by_id(created["id"])
            assert u is not None
            assert u["failed_login_attempts"] == expected_attempt
            assert u["locked_until"] is None

        # Final wrong attempt triggers lockout -> 429 and locked_until persisted
        locked_resp = client.post("/api/v1/auth/login", json={"username": uname, "password": "wrong-password"})
        assert locked_resp.status_code == 429
        u_locked = auth_store.get_user_by_id(created["id"])
        assert u_locked is not None
        assert u_locked["failed_login_attempts"] == MAX_FAILED_LOGINS
        assert u_locked["locked_until"] is not None

        # Even CORRECT password must be rejected with 429 while locked
        blocked_valid = client.post("/api/v1/auth/login", json={"username": uname, "password": pw})
        assert blocked_valid.status_code == 429

        # Expire lock in PostgreSQL -> login succeeds and resets failed_login_attempts to 0
        with db_connection(as_dict=False) as conn:
            conn.execute(
                "UPDATE users SET locked_until = %s WHERE id = %s",
                (datetime.now(timezone.utc) - timedelta(seconds=5), created["id"]),
            )
        login_ip_limiter.clear("testclient")
        ok = client.post("/api/v1/auth/login", json={"username": uname, "password": pw})
        assert ok.status_code == 200
        u_after = auth_store.get_user_by_id(created["id"])
        assert u_after is not None
        assert u_after["failed_login_attempts"] == 0
        assert u_after["locked_until"] is None
    finally:
        login_ip_limiter.clear("testclient")
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM users WHERE id = %s", (created["id"],))


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_db_ip_rate_limiter_multi_worker_and_recovery() -> None:
    """Verify PostgreSQL-backed IP limiter shares state across worker instances and recovers after window."""
    test_ip = f"10.99.{secrets.randbelow(200)}.{secrets.randbelow(200)}"
    worker_a = DatabaseIpRateLimiter(max_attempts=3, window_seconds=60)
    worker_b = DatabaseIpRateLimiter(max_attempts=3, window_seconds=60)
    worker_a.clear(test_ip)

    try:
        assert worker_b.is_limited(test_ip) is False
        worker_a.record_failure(test_ip)
        worker_a.record_failure(test_ip)
        assert worker_b.is_limited(test_ip) is False
        worker_a.record_failure(test_ip)
        # Worker B (separate instance / post-restart) sees limit immediately via PostgreSQL
        assert worker_b.is_limited(test_ip) is True

        # Age timestamps beyond window -> recovery works
        with db_connection(as_dict=False) as conn:
            conn.execute(
                "UPDATE login_rate_limits SET attempted_at = %s WHERE ip_address = %s",
                (datetime.now(timezone.utc) - timedelta(seconds=120), test_ip),
            )
        assert worker_b.is_limited(test_ip) is False
    finally:
        worker_a.clear(test_ip)


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_branch_data_isolation_across_two_branches() -> None:
    """Verify users on branch f2 cannot read or modify branch f1 users, CMMS, work orders, ERP, or audit logs."""
    client = TestClient(app)
    suffix = secrets.token_hex(4)

    # Ensure branch f2 exists in PostgreSQL
    with db_connection(as_dict=False) as conn:
        conn.execute(
            """
            INSERT INTO branches (branch_id, factory_id, site_id, node_id, name_ar, name_en, is_local, active)
            VALUES ('f2', 'f2', 's2', 'edge-node-f2', 'فرع اختبار f2', 'Test Branch f2', FALSE, TRUE)
            ON CONFLICT (branch_id) DO NOTHING
            """
        )

    pw = f"BranchPass!{suffix}9"
    u_f1 = auth_store.create_user(username=f"adm_f1_{suffix}", full_name="F1 Admin", role="system_admin", password=pw, branch_id="f1", scope="branch")
    u_f2 = auth_store.create_user(username=f"adm_f2_{suffix}", full_name="F2 Admin", role="system_admin", password=pw, branch_id="f2", scope="branch")

    tok_f1, _, _ = auth_store.authenticate_and_create_session(username=u_f1["username"], password=pw)
    tok_f2, _, _ = auth_store.authenticate_and_create_session(username=u_f2["username"], password=pw)
    h_f1 = _bearer(tok_f1)
    h_f2 = _bearer(tok_f2)

    created_cmms_ids: list[int] = []
    created_erp_ids: list[str] = []
    created_wo_machines: list[str] = []

    try:
        # 1. User listing isolation
        f2_users = client.get("/api/v1/users", headers=h_f2)
        assert f2_users.status_code == 200
        f2_usernames = {u["username"] for u in f2_users.json()["users"]}
        assert u_f2["username"] in f2_usernames
        assert u_f1["username"] not in f2_usernames

        # 2. Cross-branch user creation & modification blocked (403)
        cross_create = client.post(
            "/api/v1/users",
            headers=h_f2,
            json={"username": f"x_{suffix}", "full_name": "Cross", "role": "operator", "password": pw, "branch_id": "f1", "scope": "branch"},
        )
        assert cross_create.status_code == 403
        cross_global = client.post(
            "/api/v1/users",
            headers=h_f2,
            json={"username": f"g_{suffix}", "full_name": "Global", "role": "operator", "password": pw, "branch_id": "f2", "scope": "global"},
        )
        assert cross_global.status_code == 403
        cross_patch = client.patch(f"/api/v1/users/{u_f1['id']}", headers=h_f2, json={"is_active": False})
        assert cross_patch.status_code == 403

        # 3. CMMS cross-branch isolation
        cmms_f1 = client.post("/api/v1/cmms/work-orders", headers=h_f1, json={"machine_id": "M-001", "title_ar": f"صيانة فرع f1 {suffix}"})
        assert cmms_f1.status_code == 201
        cmms_f1_id = cmms_f1.json()["work_order"]["id"]
        created_cmms_ids.append(cmms_f1_id)

        cmms_f2_update_f1 = client.put(f"/api/v1/cmms/work-orders/{cmms_f1_id}/status", headers=h_f2, json={"status": "COMPLETED"})
        assert cmms_f2_update_f1.status_code == 403

        # 4. Work Order composite (branch_id, machine_id) isolation: f2 updating same machine_id MUST NOT touch f1
        m_code = f"M-F1-{suffix}"
        created_wo_machines.append(m_code)
        wo_f1 = client.put(
            f"/api/v1/work-orders/{m_code}",
            headers=h_f1,
            json={"order_code": f"WO-F1-{suffix}", "product_name": "Branch F1 Product", "target_qty": 5000},
        )
        assert wo_f1.status_code == 200
        wo_f2 = client.put(
            f"/api/v1/work-orders/{m_code}",
            headers=h_f2,
            json={"order_code": f"WO-F2-{suffix}", "product_name": "Branch F2 Product", "target_qty": 1000},
        )
        assert wo_f2.status_code == 200
        # Verify f1's row was NOT modified or hijacked by f2
        f1_row = repo.get_work_order(m_code, branch_id="f1")
        f2_row = repo.get_work_order(m_code, branch_id="f2")
        assert f1_row is not None and f1_row["order_code"] == f"WO-F1-{suffix}" and f1_row["branch_id"] == "f1"
        assert f2_row is not None and f2_row["order_code"] == f"WO-F2-{suffix}" and f2_row["branch_id"] == "f2"

        # 5. ERP Connector cross-branch isolation
        erp_id = f"erp-f1-{suffix}"
        created_erp_ids.append(erp_id)
        erp_f1 = client.post(
            "/api/v1/integrations/erp",
            headers=h_f1,
            json={"conn_id": erp_id, "erp_type": "Odoo", "display_name": "F1 Odoo", "endpoint_url": "https://f1.local/rpc"},
        )
        assert erp_f1.status_code == 201
        assert client.post(f"/api/v1/integrations/erp/{erp_id}/sync", headers=h_f2).status_code == 403

        # 6. Enterprise suite & audit logs isolation: f2 sees zero f1 CMMS/ERP/audit records
        f2_suite = client.get("/api/v1/enterprise/suite", headers=h_f2)
        assert f2_suite.status_code == 200
        suite_body = f2_suite.json()
        assert all(o.get("branch_id") == "f2" for o in suite_body["cmms"]["work_orders"])
        assert all(c.get("branch_id") == "f2" for c in suite_body["integrations"]["erp_connectors"])
        assert all(ev.get("branch_id") == "f2" for ev in suite_body["alarms_center"]["event_logs"])
    finally:
        with db_connection(as_dict=False) as conn:
            for cid in created_cmms_ids:
                conn.execute("DELETE FROM cmms_work_orders WHERE id = %s", (cid,))
            for eid in created_erp_ids:
                conn.execute("DELETE FROM erp_connections WHERE conn_id = %s", (eid,))
            for mc in created_wo_machines:
                conn.execute("DELETE FROM work_orders WHERE machine_id = %s", (mc,))
            conn.execute("DELETE FROM users WHERE id IN (%s, %s)", (u_f1["id"], u_f2["id"]))


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_database_outage_returns_503_on_reads_and_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify PostgreSQL outage raises DatabaseUnavailableError (and HTTP 503) instead of silent empty/success."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://bad:bad@127.0.0.1:59999/unavailable")

    with pytest.raises(DatabaseUnavailableError):
        repo.load_work_orders()

    with pytest.raises(DatabaseUnavailableError):
        repo.load_cmms_orders()

    with pytest.raises(DatabaseUnavailableError):
        commercial.add_downtime_event(machine_id="M-001", reason_code="MOLD_CHANGE", duration_min=5, actor="tester")

    with pytest.raises(DatabaseUnavailableError):
        enterprise.create_cmms_order({"machine_id": "M-001", "title_ar": "يجب أن يفشل عند انقطاع القاعدة"})

    client = TestClient(app)
    resp = client.get("/api/v1/auth/status")
    assert resp.status_code == 503
    assert "unavailable" in resp.json()["detail"].lower()
    # Ensure no credentials or connection strings leak in error body
    assert "59999" not in resp.text
    assert "bad:bad" not in resp.text


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_concurrent_bootstrap_allows_strictly_one_admin() -> None:
    """Verify PostgreSQL advisory lock guarantees exactly ONE winner under concurrent bootstrap requests."""
    # Back up existing users count; run only when table can be safely tested in isolation
    with db_connection() as conn:
        existing_cnt = int(conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"])
    if existing_cnt > 0:
        # Verify already-initialized bootstrap raises BootstrapAlreadyInitializedError atomically
        with pytest.raises(BootstrapAlreadyInitializedError):
            auth_store.bootstrap_first_admin(
                username="race_admin",
                full_name="Race Admin",
                password="StrongPassword!123",
            )
        return

    barrier = threading.Barrier(6)
    outcomes: list[str] = []
    lock = threading.Lock()
    suffix = secrets.token_hex(3)

    def worker(idx: int) -> None:
        barrier.wait()
        try:
            auth_store.bootstrap_first_admin(
                username=f"boot_{idx}_{suffix}",
                full_name=f"Bootstrap Admin {idx}",
                password=f"BootPass!{suffix}99",
            )
            with lock:
                outcomes.append("CREATED")
        except BootstrapAlreadyInitializedError:
            with lock:
                outcomes.append("CONFLICT")

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(worker, i) for i in range(6)]
            for f in futs:
                f.result()
        assert outcomes.count("CREATED") == 1
        assert outcomes.count("CONFLICT") == 5
        with db_connection() as conn:
            cnt = int(conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"])
        assert cnt == 1
    finally:
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM users WHERE username LIKE %s", (f"boot_%_{suffix}",))
