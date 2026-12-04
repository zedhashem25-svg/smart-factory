# Phase 3C.1.2.1 – Production Event Loop & Abrupt Restart Verification Report

**Project:** Smart Factory (On-Premise Autonomous Branch Architecture)  
**Branch:** `main`  
**Base Commit:** `0c8accf5a9dfed51d843ed3aff660f59e2d4cab0` (Phase 3C.1.2)  
**Environment Verified:** Live VM `smart-factor-lab-01` — Real Mosquitto MQTTS (`mosquitto:8883`, TLS + ACL), Real PostgreSQL 16 (`sf-postgres`), Real VictoriaMetrics (`sf-victoriametrics`), Real Node-RED (`sf-nodered`), Real Backend (`sf-backend`), Real Frontend (`sf-frontend`).

---

## 1. Executive Summary

Phase 3C.1.2.1 closes the two remaining engineering verification gaps identified on Phase 3C.1.2 **without modifying production behavior**:

1. **Production Async Event Loop Path (`asyncio.run_coroutine_threadsafe`):**
   - Unlike Phase 3C.1.2 (which set `main_mod.event_loop = None` and exercised the synchronous fallback inside `mqtt_on_message`), Phase 3C.1.2.1 binds `main_mod.event_loop` to a **real running `asyncio` event loop** (`loop.is_running() == True`) in both the child OS process and the recovering process.
   - Forensic proof: child process `stderr` emits `"event": "telemetry.delivery_failed"` (which is logged **exclusively** inside `async def _ingest_internal()` dispatched via `asyncio.run_coroutine_threadsafe(_ingest_internal(item, source="mqtt"), event_loop)`) alongside `"event": "mqtt.puback_withheld_not_durable"`.
2. **True Abrupt Process Termination (`SIGKILL` / `kill -9` — Zero `MQTT DISCONNECT`):**
   - Runs the exact production Backend MQTT Client (`create_backend_mqtt_client(client_id=cid)` with `clean_session=False`, `manual_ack_set(True)`, `on_message = mqtt_on_message`) inside a real child OS process.
   - Terminates the process abruptly via `os.kill(proc.pid, signal.SIGKILL)` (verified `returncode == -9`) — **no `loop_stop()`, no `disconnect()`, and no MQTT `DISCONNECT` packet** ever transmitted on the wire.
   - Reconnects a brand-new production Backend MQTT Client (also running a live `asyncio` event loop) with the same persistent `client_id` and proves real Mosquitto performs persistent session takeover, redelivers the unacknowledged QoS 1 message, persists it once durably, transmits real wire-level `PUBACK`, and does **not** redeliver on a 3rd reconnect.

---

## 2. Verified Scenarios (`backend/tests/test_phase3c121_production_loop_and_abrupt_restart.py`)

### 2.1 Telemetry E2E — Production Async Event Loop + Abrupt `SIGKILL` (`test_e2e_production_event_loop_and_sigkill_abrupt_restart_telemetry`)

1. **Child OS Process (Real Running `asyncio` Event Loop + PG Down + Spool Full `10/10`):**
   - Connected exact `create_backend_mqtt_client(client_id=cid)` to real Mosquitto MQTTS (`8883`) as `sf-backend`.
   - Published a real QoS 1 telemetry message as `sf-nodered` onto `factory/f1/line/l1/machine/<M-E2E-KILL>/telemetry`.
   - Verified child process logged BOTH `"event": "telemetry.delivery_failed"` (async `_ingest_internal` on running `event_loop`) AND `"event": "mqtt.puback_withheld_not_durable"` for `<M-E2E-KILL>`.
   - Verified `event_loop_running == True`, live machine state untouched (`<M-E2E-KILL> not in latest`), and all 10 existing spool rows preserved (`postgres == 10`).
2. **Abrupt Process Kill (`SIGKILL`, `-9`):**
   - Killed child process via `os.kill(proc.pid, signal.SIGKILL)` and verified `returncode == -9` (zero `MQTT DISCONNECT` sent).
3. **Recovery via Real Running `asyncio` Event Loop + Mosquitto Session Takeover:**
   - Restored PostgreSQL 16 and started a fresh `create_backend_mqtt_client(client_id=cid)` with a live running `asyncio` event loop (`main_mod.event_loop = prod_loop`).
   - Verified real Mosquitto redelivered `<M-E2E-KILL>`, async `_ingest_internal` persisted it once to PostgreSQL 16 (`COUNT == 1`), updated `latest` (`total_count == 77`), and transmitted wire-level `PUBACK`.
4. **Wire-Level `PUBACK` Proof (3rd Reconnect):**
   - Cleared `<M-E2E-KILL>` from in-process `latest` and reconnected a 3rd time (`be3`, same `client_id`, live `event_loop`).
   - Verified real Mosquitto **did not redeliver** (`<M-E2E-KILL> not in latest`) and PostgreSQL count stayed strictly `1`.
5. **DB Outage + Available SQLite Spool under Live Async Event Loop:**
   - Took PostgreSQL offline with an available SQLite Spool (`max_rows=50`), published real QoS 1 `<M-E2E-SP2>`, verified async `_ingest_internal` spooled durably (`postgres >= 1`) and ACKed, then restored PostgreSQL and ran `flush_spool_once()` (`spool == 0`, PostgreSQL `COUNT == 1`).

### 2.2 Gateway LWT E2E — Production Async Event Loop + Abrupt `SIGKILL` (`test_e2e_production_event_loop_and_sigkill_abrupt_restart_gateway_lwt`)

1. **Child OS Process (Real Running `asyncio` Event Loop + PG Down + Spool Full `10/10`):**
   - Published real QoS 1 Gateway LWT to `factory/f1/gateway/status` as `sf-nodered`.
   - Verified child logged `"event": "mqtt.lwt_puback_withheld_not_durable"`, `event_loop_running == True`, `postgres == 10`, `gateway_events == 0`.
2. **Abrupt Process Kill (`SIGKILL`, `-9`):**
   - Killed child via `os.kill(proc.pid, signal.SIGKILL)` (`returncode == -9`, zero `MQTT DISCONNECT`).
3. **Recovery to SQLite Spool + Flush to PostgreSQL 16 + Idempotency + Branch Isolation:**
   - Reconnected `be2` with same `client_id` and live running `event_loop` (PG still down, fresh Spool available) → real Mosquitto redelivered LWT → saved durably in `retry_spool_gateway_events` (`gateway_events == 1`) + wire-level `PUBACK`.
   - Restored PostgreSQL 16 + `flush_spool_once()` → persisted once in `gateway_events` (`branch_id='f1'`, `COUNT == 1`, spool drained to `0`).
   - Reconnected `be3`, replayed exact same LWT → idempotent (`COUNT == 1`).
   - Published cross-branch LWT (`factory_id="f2"`) on `factory/f1/gateway/status` → rejected at real `mqtt_on_message` boundary (`COUNT == 0` for `branch_id='f2'`).

---

## 3. Files Changed

- **Production code changed:** **None** (`0` lines changed in `backend/app/`, `deploy/`, or Alembic migrations — proving the existing production `asyncio.run_coroutine_threadsafe` path already satisfies all durability and abrupt-restart guarantees).
- **Added:**
  1. `backend/tests/test_phase3c121_production_loop_and_abrupt_restart.py`
  2. `docs/PHASE_3C1_2_1_PRODUCTION_LOOP_RESTART_VERIFICATION_REPORT.md`

---

## 4. Actual Verification Results (VM `smart-factor-lab-01`)

### 4.1 Full Test Suite (`pytest -v` inside `sf-backend`)

- **Command:** `docker exec -e MQTT_TEST_PUBLISHER_USER=sf-nodered -e MQTT_TEST_PUBLISHER_PASSWORD=<runtime-loaded> sf-backend pytest -v`
- **Result:** **`53 passed, 0 failed, 0 skipped, 1 warning in 172.79s (0:02:52)`**
- **Phase 3C.1.2.1 E2E test lines:**
  - `tests/test_phase3c121_production_loop_and_abrupt_restart.py::test_e2e_production_event_loop_and_sigkill_abrupt_restart_telemetry PASSED [ 75%]`
  - `tests/test_phase3c121_production_loop_and_abrupt_restart.py::test_e2e_production_event_loop_and_sigkill_abrupt_restart_gateway_lwt PASSED [ 77%]`

### 4.2 Docker Container Healthchecks (`docker ps`)

| Container | Status |
| --- | --- |
| `sf-backend` | `Up 3 minutes (healthy)` |
| `sf-frontend` | `Up 34 minutes (healthy)` |
| `sf-nodered` | `Up 34 minutes (healthy)` |
| `sf-mosquitto` | `Up 34 minutes (healthy)` |
| `sf-postgres` | `Up 34 minutes (healthy)` |
| `sf-victoriametrics` | `Up 34 minutes (healthy)` |

---

## 5. Guarantees Preserved

- **On-Premise First**, **Branch Isolation (`f1` vs `f2`)**, **Durable-before-PUBACK** (verified on both synchronous and production async `event_loop` paths), **Abrupt Crash Recovery (`SIGKILL`)**, **Idempotency**, **Deny-by-Default RBAC & Audit Logging**, **PLC Read-Only** (`sf-backend` strictly `topic read` in Mosquitto ACL), **TLS enforced**, and **Zero secrets committed to Git**.
