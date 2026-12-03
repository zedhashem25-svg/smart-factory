"""Phase 3A Final Hardening Tests (Real PostgreSQL + True Multi-Process Verification).

Verifies:
1. Complete repository-level branch isolation with composite (branch_id, id) PKs:
   - Identical machine_id & conn_id across two branches (f1 & f2) without conflict or branch_id hijack.
   - Repository-level get/update isolation for work_orders, cmms_work_orders, erp_connections, users, and settings.
2. Atomic PostgreSQL IP rate limiting:
   - Concurrent burst from same IP never exceeds max_attempts.
   - Independent IP addresses are unaffected.
   - True multi-process concurrency across 2 separate OS Python processes against PostgreSQL 16.
   - Recovery after sliding window expiration.
"""
from __future__ import annotations

import json
import secrets
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from app.auth import DatabaseIpRateLimiter
from app.db import db_connection, is_db_configured
from app.main import auth_store, repo


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_composite_branch_keys_identical_machine_id_and_no_hijack() -> None:
    """Two branches with identical machine_id/conn_id/setting coexist cleanly and cannot hijack each other."""
    suffix = secrets.token_hex(4)
    shared_machine = f"M-SHARED-{suffix}"
    shared_conn = f"erp-shared-{suffix}"
    shared_setting = f"test_setting_{suffix}"

    with db_connection(as_dict=False) as conn:
        conn.execute(
            """
            INSERT INTO branches (branch_id, factory_id, site_id, node_id, name_ar, name_en, is_local, active)
            VALUES ('f2', 'f2', 's2', 'edge-node-f2', 'فرع f2', 'Branch f2', FALSE, TRUE)
            ON CONFLICT (branch_id) DO NOTHING
            """
        )

    pw = f"HardPass!{suffix}9"
    u_f1 = auth_store.create_user(username=f"h_f1_{suffix}", full_name="H F1", role="system_admin", password=pw, branch_id="f1")
    u_f2 = auth_store.create_user(username=f"h_f2_{suffix}", full_name="H F2", role="system_admin", password=pw, branch_id="f2")
    cmms_f1 = repo.insert_cmms_order(
        {
            "wo_number": f"CMMS-F1-{suffix}",
            "machine_id": shared_machine,
            "maintenance_type": "PREVENTIVE",
            "priority": "HIGH",
            "title_ar": "صيانة f1",
            "title_en": "PM f1",
            "assigned_tech": "Tech 1",
            "status": "OPEN",
            "trigger_rule": "Test",
            "estimated_cost_egp": 500.0,
            "spare_parts": "",
            "scheduled_date": "2026-12-03",
        },
        branch_id="f1",
    )

    try:
        # 1. Identical machine_id in f1 and f2
        repo.upsert_work_order(
            {
                "machine_id": shared_machine,
                "order_code": f"ORD-F1-{suffix}",
                "product_name": "Product F1",
                "target_qty": 5000,
                "ideal_cycle_ms": 4000.0,
                "unit_value_egp": 3.5,
                "downtime_hour_cost_egp": 6000.0,
            },
            branch_id="f1",
        )
        repo.upsert_work_order(
            {
                "machine_id": shared_machine,
                "order_code": f"ORD-F2-{suffix}",
                "product_name": "Product F2",
                "target_qty": 9000,
                "ideal_cycle_ms": 3800.0,
                "unit_value_egp": 4.2,
                "downtime_hour_cost_egp": 7000.0,
            },
            branch_id="f2",
        )

        # Updating f2's row must NOT touch f1's row or change either branch_id
        repo.upsert_work_order(
            {
                "machine_id": shared_machine,
                "order_code": f"ORD-F2-UPDATED-{suffix}",
                "product_name": "Product F2 v2",
                "target_qty": 9500,
                "ideal_cycle_ms": 3800.0,
                "unit_value_egp": 4.2,
                "downtime_hour_cost_egp": 7000.0,
            },
            branch_id="f2",
        )

        r_f1 = repo.get_work_order(shared_machine, branch_id="f1")
        r_f2 = repo.get_work_order(shared_machine, branch_id="f2")
        assert r_f1 is not None and r_f1["branch_id"] == "f1" and r_f1["order_code"] == f"ORD-F1-{suffix}"
        assert r_f2 is not None and r_f2["branch_id"] == "f2" and r_f2["order_code"] == f"ORD-F2-UPDATED-{suffix}"

        # 2. Identical ERP conn_id in f1 and f2
        repo.upsert_erp_connector(
            {"conn_id": shared_conn, "erp_type": "Odoo", "display_name": "Odoo F1", "endpoint_url": "https://f1.local", "auth_mode": "Key"},
            branch_id="f1",
        )
        repo.upsert_erp_connector(
            {"conn_id": shared_conn, "erp_type": "ERPNext", "display_name": "ERPNext F2", "endpoint_url": "https://f2.local", "auth_mode": "Token"},
            branch_id="f2",
        )
        c_f1 = repo.get_erp_connector(shared_conn, branch_id="f1")
        c_f2 = repo.get_erp_connector(shared_conn, branch_id="f2")
        assert c_f1 is not None and c_f1["erp_type"] == "Odoo" and c_f1["branch_id"] == "f1"
        assert c_f2 is not None and c_f2["erp_type"] == "ERPNext" and c_f2["branch_id"] == "f2"

        # 3. Identical setting key in f1 and f2
        repo.set_setting(shared_setting, {"val": "f1"}, updated_by="u1", branch_id="f1")
        repo.set_setting(shared_setting, {"val": "f2"}, updated_by="u2", branch_id="f2")
        assert repo.get_setting(shared_setting, branch_id="f1") == {"val": "f1"}
        assert repo.get_setting(shared_setting, branch_id="f2") == {"val": "f2"}

        # 4. Repository-level CMMS & User cross-branch read/update strictly blocked
        assert repo.get_cmms_order(cmms_f1["id"], branch_id="f2") is None
        assert repo.update_cmms_status(cmms_f1["id"], "COMPLETED", branch_id="f2") is None
        assert repo.get_cmms_order(cmms_f1["id"], branch_id="f1")["status"] == "OPEN"

        assert auth_store.get_user_by_id(u_f1["id"], branch_id="f2") is None
        assert auth_store.update_user(u_f1["id"], is_active=False, required_branch_id="f2") is None
        # Updating own branch user cannot alter branch_id when required_branch_id is set
        u_f1_upd = auth_store.update_user(u_f1["id"], full_name="H F1 Renamed", branch_id="f2", required_branch_id="f1")
        assert u_f1_upd is not None and u_f1_upd["branch_id"] == "f1"
    finally:
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM work_orders WHERE machine_id = %s", (shared_machine,))
            conn.execute("DELETE FROM erp_connections WHERE conn_id = %s", (shared_conn,))
            conn.execute("DELETE FROM system_settings WHERE key = %s", (shared_setting,))
            conn.execute("DELETE FROM cmms_work_orders WHERE id = %s", (cmms_f1["id"],))
            conn.execute("DELETE FROM users WHERE id IN (%s, %s)", (u_f1["id"], u_f2["id"]))


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_atomic_ip_rate_limiter_concurrent_burst_and_ip_independence() -> None:
    """12 concurrent threads hitting the same IP allow strictly max_attempts (5); other IPs remain unaffected."""
    ip_a = f"10.200.{secrets.randbelow(200)}.{secrets.randbelow(200)}"
    ip_b = f"10.201.{secrets.randbelow(200)}.{secrets.randbelow(200)}"
    limiter = DatabaseIpRateLimiter(max_attempts=5, window_seconds=120)
    limiter.clear(ip_a)
    limiter.clear(ip_b)

    barrier = threading.Barrier(12)
    results: list[bool] = []
    lock = threading.Lock()

    def hit_ip_a() -> None:
        barrier.wait()
        allowed = limiter.consume_if_allowed(ip_a)
        with lock:
            results.append(allowed)

    try:
        with ThreadPoolExecutor(max_workers=12) as pool:
            futs = [pool.submit(hit_ip_a) for _ in range(12)]
            for f in futs:
                f.result()

        assert results.count(True) == 5, f"Expected strictly 5 allowed, got {results.count(True)}"
        assert results.count(False) == 7

        # Independent IP B must NOT be rate-limited
        assert limiter.consume_if_allowed(ip_b) is True

        # Age timestamps beyond window -> IP A recovers cleanly
        with db_connection(as_dict=False) as conn:
            conn.execute(
                "UPDATE login_rate_limits SET attempted_at = %s WHERE ip_address = %s",
                (datetime.now(timezone.utc) - timedelta(seconds=180), ip_a),
            )
        assert limiter.consume_if_allowed(ip_a) is True
    finally:
        limiter.clear(ip_a)
        limiter.clear(ip_b)


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_atomic_ip_rate_limiter_across_two_separate_os_processes() -> None:
    """Spawn 2 genuinely separate OS Python processes hammering the same IP concurrently against PostgreSQL."""
    shared_ip = f"10.222.{secrets.randbelow(200)}.{secrets.randbelow(200)}"
    limiter = DatabaseIpRateLimiter(max_attempts=6, window_seconds=120)
    limiter.clear(shared_ip)

    start_at = time.time() + 0.6
    worker_code = (
        "import json, sys, time; "
        "from app.auth import DatabaseIpRateLimiter; "
        "ip, start_at = sys.argv[1], float(sys.argv[2]); "
        "lim = DatabaseIpRateLimiter(max_attempts=6, window_seconds=120); "
        "delay = start_at - time.time(); "
        "time.sleep(max(delay, 0)); "
        "res = [lim.consume_if_allowed(ip) for _ in range(10)]; "
        "print(json.dumps({'allowed': res.count(True), 'blocked': res.count(False)}))"
    )

    try:
        p1 = subprocess.Popen(
            [sys.executable, "-c", worker_code, shared_ip, str(start_at)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        p2 = subprocess.Popen(
            [sys.executable, "-c", worker_code, shared_ip, str(start_at)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        out1, err1 = p1.communicate(timeout=20)
        out2, err2 = p2.communicate(timeout=20)
        assert p1.returncode == 0, f"Process 1 failed: {err1}"
        assert p2.returncode == 0, f"Process 2 failed: {err2}"

        r1 = json.loads(out1.strip())
        r2 = json.loads(out2.strip())
        total_allowed = r1["allowed"] + r2["allowed"]
        total_blocked = r1["blocked"] + r2["blocked"]
        assert total_allowed == 6, f"Multi-process race! Total allowed={total_allowed} (p1={r1}, p2={r2})"
        assert total_blocked == 14
    finally:
        limiter.clear(shared_ip)
