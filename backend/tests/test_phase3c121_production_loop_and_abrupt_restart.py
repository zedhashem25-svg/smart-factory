"""Phase 3C.1.2.1 – Production Event Loop & Abrupt Process Restart (SIGKILL) E2E Verification.

Closes the two verification gaps identified after Phase 3C.1.2:
1. Production Async Event Loop Path (NO `event_loop = None`):
   - Exercises the exact FastAPI runtime branch inside `mqtt_on_message`, where
     `main_mod.event_loop` is a live running `asyncio` event loop and telemetry ingestion
     executes via `asyncio.run_coroutine_threadsafe(_ingest_internal(item, source="mqtt"), event_loop)`
     (and Gateway LWT broadcasts via `asyncio.run_coroutine_threadsafe(hub.broadcast(...), event_loop)`).
2. True Abrupt Process Termination (`SIGKILL` / `kill -9` — NO MQTT `DISCONNECT`):
   - Runs the production Backend MQTT client (`create_backend_mqtt_client(client_id=cid)`)
     inside a real child OS process with a live running `asyncio` event loop.
   - After real Mosquitto delivers QoS 1 message and Backend withholds PUBACK (PG down + Spool full),
     terminates the child OS process abruptly via `os.kill(pid, signal.SIGKILL)` (`returncode == -9`)
     so NO `loop_stop()`, NO `disconnect()`, and NO MQTT `DISCONNECT` packet is ever sent.
   - Reconnects a fresh production Backend MQTT client (also with a live running `asyncio` event loop)
     using the same persistent `client_id` (`clean_session=False`) and proves real Mosquitto
     restores the session, redelivers the unacknowledged QoS 1 message, persists it durably once,
     sends real wire-level `PUBACK`, and does NOT redeliver on subsequent reconnect.

ZERO Spy Clients. ZERO Mock Brokers. ZERO manual `mqtt_on_message` calls. ZERO ACL/TLS weakening.
"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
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
    create_backend_mqtt_client,
    flush_spool_once,
    latest,
)
from app.spool import SpoolBuffer


def _publisher_credentials() -> tuple[str, str] | None:
    user = os.getenv("MQTT_TEST_PUBLISHER_USER", "").strip()
    pwd = os.getenv("MQTT_TEST_PUBLISHER_PASSWORD", "").strip()
    if user and pwd:
        return user, pwd
    return None


def _publish_qos1(topic: str, payload: dict) -> None:
    """Publish a real QoS 1 message to real Mosquitto MQTTS 8883 as authorized publisher."""
    import paho.mqtt.client as mqtt

    creds = _publisher_credentials()
    assert creds is not None, "MQTT_TEST_PUBLISHER_USER/PASSWORD must be set"
    pub_user, pub_pass = creds

    connected = threading.Event()
    pub = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"sf-e2e-pub-3c121-{secrets.token_hex(4)}",
        clean_session=True,
    )
    pub.username_pw_set(pub_user, pub_pass)
    if MQTT_TLS:
        pub.tls_set(ca_certs=MQTT_CA_FILE)
        pub.tls_insecure_set(False)

    def _on_conn(_c, _u, _f, rc, _p=None):
        if not getattr(rc, "is_failure", False):
            connected.set()

    pub.on_connect = _on_conn
    pub.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
    pub.loop_start()
    try:
        assert connected.wait(timeout=6.0), "Publisher failed to connect to real Mosquitto MQTTS"
        info = pub.publish(topic, json.dumps(payload), qos=1)
        info.wait_for_publish(timeout=6.0)
        assert info.is_published(), f"QoS 1 publish to {topic} did not complete"
    finally:
        pub.loop_stop()
        pub.disconnect()


def _wait_until(predicate, timeout: float = 10.0, interval: float = 0.1) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


@contextmanager
def _running_production_event_loop():
    """Start a real running asyncio event loop on a dedicated thread and bind `main_mod.event_loop`."""
    orig_loop = main_mod.event_loop
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def _runner() -> None:
        asyncio.set_event_loop(loop)
        loop.call_soon(ready.set)
        loop.run_forever()

    t = threading.Thread(target=_runner, daemon=True, name="e2e-prod-event-loop")
    t.start()
    assert ready.wait(timeout=5.0), "Failed to start real asyncio event loop"
    main_mod.event_loop = loop
    assert main_mod.event_loop is not None and main_mod.event_loop.is_running()
    try:
        yield loop
    finally:
        main_mod.event_loop = orig_loop
        loop.call_soon_threadsafe(loop.stop)
        t.join(timeout=5.0)
        loop.close()


# Child OS process script: runs the EXACT production Backend MQTT Client + real running asyncio event loop,
# with PG unreachable and SQLite Spool full, then stays alive until abruptly SIGKILLed (no MQTT DISCONNECT!).
_CHILD_BACKEND_SCRIPT = r"""
import asyncio
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import app.main as main_mod
from app.db import close_db_pool
from app.main import MQTT_BROKER, MQTT_PORT, Telemetry, create_backend_mqtt_client, latest
from app.spool import SpoolBuffer

mode = sys.argv[1]  # "telemetry" or "lwt"
cid = sys.argv[2]
spool_path = sys.argv[3]
status_path = sys.argv[4]

# 1. Start a REAL running asyncio event loop (exact FastAPI production mode — NEVER None!)
loop = asyncio.new_event_loop()
loop_ready = threading.Event()

def _run_loop():
    asyncio.set_event_loop(loop)
    loop.call_soon(loop_ready.set)
    loop.run_forever()

t = threading.Thread(target=_run_loop, daemon=True)
t.start()
assert loop_ready.wait(timeout=5.0)
main_mod.event_loop = loop
assert main_mod.event_loop is not None and main_mod.event_loop.is_running()

# 2. Simulate PostgreSQL outage + FULL SQLite Spool (10/10 shared capacity limit)
os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
close_db_pool()

sp = SpoolBuffer(spool_path, max_rows=10)
sp.init()
t0 = datetime.now(timezone.utc).replace(microsecond=0)
for i in range(10):
    res = sp.enqueue(
        "postgres",
        Telemetry(
            ts=t0 + timedelta(seconds=i),
            factory_id="f1",
            machine_id=f"M-FILL-{mode}-{i}",
            power_kw=10.0,
        ),
    )
    assert res["durable"] is True

main_mod.spool = sp
latest.clear()

# 3. Connect the EXACT production Backend MQTT client (clean_session=False, manual_ack_set(True))
client = create_backend_mqtt_client(client_id=cid)
assert client is not None
client.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
client.loop_start()

# Wait for real Mosquitto SUBACK / connected state
deadline = time.monotonic() + 10.0
while time.monotonic() < deadline and main_mod.mqtt_state != "connected":
    time.sleep(0.05)
assert main_mod.mqtt_state == "connected", f"Child backend failed to connect: {main_mod.mqtt_state}"
time.sleep(0.5)  # Allow Mosquitto QoS 1 SUBSCRIBE to settle

print("CHILD_READY", flush=True)

# Continuously snapshot state to status_path until parent abruptly SIGKILLs this process (NO DISCONNECT!)
while True:
    snap = {
        "event_loop_running": bool(main_mod.event_loop is not None and main_mod.event_loop.is_running()),
        "latest_keys": sorted(list(latest.keys())),
        "spool_counts": sp.count(),
    }
    tmp_p = status_path + ".tmp"
    with open(tmp_p, "w", encoding="utf-8") as f:
        json.dump(snap, f)
    os.replace(tmp_p, status_path)
    time.sleep(0.1)
"""


def _spawn_child_backend(mode: str, cid: str, spool_path: str, status_path: str) -> subprocess.Popen:
    env = os.environ.copy()
    env["PYTHONPATH"] = "/app"
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", _CHILD_BACKEND_SCRIPT, mode, cid, spool_path, status_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdout is not None
    line = proc.stdout.readline().strip()
    if line != "CHILD_READY":
        err = proc.stderr.read() if proc.stderr else ""
        proc.kill()
        proc.wait(timeout=5)
        raise AssertionError(f"Child backend did not become ready (got {line!r}): {err}")
    return proc


def _collect_stderr_background(proc: subprocess.Popen) -> tuple[list[str], threading.Thread]:
    lines: list[str] = []

    def _reader() -> None:
        assert proc.stderr is not None
        for ln in proc.stderr:
            lines.append(ln)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    return lines, t


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_e2e_production_event_loop_and_sigkill_abrupt_restart_telemetry() -> None:
    """REAL Mosquitto MQTTS + Production Async Event Loop + Abrupt SIGKILL (no MQTT DISCONNECT) Telemetry E2E."""
    if not Path(MQTT_CA_FILE).exists() or not MQTT_PASSWORD or _publisher_credentials() is None:
        pytest.skip("Requires real Mosquitto TLS + publisher credentials (MQTT_TEST_PUBLISHER_USER/PASSWORD)")

    orig_db_url = os.environ["DATABASE_URL"]
    orig_spool = main_mod.spool
    cid = f"sf-e2e-3c121-tel-{secrets.token_hex(4)}"
    m_kill = f"M-E2E-KILL-{secrets.token_hex(4)}"
    m_spool = f"M-E2E-SP2-{secrets.token_hex(4)}"
    ts_kill = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    ts_spool = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    with tempfile.TemporaryDirectory() as tmpdir:
        child_spool_path = str(Path(tmpdir) / "child_tel_full.db")
        status_path = str(Path(tmpdir) / "child_tel_status.json")
        proc = _spawn_child_backend("telemetry", cid, child_spool_path, status_path)
        stderr_lines, stderr_thread = _collect_stderr_background(proc)
        try:
            # 1. Publish real QoS 1 Telemetry while child Backend has REAL running event_loop, PG down, Spool full
            payload_kill = {
                "factory_id": "f1",
                "line_id": "l1",
                "machine_id": m_kill,
                "ts": ts_kill,
                "status": 1,
                "state_desc": "RUNNING",
                "total_count": 77,
                "good_count": 76,
                "reject_count": 1,
                "power_kw": 24.5,
                "data_source": "plc",
            }
            _publish_qos1(f"factory/f1/line/l1/machine/{m_kill}/telemetry", payload_kill)

            # 2. Prove BOTH:
            #    - `telemetry.delivery_failed` logged (ONLY emitted inside async `_ingest_internal` via run_coroutine_threadsafe!)
            #    - `mqtt.puback_withheld_not_durable` logged for `m_kill` (PUBACK withheld!)
            def _child_withheld_via_async_loop() -> bool:
                joined = "".join(stderr_lines)
                return (
                    '"event": "telemetry.delivery_failed"' in joined
                    and '"event": "mqtt.puback_withheld_not_durable"' in joined
                    and m_kill in joined
                )

            assert _wait_until(_child_withheld_via_async_loop, timeout=10.0), (
                f"Expected async _ingest_internal delivery_failed + puback_withheld_not_durable in child stderr; got:\n"
                + "".join(stderr_lines[-20:])
            )

            # Verify child did NOT update live machine state and preserved all 10 spool rows
            time.sleep(0.25)
            snap = json.loads(Path(status_path).read_text(encoding="utf-8"))
            assert snap["event_loop_running"] is True
            assert m_kill not in snap["latest_keys"]
            assert snap["spool_counts"]["postgres"] == 10

            # 3. ABRUPT PROCESS CRASH: SIGKILL (`kill -9`) — ZERO loop_stop(), ZERO disconnect(), ZERO MQTT DISCONNECT!
            os.kill(proc.pid, signal.SIGKILL)
            rc = proc.wait(timeout=5.0)
            stderr_thread.join(timeout=2.0)
            assert rc == -signal.SIGKILL, f"Expected abrupt SIGKILL exit (-9), got {rc}"
        except Exception:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5.0)
            raise

        # 4. Recover with a brand-new production Backend MQTT client + REAL running asyncio event loop (same client_id!)
        try:
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            fresh_spool = SpoolBuffer(str(Path(tmpdir) / "recover_tel.db"), max_rows=50)
            fresh_spool.init()
            main_mod.spool = fresh_spool
            latest.pop(m_kill, None)

            with _running_production_event_loop() as prod_loop:
                assert main_mod.event_loop is prod_loop and prod_loop.is_running()

                def _in_pg(machine_id: str) -> bool:
                    with db_connection() as conn:
                        c = int(conn.execute(
                            "SELECT COUNT(*) AS c FROM telemetry WHERE factory_id = 'f1' AND machine_id = %s",
                            (machine_id,),
                        ).fetchone()["c"])
                    return c == 1

                be2 = create_backend_mqtt_client(client_id=cid)
                be2.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
                be2.loop_start()
                try:
                    # REAL Mosquitto session takeover MUST redeliver `m_kill` -> real async `_ingest_internal` persists & ACKs!
                    assert _wait_until(
                        lambda: (m_kill in latest) and _in_pg(m_kill),
                        timeout=12.0,
                    ), "Real Mosquitto did not redeliver unacknowledged QoS 1 telemetry after abrupt SIGKILL!"
                    assert latest[m_kill].total_count == 77
                    time.sleep(0.6)  # Allow wire-level PUBACK to flush
                finally:
                    be2.loop_stop()
                    be2.disconnect()

                # 5. Reconnect a 3rd time with same client_id & real running event loop -> MUST NOT redeliver!
                latest.pop(m_kill, None)
                be3 = create_backend_mqtt_client(client_id=cid)
                be3.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
                be3.loop_start()
                time.sleep(1.5)
                be3.loop_stop()
                be3.disconnect()
                assert m_kill not in latest, "Mosquitto unexpectedly redelivered an already-PUBACKed telemetry message!"
                assert _in_pg(m_kill)

                # 6. Also verify DB outage + available SQLite Spool via REAL running event loop -> Spool + PUBACK -> PG flush
                os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
                close_db_pool()
                be4 = create_backend_mqtt_client(client_id=cid)
                be4.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
                be4.loop_start()
                time.sleep(0.6)
                try:
                    payload_sp = {
                        "factory_id": "f1",
                        "line_id": "l1",
                        "machine_id": m_spool,
                        "ts": ts_spool,
                        "status": 1,
                        "state_desc": "RUNNING",
                        "total_count": 88,
                        "good_count": 88,
                        "reject_count": 0,
                        "power_kw": 20.0,
                        "data_source": "plc",
                    }
                    _publish_qos1(f"factory/f1/line/l1/machine/{m_spool}/telemetry", payload_sp)
                    assert _wait_until(
                        lambda: (m_spool in latest) and fresh_spool.count()["postgres"] >= 1,
                        timeout=10.0,
                    ), "Real async event loop path did not spool telemetry during PostgreSQL outage!"
                    time.sleep(0.5)
                finally:
                    be4.loop_stop()
                    be4.disconnect()

                # Restore PG16 and flush spool -> strictly 1 row in PostgreSQL 16
                os.environ["DATABASE_URL"] = orig_db_url
                init_db_pool()
                flush_spool_once()
                assert fresh_spool.count()["postgres"] == 0
                assert _in_pg(m_spool)
        finally:
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            main_mod.spool = orig_spool
            latest.pop(m_kill, None)
            latest.pop(m_spool, None)
            with db_connection() as conn:
                conn.execute(
                    "DELETE FROM telemetry WHERE factory_id = 'f1' AND machine_id IN (%s, %s)",
                    (m_kill, m_spool),
                )


@pytest.mark.skipif(not is_db_configured(), reason="Requires live PostgreSQL DATABASE_URL")
def test_e2e_production_event_loop_and_sigkill_abrupt_restart_gateway_lwt() -> None:
    """REAL Mosquitto MQTTS + Production Async Event Loop + Abrupt SIGKILL (no MQTT DISCONNECT) Gateway LWT E2E."""
    if not Path(MQTT_CA_FILE).exists() or not MQTT_PASSWORD or _publisher_credentials() is None:
        pytest.skip("Requires real Mosquitto TLS + publisher credentials (MQTT_TEST_PUBLISHER_USER/PASSWORD)")

    orig_db_url = os.environ["DATABASE_URL"]
    orig_spool = main_mod.spool
    suffix = secrets.token_hex(4)
    cid = f"sf-e2e-3c121-lwt-{suffix}"
    gw_id = f"GW-KILL-{suffix}"
    gw_f2 = f"GW-KILL-F2-{suffix}"
    uniq_reason = f"SIGKILL_LWT_{suffix}"
    ts_lwt = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    with tempfile.TemporaryDirectory() as tmpdir:
        child_spool_path = str(Path(tmpdir) / "child_lwt_full.db")
        status_path = str(Path(tmpdir) / "child_lwt_status.json")
        proc = _spawn_child_backend("lwt", cid, child_spool_path, status_path)
        stderr_lines, stderr_thread = _collect_stderr_background(proc)
        try:
            # 1. Publish real QoS 1 Gateway LWT while child Backend has REAL running event_loop, PG down, Spool full
            lwt_payload = {
                "factory_id": "f1",
                "gateway_id": gw_id,
                "event": "GATEWAY_LWT",
                "machine_id": "GATEWAY",
                "status": "OFFLINE",
                "ts": ts_lwt,
                "reason": uniq_reason,
            }
            _publish_qos1("factory/f1/gateway/status", lwt_payload)

            assert _wait_until(
                lambda: '"event": "mqtt.lwt_puback_withheld_not_durable"' in "".join(stderr_lines),
                timeout=10.0,
            ), "Expected mqtt.lwt_puback_withheld_not_durable in child stderr; got:\n" + "".join(stderr_lines[-20:])

            time.sleep(0.25)
            snap = json.loads(Path(status_path).read_text(encoding="utf-8"))
            assert snap["event_loop_running"] is True
            assert snap["spool_counts"]["postgres"] == 10
            assert snap["spool_counts"]["gateway_events"] == 0

            # 2. ABRUPT PROCESS CRASH: SIGKILL (`kill -9`) — NO MQTT DISCONNECT!
            os.kill(proc.pid, signal.SIGKILL)
            rc = proc.wait(timeout=5.0)
            stderr_thread.join(timeout=2.0)
            assert rc == -signal.SIGKILL, f"Expected abrupt SIGKILL exit (-9), got {rc}"
        except Exception:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5.0)
            raise

        # 3. Reconnect fresh Backend MQTT client with REAL running event_loop, PG still down, fresh Spool available
        try:
            spool_recover = SpoolBuffer(str(Path(tmpdir) / "recover_lwt.db"), max_rows=20)
            spool_recover.init()
            main_mod.spool = spool_recover
            os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/unreachable"
            close_db_pool()

            with _running_production_event_loop() as prod_loop:
                assert main_mod.event_loop is prod_loop and prod_loop.is_running()

                be2 = create_backend_mqtt_client(client_id=cid)
                be2.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
                be2.loop_start()
                try:
                    # REAL Mosquitto session takeover MUST redeliver LWT -> saved to retry_spool_gateway_events & PUBACKed!
                    assert _wait_until(
                        lambda: spool_recover.count()["gateway_events"] == 1,
                        timeout=12.0,
                    ), "Real Mosquitto did not redeliver unacknowledged Gateway LWT after abrupt SIGKILL!"
                    time.sleep(0.6)  # Allow wire-level PUBACK to flush
                finally:
                    be2.loop_stop()
                    be2.disconnect()

                # 4. Restore PostgreSQL 16 and flush spool -> persisted in gateway_events (COUNT == 1)
                os.environ["DATABASE_URL"] = orig_db_url
                init_db_pool()
                flush_spool_once()
                assert spool_recover.count()["gateway_events"] == 0

                with db_connection() as conn:
                    cnt = int(conn.execute(
                        "SELECT COUNT(*) AS c FROM gateway_events WHERE branch_id = 'f1' AND gateway_id = %s",
                        (gw_id,),
                    ).fetchone()["c"])
                assert cnt == 1

                # 5. Reconnect 3rd time (zero redelivery) + exact replay idempotency + cross-branch f2 rejection
                be3 = create_backend_mqtt_client(client_id=cid)
                be3.connect(MQTT_BROKER, MQTT_PORT, keepalive=15)
                be3.loop_start()
                time.sleep(0.8)
                try:
                    _publish_qos1("factory/f1/gateway/status", lwt_payload)
                    _publish_qos1(
                        "factory/f1/gateway/status",
                        {
                            "factory_id": "f2",
                            "gateway_id": gw_f2,
                            "event": "GATEWAY_LWT",
                            "machine_id": "GATEWAY",
                            "status": "OFFLINE",
                            "ts": ts_lwt,
                            "reason": f"CROSS_{uniq_reason}",
                        },
                    )
                    time.sleep(1.5)
                finally:
                    be3.loop_stop()
                    be3.disconnect()

                with db_connection() as conn:
                    cnt_after = int(conn.execute(
                        "SELECT COUNT(*) AS c FROM gateway_events WHERE branch_id = 'f1' AND gateway_id = %s",
                        (gw_id,),
                    ).fetchone()["c"])
                    cnt_f2 = int(conn.execute(
                        "SELECT COUNT(*) AS c FROM gateway_events WHERE branch_id = 'f2' AND gateway_id = %s",
                        (gw_f2,),
                    ).fetchone()["c"])
                assert cnt_after == 1
                assert cnt_f2 == 0
        finally:
            os.environ["DATABASE_URL"] = orig_db_url
            init_db_pool()
            main_mod.spool = orig_spool
            with db_connection() as conn:
                conn.execute(
                    "DELETE FROM gateway_events WHERE gateway_id IN (%s, %s)",
                    (gw_id, gw_f2),
                )
