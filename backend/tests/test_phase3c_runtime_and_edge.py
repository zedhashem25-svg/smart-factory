"""Phase 3C Industrial Runtime & Edge Reliability Tests (Real PostgreSQL 16, Mosquitto MQTTS, Node-RED).

Covers:
 1. FastAPI Lifespan + psycopg_pool lifecycle, /ready (200/503), X-Correlation-ID, and clean shutdown.
 2. PostgreSQL outage -> /ready returns 503 UNAVAILABLE, telemetry spools locally -> recovery flushes idempotently.
 3. Edge Spool durability, dedup, chronological flush of out-of-order samples, dead-lettering, and capacity guard
    (`PRESERVE_UNSENT_REJECT_NEW`: never silently deletes unsent readings when full!).
 4. Duplicate replay idempotency against real PostgreSQL 16 (zero duplicated telemetry rows).
 5. Branch isolation at MQTT ingestion & /api/v1/system/runtime + operational log secret redaction.
 6. Real Mosquitto MQTTS broker rejects anonymous & invalid-password clients.
 7. Real Node-RED Admin API rejects unauthenticated access to /flows (HTTP 401).
 8. PLC Read-Only enforcement preserved.
"""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import close_db_pool, db_connection, get_pool_stats, init_db_pool, is_db_configured
from app.main import (
    LOCAL_BRANCH_ID,
    MQTT_BROKER,
    MQTT_CA_FILE,
    MQTT_PORT,
    MQTT_TLS,
    Telemetry,
    app,
    auth_store,
    db_write_raw,
    flush_spool_once,
    latest,
    mqtt_on_message,
    spool,
)
from app.protocols import ReadOnlyProtocolViolationError, decode_modbus_holding_registers, decode_s7_db_payload
from app.runtime_obs import redact_sensitive
from app.spool import SpoolBuffer


def test_secret_redaction_and_plc_read_only_preserved() -> None:
    """Operational logs redact all sensitive keys, and PLC write commands remain strictly blocked."""
    redacted = redact_sensitive({
        "user": "admin",
        "password": "super-secret-password",
        "auth_token": "tok-123",
        "nested": {"cookie": "sf_session=xyz", "safe_metric": 42.5},
    })
    assert redacted["user"] == "admin"
    assert redacted["password"] == "[REDACTED]"
    assert redacted["auth_token"] == "[REDACTED]"
    assert redacted["nested"]["cookie"] == "[REDACTED]"
    assert redacted["nested"]["safe_metric"] == 42.5

    with pytest.raises(ReadOnlyProtocolViolationError):
        decode_modbus_holding_registers(machine_id="M-001", function_code=6, registers=[0] * 12)
    with pytest.raises(ReadOnlyProtocolViolationError):
        decode_s7_db_payload({}, machine_id="M-001", operation="WRITE_DB", area="DB")


def test_edge_spool_durability_dedup_out_of_order_dead_letter_and_capacity_policy() -> None:
    """Verify WAL SQLite spool: dedup, chronological ordering, dead-letter, and PRESERVE_UNSENT_REJECT_NEW when full."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = str(Path(tmpdir) / "edge_spool.db")
        sp = SpoolBuffer(db_file, max_rows=10)
        sp.init()
        assert sp.stats()["status"] == "HEALTHY"

        t0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)
        # Enqueue out-of-order samples (t+30s BEFORE t+10s) + exact duplicate
        r_late = sp.enqueue("postgres", Telemetry(ts=t0 + timedelta(seconds=30), factory_id="f1", machine_id="M-SP", power_kw=15.0))
        r_early = sp.enqueue("postgres", Telemetry(ts=t0 + timedelta(seconds=10), factory_id="f1", machine_id="M-SP", power_kw=12.0))
        r_dup = sp.enqueue("postgres", Telemetry(ts=t0 + timedelta(seconds=10), factory_id="f1", machine_id="M-SP", power_kw=12.0))
        assert r_late["accepted"] is True and r_late["deduplicated"] is False
        assert r_early["accepted"] is True and r_early["deduplicated"] is False
        assert r_dup["accepted"] is True and r_dup["deduplicated"] is True
        assert sp.count()["postgres"] == 2

        # Fetch batch must return chronological order (t+10s BEFORE t+30s!)
        batch = sp.fetch_batch(limit=10)
        assert len(batch) == 2
        ts_order = [json.loads(b[2])["ts"] for b in batch]
        assert ts_order[0] < ts_order[1]

        # Fill spool to exact capacity (10 rows total)
        for i in range(8):
            res = sp.enqueue("postgres", Telemetry(ts=t0 + timedelta(seconds=100 + i), factory_id="f1", machine_id="M-SP", power_kw=10.0))
            assert res["accepted"] is True
        assert sp.count()["total"] == 10

        # 11th distinct row MUST be rejected (PRESERVE_UNSENT_REJECT_NEW) — never silently delete existing unsent rows!
        over = sp.enqueue("postgres", Telemetry(ts=t0 + timedelta(seconds=999), factory_id="f1", machine_id="M-SP", power_kw=99.0))
        assert over["accepted"] is False
        assert over["reason"] == "SPOOL_CAPACITY_EXCEEDED"
        assert sp.count()["total"] == 10
        st = sp.stats()
        assert st["status"] == "UNAVAILABLE"
        assert st["capacity_rejects"] == 1
        assert st["oldest_pending_age_sec"] is not None

        # Dead-lettering moves bad payload out of retry_spool without losing it
        bad_id, bad_target, bad_payload = sp.fetch_batch(limit=1)[0]
        sp.move_to_dead_letter(bad_id, bad_target, bad_payload, "Corrupt test payload")
        assert sp.count()["total"] == 9
        assert sp.stats()["dead_letter_count"] == 1


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_lifespan_db_pool_outage_recovery_spool_flush_and_runtime_api() -> None:
    """Real PostgreSQL 16 test: Lifespan opens pool, outage -> /ready 503 + spool -> recovery flushes idempotently."""
    suffix = secrets.token_hex(4)
    m_id = f"M-3C-{suffix}"
    pw = f"RtPass!{suffix}9"
    t0 = datetime(2026, 12, 4, 14, 0, 0, tzinfo=timezone.utc)

    with TestClient(app) as client:
        # 1. Lifespan opened psycopg_pool & /ready returns 200 HEALTHY with X-Correlation-ID
        r_ready = client.get("/ready", headers={"X-Correlation-ID": "sf-test-corr-1"})
        assert r_ready.status_code == 200
        assert r_ready.headers.get("X-Correlation-ID") == "sf-test-corr-1"
        assert r_ready.json()["ready"] is True
        assert get_pool_stats()["pooled"] is True

        # 2. Authenticated /api/v1/system/runtime returns real service health + pool + spool
        u = auth_store.create_user(username=f"ops3c_{suffix}", full_name="Ops 3C", role="operator", password=pw, branch_id="f1")
        tok, _, _ = auth_store.authenticate_and_create_session(username=u["username"], password=pw)
        h = {"Authorization": f"Bearer {tok}", "X-Requested-With": "SmartFactory"}

        assert client.get("/api/v1/system/runtime").status_code == 401
        r_rt = client.get("/api/v1/system/runtime", headers=h)
        assert r_rt.status_code == 200
        body = r_rt.json()
        assert body["services"]["postgres"]["status"] == "HEALTHY"
        assert body["db_pool"]["pooled"] is True
        assert "edge_spool" in body

        # 3. Cross-branch MQTT payload rejected at ingestion boundary
        class _FakeMsg:
            topic = "factory/f2/line/l1/machine/M-ROGUE/telemetry"
            payload = json.dumps({"factory_id": "f2", "machine_id": "M-ROGUE", "power_kw": 10.0}).encode()

        mqtt_on_message(None, None, _FakeMsg())
        assert "M-ROGUE" not in latest

        # 4. Simulate PostgreSQL outage -> /ready returns 503, spool buffers locally -> restore DB -> idempotent flush!
        orig_url = os.environ["DATABASE_URL"]
        try:
            os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
            close_db_pool()
            r_down = client.get("/ready")
            assert r_down.status_code == 503
            assert r_down.json()["ready"] is False
            assert r_down.json()["status"] == "UNAVAILABLE"

            # Enqueue two telemetry points + replay duplicate while DB is unreachable
            p1 = Telemetry(ts=t0, factory_id="f1", machine_id=m_id, power_kw=16.0, total_count=10, good_count=10, reject_count=0, data_source="plc")
            p2 = Telemetry(ts=t0 + timedelta(seconds=15), factory_id="f1", machine_id=m_id, power_kw=18.0, total_count=14, good_count=14, reject_count=0, data_source="plc")
            assert db_write_raw(p1) is False
            spool.enqueue("postgres", p1)
            spool.enqueue("postgres", p2)
            spool.enqueue("postgres", p1)  # duplicate replay in spool
        finally:
            os.environ["DATABASE_URL"] = orig_url
            init_db_pool()

        # DB is back -> /ready returns 200 and flush_spool_once delivers idempotently
        assert client.get("/ready").status_code == 200
        delivered = flush_spool_once()
        assert delivered >= 2
        # Re-writing p1 directly must NOT create a duplicate row in PostgreSQL!
        assert db_write_raw(p1) is True
        with db_connection() as conn:
            cnt = int(conn.execute("SELECT COUNT(*) AS c FROM telemetry WHERE factory_id = 'f1' AND machine_id = %s", (m_id,)).fetchone()["c"])
        assert cnt == 2

        # Cleanup
        with db_connection(as_dict=False) as conn:
            conn.execute("DELETE FROM telemetry WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM telemetry_dedup_archive WHERE machine_id = %s", (m_id,))
            conn.execute("DELETE FROM users WHERE id = %s", (u["id"],))


def test_real_mosquitto_rejects_anonymous_and_bad_credentials() -> None:
    """Real Mosquitto MQTTS test: anonymous client and wrong password MUST be rejected by broker."""
    import paho.mqtt.client as mqtt

    if not Path(MQTT_CA_FILE).exists():
        pytest.skip("MQTT CA file not present in this environment")

    def _try_connect(username: str | None, password: str | None) -> int | None:
        rc_box: list[int] = []
        done = threading.Event()

        def _on_conn(_c, _u, _f, rc, _p=None):
            rc_box.append(0 if (rc == 0 or not getattr(rc, "is_failure", False)) else 1)
            done.set()

        c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id=f"test-unauth-{secrets.token_hex(3)}")
        c.on_connect = _on_conn
        if username is not None:
            c.username_pw_set(username, password)
        if MQTT_TLS:
            c.tls_set(ca_certs=MQTT_CA_FILE)
            c.tls_insecure_set(False)
        try:
            c.connect(MQTT_BROKER, MQTT_PORT, keepalive=10)
            c.loop_start()
            done.wait(timeout=4.0)
            c.loop_stop()
            c.disconnect()
        except Exception:
            return -1
        return rc_box[0] if rc_box else -1

    # 1. Anonymous MUST fail (rc != 0, typically rc=5 not authorized)
    rc_anon = _try_connect(None, None)
    assert rc_anon != 0
    # 2. Invalid password MUST fail (rc != 0, typically rc=4 or 5)
    rc_bad = _try_connect("sf-backend", "definitely-wrong-password")
    assert rc_bad != 0


def test_real_nodered_admin_api_rejects_unauthenticated_access() -> None:
    """Real Node-RED test: unauthenticated GET /flows MUST return HTTP 401 Unauthorized."""
    url = os.getenv("NODERED_HEALTH_URL", "http://nodered:1880/auth/login").replace("/auth/login", "/flows")
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            pytest.fail(f"Node-RED /flows was accessible without auth! HTTP {resp.status}")
    except urllib.error.HTTPError as he:
        assert he.code in {401, 403}, f"Expected 401/403 from secured Node-RED /flows, got HTTP {he.code}"
    except urllib.error.URLError:
        pytest.skip("Node-RED container not reachable in this test environment")
