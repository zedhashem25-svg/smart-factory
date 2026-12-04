"""Phase 3C.1 Guaranteed Telemetry Delivery & MQTT Acknowledgment Integrity Tests.

Covers all required failure & integrity scenarios against real PostgreSQL 16, Mosquitto MQTTS, and Node-RED:
1. MQTT PUBACK withheld when BOTH PostgreSQL is unreachable AND Edge Spool is full (no ack before durability!).
2. MQTT PUBACK sent ONLY AFTER durable write succeeds (via PostgreSQL or Edge Spool).
3. HTTP POST /api/v1/telemetry returns HTTP 503 (never fake 202) and does NOT update `latest` / `counts` / UI when unpersisted.
4. Full 20-field spool deduplication (exact duplicate) vs payload conflict archival (`retry_spool_conflicts` -> PostgreSQL `telemetry_dedup_archive`).
5. VictoriaMetrics outage -> spools locally -> recovery drains cleanly.
6. Real Paho MQTT v2 `CallbackAPIVersion.VERSION2` + `manual_ack_set(True)` against live `mosquitto:8883` TLS.
7. Real Node-RED rejects unauthenticated `/flows` (401) AND disables `/api/*` (`httpNodeRoot: false` -> 401/404) while `/auth/login` stays reachable.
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

import app.main as main_mod
from app.db import close_db_pool, db_connection, init_db_pool, is_db_configured
from app.main import (
    MQTT_BROKER,
    MQTT_CA_FILE,
    MQTT_PASSWORD,
    MQTT_PORT,
    MQTT_TLS,
    MQTT_USERNAME,
    Telemetry,
    app,
    auth_store,
    counts,
    flush_spool_once,
    latest,
    mqtt_on_message,
    vm_insert,
)
from app.spool import SpoolBuffer


class _SpyMqttClient:
    def __init__(self) -> None:
        self.acked: list[tuple[int, int]] = []

    def ack(self, mid: int, qos: int) -> None:
        self.acked.append((mid, qos))


class _FakeMqttMsg:
    def __init__(self, payload_dict: dict, *, mid: int = 101, qos: int = 1, topic: str = "factory/f1/line/l1/machine/M-ACK/telemetry") -> None:
        self.payload = json.dumps(payload_dict).encode()
        self.mid = mid
        self.qos = qos
        self.topic = topic


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_01_02_03_durable_first_mqtt_puback_and_http_503_backpressure() -> None:
    """When DB is down & spool is full: MQTT withholds PUBACK, HTTP returns 503, and UI/latest is NEVER updated."""
    suffix = secrets.token_hex(4)
    m_full = f"M-FULL-{suffix}"
    m_ok = f"M-SPK-{suffix}"
    t0 = datetime(2026, 12, 4, 16, 0, 0, tzinfo=timezone.utc)
    pw = f"DelivPass!{suffix}9"

    with tempfile.TemporaryDirectory() as tmpdir:
        tiny_spool = SpoolBuffer(str(Path(tmpdir) / "tiny.db"), max_rows=10)
        tiny_spool.init()

        orig_spool = main_mod.spool
        orig_db_url = os.environ["DATABASE_URL"]
        u = auth_store.create_user(username=f"deliv_{suffix}", full_name="Deliv", role="system_admin", password=pw, branch_id="f1")
        tok, _, _ = auth_store.authenticate_and_create_session(username=u["username"], password=pw)
        headers = {"Authorization": f"Bearer {tok}", "X-Requested-With": "SmartFactory"}

        try:
            main_mod.spool = tiny_spool
            # Fill tiny_spool to 9/10 rows (leaving room for exactly 1 more row)
            for i in range(9):
                res = tiny_spool.enqueue(
                    "postgres",
                    Telemetry(ts=t0 + timedelta(seconds=i), factory_id="f1", machine_id=f"M-PRE-{suffix}", power_kw=10.0),
                )
                assert res["durable"] is True

            # Simulate PostgreSQL outage
            os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
            close_db_pool()

            # 1. Room for 1 more row -> MQTT message saves to spool AND THEN sends PUBACK!
            spy_ok = _SpyMqttClient()
            msg_ok = _FakeMqttMsg(
                {"ts": (t0 + timedelta(seconds=50)).isoformat(), "factory_id": "f1", "line_id": "l1", "machine_id": m_ok, "power_kw": 15.0},
                mid=501,
                qos=1,
            )
            acked_ok = mqtt_on_message(spy_ok, None, msg_ok)
            assert acked_ok is True
            assert spy_ok.acked == [(501, 1)]
            assert m_ok in latest  # Updated ONLY because spool persistence succeeded!
            assert tiny_spool.count()["postgres"] == 10  # Spool is now 10/10 FULL!

            # 2. Spool is now FULL & DB is down -> MQTT MUST WITHHOLD PUBACK & MUST NOT update `latest` or `counts`!
            spy_full = _SpyMqttClient()
            prev_cnt = counts.get(m_full, 0)
            msg_full = _FakeMqttMsg(
                {"ts": (t0 + timedelta(seconds=60)).isoformat(), "factory_id": "f1", "line_id": "l1", "machine_id": m_full, "power_kw": 25.0},
                mid=502,
                qos=1,
            )
            acked_full = mqtt_on_message(spy_full, None, msg_full)
            assert acked_full is False
            assert spy_full.acked == []  # ZERO PUBACK sent!
            assert m_full not in latest  # UI / live state NOT polluted with unpersisted data!
            assert counts.get(m_full, 0) == prev_cnt
            assert tiny_spool.count()["postgres"] == 10  # Existing 10 unsent rows preserved (zero silent deletion)!

            # 3. HTTP POST /api/v1/telemetry (via gateway key so auth works during DB outage!)
            #    MUST return 503 with X-Backpressure (never fake 202) and MUST NOT update `latest`!
            orig_gw_key = os.environ.get("TELEMETRY_INGEST_KEY")
            gw_key = f"gw-test-{suffix}"
            os.environ["TELEMETRY_INGEST_KEY"] = gw_key
            try:
                client = TestClient(app)
                http_fail = client.post(
                    "/api/v1/telemetry",
                    headers={"X-Gateway-Key": gw_key, "X-Requested-With": "SmartFactory"},
                    json={"ts": (t0 + timedelta(seconds=70)).isoformat(), "factory_id": "f1", "line_id": "l1", "machine_id": m_full, "power_kw": 30.0},
                )
                assert http_fail.status_code == 503
                assert http_fail.headers.get("X-Backpressure") == "SPOOL_CAPACITY_EXCEEDED"
                assert m_full not in latest
            finally:
                if orig_gw_key is None:
                    os.environ.pop("TELEMETRY_INGEST_KEY", None)
                else:
                    os.environ["TELEMETRY_INGEST_KEY"] = orig_gw_key
        finally:
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            main_mod.spool = orig_spool
            latest.pop(m_ok, None)
            latest.pop(m_full, None)
            with db_connection(as_dict=False) as conn:
                conn.execute("DELETE FROM users WHERE id = %s", (u["id"],))


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_04_spool_full_payload_dedup_conflict_archival_and_pg_recovery() -> None:
    """Identical replay deduplicates cleanly; conflicting payload at same key is preserved in spool & flushed to PostgreSQL archive."""
    suffix = secrets.token_hex(4)
    m_id = f"M-CONF-{suffix}"
    ts_same = datetime(2026, 12, 4, 17, 0, 0, tzinfo=timezone.utc)

    with tempfile.TemporaryDirectory() as tmpdir:
        test_spool = SpoolBuffer(str(Path(tmpdir) / "conf.db"), max_rows=50)
        test_spool.init()
        orig_spool = main_mod.spool
        orig_db_url = os.environ["DATABASE_URL"]

        try:
            main_mod.spool = test_spool
            os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
            close_db_pool()

            base_pt = Telemetry(ts=ts_same, factory_id="f1", line_id="l1", machine_id=m_id, power_kw=18.0, temp_c=48.0, data_source="plc")
            same_pt = Telemetry(ts=ts_same, factory_id="f1", line_id="l1", machine_id=m_id, power_kw=18.0, temp_c=48.0, data_source="plc")
            diff_pt = Telemetry(ts=ts_same, factory_id="f1", line_id="l1", machine_id=m_id, power_kw=29.5, temp_c=64.0, data_source="plc")

            r1 = test_spool.enqueue("postgres", base_pt)
            r2 = test_spool.enqueue("postgres", same_pt)
            r3 = test_spool.enqueue("postgres", diff_pt)

            assert r1["durable"] is True and r1["deduplicated"] is False and r1["conflict"] is False
            assert r2["durable"] is True and r2["deduplicated"] is True and r2["conflict"] is False
            assert r3["durable"] is True and r3["deduplicated"] is False and r3["conflict"] is True
            assert set(r3["diff_fields"]) == {"power_kw", "temp_c"}
            assert test_spool.count()["postgres"] == 1
            assert test_spool.count()["conflicts"] == 1

            # Restore PostgreSQL and flush -> primary row in `telemetry` AND conflict preserved in `telemetry_dedup_archive`!
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            delivered = flush_spool_once()
            assert delivered == 2
            assert test_spool.count()["total"] == 0

            with db_connection() as conn:
                t_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM telemetry WHERE factory_id = 'f1' AND machine_id = %s", (m_id,)).fetchone()["c"])
                arch_rows = conn.execute(
                    "SELECT conflict_type, migration_ref, payload_json->>'power_kw' AS p FROM telemetry_dedup_archive WHERE factory_id = 'f1' AND machine_id = %s",
                    (m_id,),
                ).fetchall()
            assert t_cnt == 1
            assert len(arch_rows) == 1
            assert arch_rows[0]["conflict_type"] == "PAYLOAD_CONFLICT"
            assert arch_rows[0]["migration_ref"] == "spool_conflict_flush_postgres"
            assert float(arch_rows[0]["p"]) == 29.5
        finally:
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            main_mod.spool = orig_spool
            with db_connection(as_dict=False) as conn:
                conn.execute("DELETE FROM telemetry WHERE machine_id = %s", (m_id,))
                conn.execute("DELETE FROM telemetry_dedup_archive WHERE machine_id = %s", (m_id,))


def test_05_victoriametrics_outage_spool_and_recovery() -> None:
    """VictoriaMetrics outage spools readings locally; recovery drains VM spool cleanly."""
    suffix = secrets.token_hex(4)
    m_id = f"M-VM-{suffix}"
    t0 = datetime(2026, 12, 4, 18, 0, 0, tzinfo=timezone.utc)

    with tempfile.TemporaryDirectory() as tmpdir:
        vm_spool = SpoolBuffer(str(Path(tmpdir) / "vm.db"), max_rows=50)
        vm_spool.init()
        orig_spool = main_mod.spool
        orig_vm = main_mod.VM_URL

        try:
            main_mod.spool = vm_spool
            main_mod.VM_URL = "http://127.0.0.1:1"  # unreachable
            pt = Telemetry(ts=t0, factory_id="f1", line_id="l1", machine_id=m_id, power_kw=14.5)
            res = vm_insert(pt)
            assert res["durable"] is True
            assert res["via"] == "spool"
            assert vm_spool.count()["victoriametrics"] == 1

            # Restore real VM_URL and flush
            main_mod.VM_URL = orig_vm
            delivered = flush_spool_once()
            assert delivered == 1
            assert vm_spool.count()["victoriametrics"] == 0
        finally:
            main_mod.VM_URL = orig_vm
            main_mod.spool = orig_spool


def test_06_real_mosquitto_v2_manual_ack_capability() -> None:
    """Verify Paho MQTT v2 CallbackAPIVersion.VERSION2 + manual_ack_set(True) connects cleanly over TLS to real Mosquitto."""
    import paho.mqtt.client as mqtt

    if not Path(MQTT_CA_FILE).exists() or not MQTT_PASSWORD:
        pytest.skip("MQTT TLS cert or credentials not available in this environment")

    connected = threading.Event()
    rc_box: list[int] = []

    def _on_conn(_c, _u, _f, reason_code, _p=None):
        rc_box.append(0 if not getattr(reason_code, "is_failure", False) else 1)
        connected.set()

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"sf-manual-ack-test-{secrets.token_hex(3)}",
        clean_session=False,
    )
    client.manual_ack_set(True)
    client.on_connect = _on_conn
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    if MQTT_TLS:
        client.tls_set(ca_certs=MQTT_CA_FILE)
        client.tls_insecure_set(False)
    client.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
    client.loop_start()
    try:
        assert connected.wait(timeout=5.0) is True
        assert rc_box == [0]
    finally:
        client.loop_stop()
        client.disconnect()


def test_07_real_nodered_http_node_root_disabled_and_admin_protected() -> None:
    """Real Node-RED rejects unauthenticated /flows (401) and disables /api/* (401/404) while /auth/login stays reachable."""
    base = os.getenv("NODERED_HEALTH_URL", "http://nodered:1880/auth/login").replace("/auth/login", "")
    # 1. /auth/login reachable for internal healthcheck
    try:
        with urllib.request.urlopen(f"{base}/auth/login", timeout=3) as r_login:
            assert r_login.status == 200
    except urllib.error.URLError:
        pytest.skip("Node-RED not reachable in this environment")

    # 2. /flows MUST return 401
    with pytest.raises(urllib.error.HTTPError) as exc_flows:
        urllib.request.urlopen(f"{base}/flows", timeout=3)
    assert exc_flows.value.code in {401, 403}

    # 3. /api/test MUST NOT return 200 (httpNodeRoot is disabled -> 401 or 404)
    with pytest.raises(urllib.error.HTTPError) as exc_api:
        urllib.request.urlopen(f"{base}/api/test", timeout=3)
    assert exc_api.value.code in {401, 403, 404}
