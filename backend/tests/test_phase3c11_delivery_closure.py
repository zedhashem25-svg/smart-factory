"""Phase 3C.1.1 Final Telemetry Delivery Integrity & Closure Tests (Real Mosquitto MQTTS + Real PostgreSQL 16).

Covers:
1. REAL Mosquitto MQTTS QoS 1 manual PUBACK lifecycle:
   - Receive real QoS 1 message with `clean_session=False` + `manual_ack_set(True)`.
   - Withhold PUBACK and disconnect (simulating crash between receive and durable commit).
   - Reconnect with same client_id -> REAL Mosquitto redelivers the EXACT unacknowledged message!
   - Persist durably to PostgreSQL 16 -> send `client.ack(mid, qos)` -> reconnect again -> message is NOT redelivered!
2. Idempotent conflict archival under crash AFTER PostgreSQL commit and BEFORE SQLite deletion:
   - Zero duplicate rows in `telemetry_dedup_archive` on recovery thanks to `uq_telemetry_dedup_archive_conflict_key`.
3. VictoriaMetrics conflict protection:
   - VM conflict is NEVER deleted from SQLite while PostgreSQL is unreachable; archived durably to PostgreSQL
     (`spool_conflict_flush_vm`) before removal from SQLite.
4. Gateway LWT durability & branch isolation:
   - LWT PUBACK withheld when both PostgreSQL is down & Spool is full.
   - LWT spooled durably when PostgreSQL is down, flushed idempotently to PostgreSQL `gateway_events` on recovery.
   - Cross-branch LWT (`f2`) rejected at `f1` MQTT boundary.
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
    db_write_raw,
    flush_spool_once,
    mqtt_on_message,
)
from app.spool import SpoolBuffer


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_01_real_mosquitto_qos1_manual_puback_redelivery_and_crash_restart() -> None:
    """REAL Mosquitto + Paho v2 proof: withholding PUBACK causes real broker redelivery after restart; acking stops redelivery."""
    import paho.mqtt.client as mqtt

    if not Path(MQTT_CA_FILE).exists() or not MQTT_PASSWORD:
        pytest.skip("Real Mosquitto TLS cert or credentials not present in this environment")

    cid = f"sf-e2e-puback-{secrets.token_hex(4)}"
    topic = "factory/f1/line/+/machine/+/telemetry"

    def _make_client():
        c = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=cid,
            clean_session=False,
        )
        c.manual_ack_set(True)
        c.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
        if MQTT_TLS:
            c.tls_set(ca_certs=MQTT_CA_FILE)
            c.tls_insecure_set(False)
        return c

    # PHASE 1: Subscribe QoS 1, receive first real message, DO NOT ACK, and disconnect (simulating crash before PUBACK!)
    first_msg: dict[str, str] = {}
    got_first = threading.Event()
    c1 = _make_client()

    def _on_conn1(client, _u, _f, rc, _p=None):
        if not getattr(rc, "is_failure", False):
            client.subscribe(topic, qos=1)

    def _on_msg1(_client, _u, msg):
        if not got_first.is_set():
            raw = json.loads(msg.payload.decode())
            first_msg["ts"] = str(raw["ts"])
            first_msg["machine_id"] = str(raw["machine_id"])
            first_msg["payload"] = msg.payload.decode()
            got_first.set()
            # Intentionally DO NOT call client.ack(msg.mid, msg.qos)!

    c1.on_connect = _on_conn1
    c1.on_message = _on_msg1
    c1.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
    c1.loop_start()
    assert got_first.wait(timeout=8.0), "Expected live QoS 1 telemetry from Mosquitto/Node-RED"
    c1.loop_stop()
    c1.disconnect()

    # PHASE 2: Reconnect with SAME client_id (clean_session=False) -> Mosquitto MUST redeliver `first_msg`!
    redelivered = threading.Event()
    c2 = _make_client()

    def _on_msg2(client, _u, msg):
        raw = json.loads(msg.payload.decode())
        if str(raw.get("ts")) == first_msg["ts"] and str(raw.get("machine_id")) == first_msg["machine_id"]:
            # Now persist durably to PostgreSQL 16 FIRST, then send real PUBACK!
            item = Telemetry.model_validate(raw)
            assert db_write_raw(item) is True
            client.ack(msg.mid, msg.qos)
            redelivered.set()
        else:
            # Ack any subsequent live messages so session stays clean
            client.ack(msg.mid, msg.qos)

    c2.on_message = _on_msg2
    c2.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
    c2.loop_start()
    assert redelivered.wait(timeout=8.0), "Mosquitto did NOT redeliver unacknowledged QoS 1 message after reconnect!"
    time.sleep(0.5)  # Allow PUBACK packet to flush over TLS socket to Mosquitto
    c2.loop_stop()
    c2.disconnect()

    # PHASE 3: Reconnect a 3rd time -> `first_msg` MUST NOT be redelivered again because PUBACK was sent!
    seen_again = threading.Event()
    c3 = _make_client()

    def _on_msg3(client, _u, msg):
        raw = json.loads(msg.payload.decode())
        if str(raw.get("ts")) == first_msg["ts"] and str(raw.get("machine_id")) == first_msg["machine_id"]:
            seen_again.set()
        client.ack(msg.mid, msg.qos)

    c3.on_message = _on_msg3
    c3.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
    c3.loop_start()
    time.sleep(2.0)
    c3.loop_stop()
    c3.disconnect()
    assert not seen_again.is_set(), "Mosquitto redelivered an already-PUBACKed QoS 1 message!"

    # Clean up persistent session on broker by connecting once with clean_session=True
    c_clean = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id=cid, clean_session=True)
    c_clean.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    if MQTT_TLS:
        c_clean.tls_set(ca_certs=MQTT_CA_FILE)
        c_clean.tls_insecure_set(False)
    c_clean.connect(MQTT_BROKER, MQTT_PORT, keepalive=10)
    c_clean.loop_start()
    time.sleep(0.3)
    c_clean.loop_stop()
    c_clean.disconnect()


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_02_idempotent_conflict_archival_crash_between_pg_commit_and_sqlite_delete() -> None:
    """Simulated crash after PostgreSQL commit & before SQLite delete MUST NOT create duplicate archive rows on recovery."""
    suffix = secrets.token_hex(4)
    m_id = f"M-CRASH-{suffix}"
    ts_same = datetime(2026, 12, 4, 19, 0, 0, tzinfo=timezone.utc)

    with tempfile.TemporaryDirectory() as tmpdir:
        sp = SpoolBuffer(str(Path(tmpdir) / "crash.db"), max_rows=50)
        sp.init()
        orig_spool = main_mod.spool
        orig_delete = sp.delete_conflict_ids

        try:
            main_mod.spool = sp
            p1 = Telemetry(ts=ts_same, factory_id="f1", line_id="l1", machine_id=m_id, power_kw=15.0, temp_c=45.0, data_source="plc")
            p2 = Telemetry(ts=ts_same, factory_id="f1", line_id="l1", machine_id=m_id, power_kw=28.0, temp_c=63.0, data_source="plc")
            assert sp.enqueue("postgres", p1)["durable"] is True
            c_res = sp.enqueue("postgres", p2)
            assert c_res["conflict"] is True
            assert c_res["conflict_key"]

            # Intercept delete_conflict_ids to simulate a crash RIGHT AFTER PostgreSQL committed!
            def _crash_before_sqlite_delete(_ids):
                raise RuntimeError("Simulated power loss between PostgreSQL commit and SQLite delete")

            sp.delete_conflict_ids = _crash_before_sqlite_delete  # type: ignore[method-assign]
            flush_spool_once()

            # Verify: PostgreSQL HAS the conflict row (1), AND SQLite STILL has it (1) because delete crashed!
            assert sp.count()["conflicts"] == 1
            with db_connection() as conn:
                pg_cnt_1 = int(conn.execute(
                    "SELECT COUNT(*) AS c FROM telemetry_dedup_archive WHERE factory_id = 'f1' AND machine_id = %s",
                    (m_id,),
                ).fetchone()["c"])
            assert pg_cnt_1 == 1

            # Recover: restore delete_conflict_ids and re-run flush_spool_once()!
            sp.delete_conflict_ids = orig_delete  # type: ignore[method-assign]
            flush_spool_once()

            # SQLite is now 0, AND PostgreSQL STILL has strictly 1 row (ZERO duplicate archive rows!)
            assert sp.count()["conflicts"] == 0
            with db_connection() as conn:
                pg_cnt_2 = int(conn.execute(
                    "SELECT COUNT(*) AS c FROM telemetry_dedup_archive WHERE factory_id = 'f1' AND machine_id = %s",
                    (m_id,),
                ).fetchone()["c"])
            assert pg_cnt_2 == 1
        finally:
            main_mod.spool = orig_spool
            with db_connection(as_dict=False) as conn:
                conn.execute("DELETE FROM telemetry WHERE machine_id = %s", (m_id,))
                conn.execute("DELETE FROM telemetry_dedup_archive WHERE machine_id = %s", (m_id,))


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_03_victoriametrics_conflict_archived_to_postgresql_before_sqlite_delete() -> None:
    """VictoriaMetrics conflicts MUST NOT be deleted while PG is unreachable, and MUST be archived to PG before SQLite deletion."""
    suffix = secrets.token_hex(4)
    m_id = f"M-VMCONF-{suffix}"
    ts_same = datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)

    with tempfile.TemporaryDirectory() as tmpdir:
        sp = SpoolBuffer(str(Path(tmpdir) / "vmconf.db"), max_rows=50)
        sp.init()
        orig_spool = main_mod.spool
        orig_db_url = os.environ["DATABASE_URL"]

        try:
            main_mod.spool = sp
            p1 = Telemetry(ts=ts_same, factory_id="f1", line_id="l1", machine_id=m_id, power_kw=12.0, data_source="plc")
            p2 = Telemetry(ts=ts_same, factory_id="f1", line_id="l1", machine_id=m_id, power_kw=24.0, data_source="plc")
            assert sp.enqueue("victoriametrics", p1)["durable"] is True
            assert sp.enqueue("victoriametrics", p2)["conflict"] is True
            assert sp.count()["conflicts"] == 1

            # While PostgreSQL is unreachable, VM conflict MUST remain preserved in SQLite (NEVER silently deleted!)
            os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
            close_db_pool()
            flush_spool_once()
            assert sp.count()["conflicts"] == 1

            # Restore PostgreSQL -> flush archives VM conflict durably to telemetry_dedup_archive BEFORE deleting from SQLite!
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            flush_spool_once()
            assert sp.count()["conflicts"] == 0

            with db_connection() as conn:
                rows = conn.execute(
                    "SELECT conflict_type, migration_ref, payload_json->>'power_kw' AS p FROM telemetry_dedup_archive WHERE factory_id = 'f1' AND machine_id = %s",
                    (m_id,),
                ).fetchall()
            assert len(rows) == 1
            assert rows[0]["conflict_type"] == "PAYLOAD_CONFLICT"
            assert rows[0]["migration_ref"] == "spool_conflict_flush_victoriametrics"
            assert float(rows[0]["p"]) == 24.0
        finally:
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            main_mod.spool = orig_spool
            with db_connection(as_dict=False) as conn:
                conn.execute("DELETE FROM telemetry_dedup_archive WHERE machine_id = %s", (m_id,))


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_04_gateway_lwt_durable_before_puback_spool_recovery_and_branch_isolation() -> None:
    """Gateway LWT withholds PUBACK when unpersisted, spools when DB is down, flushes idempotently, and enforces branch isolation."""
    suffix = secrets.token_hex(4)
    gw_id = f"GW-{suffix}"
    ts_lwt = datetime(2026, 12, 4, 21, 0, 0, tzinfo=timezone.utc).isoformat()

    class _Spy:
        def __init__(self) -> None:
            self.acked: list[tuple[int, int]] = []

        def ack(self, mid: int, qos: int) -> None:
            self.acked.append((mid, qos))

    class _Msg:
        def __init__(self, payload_d: dict, mid: int = 701) -> None:
            self.payload = json.dumps(payload_d).encode()
            self.mid = mid
            self.qos = 1
            self.topic = "factory/f1/gateway/status"

    with tempfile.TemporaryDirectory() as tmpdir:
        tiny = SpoolBuffer(str(Path(tmpdir) / "lwt.db"), max_rows=10)
        tiny.init()
        orig_spool = main_mod.spool
        orig_db_url = os.environ["DATABASE_URL"]

        try:
            main_mod.spool = tiny
            # Fill 9/10 slots
            for i in range(9):
                tiny.enqueue("postgres", Telemetry(ts=datetime(2026, 12, 4, 21, 0, i, tzinfo=timezone.utc), factory_id="f1", machine_id=f"M-LWT-{suffix}", power_kw=10.0))

            os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
            close_db_pool()

            # 1. Room for 1 LWT event -> spools to SQLite AND sends PUBACK!
            lwt_payload = {"event": "GATEWAY_LWT", "factory_id": "f1", "gateway_id": gw_id, "machine_id": "GATEWAY", "ts": ts_lwt, "status": -1}
            spy1 = _Spy()
            assert mqtt_on_message(spy1, None, _Msg(lwt_payload, mid=701)) is True
            assert spy1.acked == [(701, 1)]
            assert tiny.count()["gateway_events"] == 1

            # 2. Spool is now 10/10 FULL & DB is down -> new distinct LWT MUST WITHHOLD PUBACK!
            lwt_payload_2 = {"event": "GATEWAY_LWT", "factory_id": "f1", "gateway_id": f"{gw_id}-2", "machine_id": "GATEWAY", "ts": ts_lwt, "status": -1}
            spy2 = _Spy()
            assert mqtt_on_message(spy2, None, _Msg(lwt_payload_2, mid=702)) is False
            assert spy2.acked == []

            # 3. Restore PostgreSQL -> flush_spool_once() delivers LWT to `gateway_events` idempotently!
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            flush_spool_once()
            assert tiny.count()["gateway_events"] == 0

            # Replay exact same LWT directly while PG is up -> ZERO duplicates in `gateway_events`!
            spy3 = _Spy()
            assert mqtt_on_message(spy3, None, _Msg(lwt_payload, mid=703)) is True
            assert spy3.acked == [(703, 1)]

            # 4. Cross-branch LWT (`factory_id="f2"`) MUST be rejected at f1 boundary and NOT written to `gateway_events`!
            lwt_f2 = {"event": "GATEWAY_LWT", "factory_id": "f2", "gateway_id": f"{gw_id}-F2", "machine_id": "GATEWAY", "ts": ts_lwt, "status": -1}
            mqtt_on_message(_Spy(), None, _Msg(lwt_f2, mid=704))

            with db_connection() as conn:
                f1_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM gateway_events WHERE branch_id = 'f1' AND gateway_id = %s", (gw_id,)).fetchone()["c"])
                f2_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM gateway_events WHERE branch_id = 'f2' AND gateway_id = %s", (f"{gw_id}-F2",)).fetchone()["c"])
            assert f1_cnt == 1
            assert f2_cnt == 0
        finally:
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            main_mod.spool = orig_spool
            with db_connection(as_dict=False) as conn:
                conn.execute("DELETE FROM gateway_events WHERE gateway_id LIKE %s", (f"{gw_id}%",))
                conn.execute("DELETE FROM telemetry WHERE machine_id = %s", (f"M-LWT-{suffix}",))
