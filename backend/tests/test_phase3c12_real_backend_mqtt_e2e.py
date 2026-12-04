"""Phase 3C.1.2 Real Backend MQTT End-to-End Integration Tests (Zero Mocks, Zero Spy Clients).

Test Category: REAL MQTT PROTOCOL + BACKEND INTEGRATION (Real Mosquitto MQTTS 8883 + Real Paho v2
Backend Client `create_backend_mqtt_client()` + Real `mqtt_on_message` + Real PostgreSQL 16 + Real SQLite Spool).

Proves through the actual production Backend MQTT callback path:
1. Telemetry E2E:
   - Real QoS 1 publish to Mosquitto -> real Backend MQTT client (`mqtt_on_message`) receives it.
   - When PostgreSQL is down & SQLite Spool is full -> Backend withholds PUBACK, does NOT update `latest`.
   - Backend client disconnects (simulated crash/restart) -> PostgreSQL recovers -> new Backend client
     reconnects with same `client_id` (`clean_session=False`) -> REAL Mosquitto redelivers the unacked message!
   - Real `mqtt_on_message` persists it to PostgreSQL 16 & sends real PUBACK -> 3rd reconnect does NOT redeliver!
   - When PostgreSQL is down & SQLite Spool has space -> real `mqtt_on_message` saves to SQLite Spool & sends
     real PUBACK -> PostgreSQL recovery flushes durably with zero duplicates.
2. Gateway LWT E2E:
   - Real QoS 1 publish to `factory/f1/gateway/status` -> real `mqtt_on_message` -> real `persist_gateway_event`.
   - PG down + Spool full -> PUBACK withheld -> disconnect/restart -> free spool space -> Mosquitto redelivers
     -> saved to SQLite `retry_spool_gateway_events` & real PUBACK sent -> PG recovers -> flushed to `gateway_events`.
   - Replay same LWT over real Mosquitto -> idempotent (`COUNT(*) == 1`).
   - Cross-branch LWT (`factory_id="f2"`) published on `f1` topic -> rejected at real `mqtt_on_message` boundary (`0` rows).
"""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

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
    create_backend_mqtt_client,
    flush_spool_once,
    latest,
)
from app.spool import SpoolBuffer


def _publish_qos1(topic: str, payload: dict) -> None:
    """Publish a real QoS 1 message to real Mosquitto MQTTS using authorized publisher credentials."""
    import paho.mqtt.client as mqtt

    pub_user = os.getenv("MQTT_TEST_PUBLISHER_USER", "").strip()
    pub_pass = os.getenv("MQTT_TEST_PUBLISHER_PASSWORD", "").strip()
    if not pub_user or not pub_pass:
        pytest.skip("Set MQTT_TEST_PUBLISHER_USER and MQTT_TEST_PUBLISHER_PASSWORD for real E2E Mosquitto publish")

    connected = threading.Event()
    published = threading.Event()

    def _on_conn(_c, _u, _f, rc, _p=None):
        if not getattr(rc, "is_failure", False):
            connected.set()

    def _on_pub(_c, _u, _mid, _rc=None, _p=None):
        published.set()

    pub = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id=f"sf-e2e-pub-{secrets.token_hex(3)}")
    pub.on_connect = _on_conn
    pub.on_publish = _on_pub
    pub.username_pw_set(pub_user, pub_pass)
    if MQTT_TLS:
        pub.tls_set(ca_certs=MQTT_CA_FILE)
        pub.tls_insecure_set(False)
    pub.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
    pub.loop_start()
    try:
        assert connected.wait(timeout=5.0), "Publisher failed to connect to Mosquitto"
        info = pub.publish(topic, json.dumps(payload), qos=1, retain=False)
        info.wait_for_publish(timeout=5.0)
        assert published.wait(timeout=5.0), "Mosquitto did not acknowledge QoS 1 publish"
    finally:
        pub.loop_stop()
        pub.disconnect()


def _cleanup_broker_session(cid: str) -> None:
    import paho.mqtt.client as mqtt

    c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id=cid, clean_session=True)
    c.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    if MQTT_TLS:
        c.tls_set(ca_certs=MQTT_CA_FILE)
        c.tls_insecure_set(False)
    c.connect(MQTT_BROKER, MQTT_PORT, keepalive=10)
    c.loop_start()
    time.sleep(0.3)
    c.loop_stop()
    c.disconnect()


def _wait_until(predicate, timeout: float = 8.0, interval: float = 0.15) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_e2e_real_backend_mqtt_telemetry_puback_backpressure_restart_and_spool_recovery() -> None:
    """REAL Mosquitto -> REAL Backend MQTT Client (`mqtt_on_message`) -> REAL PG16 & SQLite Spool."""
    if not Path(MQTT_CA_FILE).exists() or not MQTT_PASSWORD:
        pytest.skip("Real Mosquitto TLS cert or credentials not present")

    suffix = secrets.token_hex(4)
    cid = f"sf-e2e-be-tel-{suffix}"
    m_backpressure = f"M-E2E-BP-{suffix}"
    m_spool = f"M-E2E-SP-{suffix}"
    t0 = datetime(2026, 12, 4, 22, 0, 0, tzinfo=timezone.utc)

    with tempfile.TemporaryDirectory() as tmpdir:
        tiny_spool = SpoolBuffer(str(Path(tmpdir) / "e2e_tel.db"), max_rows=10)
        tiny_spool.init()
        orig_spool = main_mod.spool
        orig_db_url = os.environ["DATABASE_URL"]
        orig_loop = main_mod.event_loop

        try:
            main_mod.spool = tiny_spool
            main_mod.event_loop = None  # Run synchronous durable path directly inside real mqtt_on_message

            # Fill spool to 10/10 FULL and simulate PostgreSQL outage
            for i in range(10):
                assert tiny_spool.enqueue(
                    "postgres",
                    Telemetry(ts=t0 + timedelta(seconds=i), factory_id="f1", machine_id=f"M-FILL-{suffix}", power_kw=10.0),
                )["durable"] is True

            os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
            close_db_pool()

            # 1. Start REAL Backend MQTT client (production factory + real mqtt_on_message + manual_ack_set(True))
            sub_ready = threading.Event()
            be1 = create_backend_mqtt_client(client_id=cid)
            orig_on_conn = be1.on_connect

            def _on_conn_1(c, u, f, rc, p=None):
                orig_on_conn(c, u, f, rc, p)
                sub_ready.set()

            be1.on_connect = _on_conn_1
            be1.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
            be1.loop_start()
            assert sub_ready.wait(timeout=5.0)
            time.sleep(0.5)  # Allow SUBACK to complete

            # 2. Publish REAL QoS 1 Telemetry while DB is down AND Spool is FULL!
            payload_bp = {
                "ts": (t0 + timedelta(seconds=60)).isoformat(),
                "factory_id": "f1",
                "line_id": "l1",
                "machine_id": m_backpressure,
                "status": 1,
                "state_desc": "RUNNING",
                "total_count": 42,
                "good_count": 41,
                "reject_count": 1,
                "power_kw": 19.5,
                "data_source": "plc",
            }
            _publish_qos1(f"factory/f1/line/l1/machine/{m_backpressure}/telemetry", payload_bp)
            time.sleep(1.5)

            # Backend MUST NOT have updated `latest` (because persistence failed & PUBACK was withheld!)
            assert m_backpressure not in latest
            assert tiny_spool.count()["postgres"] == 10

            # 3. Disconnect Backend client (simulating Backend crash/restart while PUBACK was withheld!)
            be1.loop_stop()
            be1.disconnect()

            # 4. Restore PostgreSQL and reconnect REAL Backend MQTT client with SAME client_id!
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()

            be2 = create_backend_mqtt_client(client_id=cid)
            be2.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
            be2.loop_start()
            try:
                # REAL Mosquitto MUST redeliver payload_bp -> real mqtt_on_message persists to PG16 & sends real PUBACK!
                def _in_pg() -> bool:
                    with db_connection() as conn:
                        c = int(conn.execute(
                            "SELECT COUNT(*) AS c FROM telemetry WHERE factory_id = 'f1' AND machine_id = %s",
                            (m_backpressure,),
                        ).fetchone()["c"])
                    return c == 1

                assert _wait_until(
                    lambda: (m_backpressure in latest) and _in_pg(),
                    timeout=10.0,
                ), "Real Mosquitto redelivery did not reach real Backend mqtt_on_message + PostgreSQL!"
                assert m_backpressure in latest
                time.sleep(0.6)  # Allow real PUBACK to flush on wire
            finally:
                be2.loop_stop()
                be2.disconnect()

            # 5. Reconnect a 3rd time -> verify message is NOT redelivered & PostgreSQL count remains strictly 1!
            latest.pop(m_backpressure, None)
            be3 = create_backend_mqtt_client(client_id=cid)
            be3.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
            be3.loop_start()
            time.sleep(1.5)
            be3.loop_stop()
            be3.disconnect()
            assert m_backpressure not in latest, "Mosquitto unexpectedly redelivered an already-PUBACKed message!"
            with db_connection() as conn:
                cnt_after = int(conn.execute(
                    "SELECT COUNT(*) AS c FROM telemetry WHERE factory_id = 'f1' AND machine_id = %s",
                    (m_backpressure,),
                ).fetchone()["c"])
            assert cnt_after == 1

            # 6. Now test PG down + SQLite Spool AVAILABLE via real Mosquitto -> real mqtt_on_message saves to Spool & ACKs!
            fresh_spool = SpoolBuffer(str(Path(tmpdir) / "e2e_tel_sp.db"), max_rows=50)
            fresh_spool.init()
            main_mod.spool = fresh_spool
            os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
            close_db_pool()

            be4 = create_backend_mqtt_client(client_id=cid)
            be4.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
            be4.loop_start()
            time.sleep(0.6)
            payload_sp = {**payload_bp, "ts": (t0 + timedelta(seconds=90)).isoformat(), "machine_id": m_spool}
            _publish_qos1(f"factory/f1/line/l1/machine/{m_spool}/telemetry", payload_sp)
            try:
                assert _wait_until(lambda: m_spool in latest and fresh_spool.count()["postgres"] >= 1, timeout=8.0)
                time.sleep(0.5)
            finally:
                be4.loop_stop()
                be4.disconnect()

            # Restore PG and flush spool -> delivered to PG16 with count == 1!
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            flush_spool_once()
            with db_connection() as conn:
                cnt_sp = int(conn.execute(
                    "SELECT COUNT(*) AS c FROM telemetry WHERE factory_id = 'f1' AND machine_id = %s",
                    (m_spool,),
                ).fetchone()["c"])
            assert cnt_sp == 1
        finally:
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            main_mod.spool = orig_spool
            main_mod.event_loop = orig_loop
            latest.pop(m_backpressure, None)
            latest.pop(m_spool, None)
            _cleanup_broker_session(cid)
            with db_connection(as_dict=False) as conn:
                conn.execute("DELETE FROM telemetry WHERE machine_id IN (%s, %s, %s)", (m_backpressure, m_spool, f"M-FILL-{suffix}"))
                conn.execute("DELETE FROM telemetry_dedup_archive WHERE machine_id IN (%s, %s)", (m_backpressure, m_spool))


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_e2e_real_backend_mqtt_gateway_lwt_puback_spool_idempotency_and_branch_isolation() -> None:
    """REAL Mosquitto -> REAL Backend MQTT Client (`mqtt_on_message`) -> REAL `persist_gateway_event` -> PG16 `gateway_events`."""
    if not Path(MQTT_CA_FILE).exists() or not MQTT_PASSWORD:
        pytest.skip("Real Mosquitto TLS cert or credentials not present")

    suffix = secrets.token_hex(4)
    cid = f"sf-e2e-be-lwt-{suffix}"
    gw_id = f"GW-E2E-{suffix}"
    gw_f2 = f"GW-F2-{suffix}"
    ts_lwt = datetime(2026, 12, 4, 22, 30, 0, tzinfo=timezone.utc).isoformat()

    with tempfile.TemporaryDirectory() as tmpdir:
        tiny_spool = SpoolBuffer(str(Path(tmpdir) / "e2e_lwt.db"), max_rows=10)
        tiny_spool.init()
        orig_spool = main_mod.spool
        orig_db_url = os.environ["DATABASE_URL"]
        orig_loop = main_mod.event_loop

        try:
            main_mod.spool = tiny_spool
            main_mod.event_loop = None

            # Fill spool to 10/10 FULL & take PostgreSQL offline
            for i in range(10):
                tiny_spool.enqueue(
                    "postgres",
                    Telemetry(ts=datetime(2026, 12, 4, 22, 30, i, tzinfo=timezone.utc), factory_id="f1", machine_id=f"M-LFILL-{suffix}", power_kw=10.0),
                )
            os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
            close_db_pool()

            # 1. Start REAL Backend MQTT client
            sub_ready = threading.Event()
            be1 = create_backend_mqtt_client(client_id=cid)
            orig_on_conn = be1.on_connect

            def _on_conn(c, u, f, rc, p=None):
                orig_on_conn(c, u, f, rc, p)
                sub_ready.set()

            be1.on_connect = _on_conn
            be1.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
            be1.loop_start()
            assert sub_ready.wait(timeout=5.0)
            time.sleep(0.5)

            # 2. Publish REAL QoS 1 GATEWAY_LWT while PG is down & Spool is FULL -> PUBACK MUST be withheld!
            lwt_payload = {
                "event": "GATEWAY_LWT",
                "factory_id": "f1",
                "gateway_id": gw_id,
                "machine_id": "GATEWAY",
                "ts": ts_lwt,
                "status": -1,
            }
            _publish_qos1("factory/f1/gateway/status", lwt_payload)
            time.sleep(1.5)
            assert tiny_spool.count()["gateway_events"] == 0

            # Disconnect (simulated Backend crash before PUBACK)
            be1.loop_stop()
            be1.disconnect()

            # 3. Free space in Spool (PG STILL down!) and reconnect REAL Backend client -> Mosquitto redelivers LWT -> saved to Spool!
            fresh_spool = SpoolBuffer(str(Path(tmpdir) / "e2e_lwt_ok.db"), max_rows=50)
            fresh_spool.init()
            main_mod.spool = fresh_spool

            be2 = create_backend_mqtt_client(client_id=cid)
            be2.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
            be2.loop_start()
            try:
                assert _wait_until(lambda: fresh_spool.count()["gateway_events"] == 1, timeout=8.0), "Mosquitto did not redeliver unacked GATEWAY_LWT!"
                time.sleep(0.6)  # Allow real PUBACK to flush
            finally:
                be2.loop_stop()
                be2.disconnect()

            # 4. Restore PostgreSQL -> flush_spool_once() delivers LWT to `gateway_events` (count == 1)
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            flush_spool_once()
            assert fresh_spool.count()["gateway_events"] == 0

            # 5. Reconnect REAL Backend client, replay exact same LWT + publish cross-branch `f2` LWT over real Mosquitto
            be3 = create_backend_mqtt_client(client_id=cid)
            be3.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
            be3.loop_start()
            time.sleep(0.6)
            _publish_qos1("factory/f1/gateway/status", lwt_payload)  # exact replay
            _publish_qos1("factory/f1/gateway/status", {**lwt_payload, "factory_id": "f2", "gateway_id": gw_f2})  # cross-branch!
            time.sleep(1.5)
            be3.loop_stop()
            be3.disconnect()

            with db_connection() as conn:
                f1_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM gateway_events WHERE branch_id = 'f1' AND gateway_id = %s", (gw_id,)).fetchone()["c"])
                f2_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM gateway_events WHERE branch_id = 'f2' AND gateway_id = %s", (gw_f2,)).fetchone()["c"])
            assert f1_cnt == 1  # Strictly idempotent!
            assert f2_cnt == 0  # Strictly isolated!
        finally:
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            main_mod.spool = orig_spool
            main_mod.event_loop = orig_loop
            _cleanup_broker_session(cid)
            with db_connection(as_dict=False) as conn:
                conn.execute("DELETE FROM gateway_events WHERE gateway_id IN (%s, %s)", (gw_id, gw_f2))
