# Phase 3C.1.2 – Real Backend MQTT End-to-End Verification Report

**Project:** Smart Factory (On-Premise Autonomous Branch Architecture)  
**Branch:** `main`  
**Base Commit:** `4c53e35393e1e90a31872ac9b1c30616cc61d009` (Phase 3C.1.1)  
**Environment Verified:** Live VM `smart-factor-lab-01` — Real Mosquitto MQTTS (`mosquitto:8883`, TLS + ACL), Real PostgreSQL 16 (`sf-postgres`), Real VictoriaMetrics (`sf-victoriametrics`), Real Node-RED (`sf-nodered`), Real Backend (`sf-backend`), Real Frontend (`sf-frontend`).

---

## 1. Executive Summary

Phase 3C.1.2 closes the final verification gap left from Phase 3C.1.1: proving **true End-to-End MQTT QoS 1 durability and manual `PUBACK` behavior** through the **exact production Backend MQTT client and callback path**, with **zero Spy Clients and zero Mock brokers**.

Specifically:
1. Extracted `create_backend_mqtt_client(*, client_id: str | None = None)` in `backend/app/main.py` and wired production `start_mqtt()` to use it directly. Both production and E2E tests now instantiate the exact same Paho MQTT v2 client (`CallbackAPIVersion.VERSION2`, `clean_session=False`, `manual_ack_set(True)`, `on_connect`, `on_disconnect`, `on_message = mqtt_on_message`, TLS CA verification, `sf-backend` read-only credentials).
2. Added two real End-to-End tests in `backend/tests/test_phase3c12_real_backend_mqtt_e2e.py` exercising the full wire path:
   - **Real Publisher (`sf-nodered`, authorized write-only in Mosquitto ACL) → Real Mosquitto MQTTS 8883 → Real Production Backend MQTT Client (`create_backend_mqtt_client`) → Real `mqtt_on_message()` → Real PostgreSQL 16 & Real SQLite WAL Spool → Real Wire-Level `PUBACK` / Broker Redelivery**.
3. Verified all **51/51** tests pass (`0 failed`, `0 skipped`) inside `sf-backend` against live services, with all 6 Docker containers reporting `(healthy)`.

---

## 2. Real Backend MQTT End-to-End Verification Details

### 2.1 Telemetry QoS 1 Full Lifecycle (`test_e2e_real_backend_mqtt_telemetry_puback_backpressure_restart_and_spool_recovery`)

1. **Backpressure & Withheld `PUBACK` (DB Down + Spool Full):**
   - Connected the real production Backend MQTT client (`create_backend_mqtt_client(client_id=cid)` with `clean_session=False`, `manual_ack_set(True)`) to real Mosquitto MQTTS (`8883`).
   - Filled the SQLite WAL spool to capacity (`10/10`, policy `PRESERVE_UNSENT_REJECT_NEW`) and disabled PostgreSQL connectivity.
   - Published a real QoS 1 telemetry message via real Mosquitto as `sf-nodered` on `factory/f1/line/l1/machine/<M-E2E-BP>/telemetry`.
   - Verified real `mqtt_on_message()` rejected non-durable acceptance: logged `mqtt.puback_withheld_not_durable`, withheld `client.ack(mid, qos)`, kept `latest` untouched (`m_backpressure not in latest`), and preserved all 10 existing spool rows (`count == 10`).
2. **Disconnect / Restart & Real Mosquitto Redelivery:**
   - Disconnected the Backend client (`loop_stop()` + `disconnect()`), simulating a process crash/restart while `PUBACK` was withheld.
   - Restored PostgreSQL 16 and reconnected a new real Backend MQTT client (`be2`) using the same persistent `client_id`.
   - Verified **real Mosquitto redelivered** the unacknowledged QoS 1 message to `be2`, real `mqtt_on_message()` persisted it to PostgreSQL 16 (`COUNT == 1`), updated `latest`, and transmitted a real wire-level `PUBACK`.
3. **Wire-Level `PUBACK` Confirmation (Zero Redelivery on 3rd Reconnect):**
   - Cleared `m_backpressure` from in-process `latest` and reconnected a 3rd time (`be3`, same `client_id`).
   - Verified real Mosquitto **did not redeliver** the message (`m_backpressure not in latest`) and PostgreSQL count remained strictly `1`.
4. **DB Outage + Available SQLite Spool → Durable Spool + `PUBACK` → PG16 Flush:**
   - Disabled PostgreSQL while providing an available SQLite Spool (`max_rows=50`).
   - Published a second real QoS 1 telemetry message (`M-E2E-SP`) via real Mosquitto.
   - Verified real `mqtt_on_message()` persisted it durably into SQLite Spool (`pending == 1`) and sent `PUBACK`.
   - Restored PostgreSQL 16 and ran `flush_spool_once()`: verified the row arrived intact in PostgreSQL 16 (`COUNT == 1`) and the spool drained to `0`.

### 2.2 Gateway LWT QoS 1 Full Lifecycle (`test_e2e_real_backend_mqtt_gateway_lwt_puback_spool_idempotency_and_branch_isolation`)

1. **Backpressure & Withheld `PUBACK` (DB Down + Spool Full):**
   - Connected real production Backend MQTT client (`be1`, `clean_session=False`, `manual_ack_set(True)`) with PostgreSQL disabled and Gateway LWT spool full (`5/5`).
   - Published a real QoS 1 LWT message (`status="OFFLINE"`, unique `ts` & `reason`) to `factory/f1/gateway/status` via real Mosquitto.
   - Verified real `mqtt_on_message()` withheld `PUBACK` and preserved all 5 existing spool rows.
2. **Disconnect / Restart → Free Spool → Real Mosquitto Redelivery → Durable Spool + `PUBACK`:**
   - Disconnected `be1`, switched to a fresh SQLite Spool (PG still down), and reconnected `be2` with the same `client_id`.
   - Verified real Mosquitto redelivered the LWT message to `be2`, real `mqtt_on_message()` saved it into `retry_spool_gateway_events` (`gateway_events == 1`) and sent wire-level `PUBACK`.
3. **PG Recovery & Flush to `gateway_events` + Exact-Replay Idempotency:**
   - Restored PostgreSQL 16 and ran `flush_spool_once()`: verified the event persisted in `gateway_events` (`COUNT == 1`) and spool drained to `0`.
   - Republished the exact same LWT payload via real Mosquitto (`be3`): verified transport-independent `event_key` deduplication kept `gateway_events` strictly `COUNT == 1`.
4. **Cross-Branch Isolation (`f2` Rejected at `f1` Boundary):**
   - Published a QoS 1 LWT payload carrying `factory_id="f2"` onto `factory/f1/gateway/status`.
   - Verified real `mqtt_on_message()` rejected the cross-branch payload and stored **0** rows for `factory_id='f2'` in PostgreSQL `gateway_events`.

---

## 3. Clear Classification of Test Layers

To maintain strict engineering transparency, the 51-test suite is categorized explicitly below:

| Test Layer | Scope & Components Exercised | Files / Tests | Count |
| --- | --- | --- | --- |
| **1. Real MQTT Protocol / End-to-End Integration** | Live Mosquitto MQTTS `8883` + Real Paho v2 + Real Production Backend MQTT Client (`create_backend_mqtt_client` & `mqtt_on_message`) + Real PostgreSQL 16 + Real SQLite WAL Spool (zero Spy/Mock broker) | `test_phase3c12_real_backend_mqtt_e2e.py` (2), `test_phase3c11_delivery_closure.py::test_01_*` (1), `test_phase3c1_guaranteed_delivery.py::test_06_*` (1), `test_phase3c_runtime_and_edge.py::test_real_mosquitto_*` (1) | **5** |
| **2. Backend / Database / Spool / Service Integration** | Live PostgreSQL 16, Alembic migrations (`0007`→`0014`), FastAPI `TestClient`, real SQLite WAL Spool, live Node-RED Admin API (`httpNodeRoot: false` + `401`), VictoriaMetrics conflict archival, multi-process atomic rate limiter | `test_phase3a_*`, `test_phase3b*` DB/migration tests, `test_phase3c_runtime_and_edge.py` (3), `test_phase3c1_guaranteed_delivery.py` (6), `test_phase3c11_delivery_closure.py` (3) | **34** |
| **3. Pure Unit & Deterministic Math Tests** | OEE A×P×Q reconciliation math, energy trapezoidal integration, Modbus/S7 read-only decoders, scrypt hashing, secret redaction, PLC stale watchdog | `test_oee_and_protocols.py` (unit subset), `test_phase3b_industrial_oee.py` (math subset), `test_phase3b_closure_integrity.py` (math subset), `test_phase3c_runtime_and_edge.py::test_secret_redaction_*` | **12** |
| **Total Executed & Passed** | — | Full `pytest -v` inside `sf-backend` | **51 / 51** |

---

## 4. Files Changed

1. **`backend/app/main.py`**
   - Extracted `create_backend_mqtt_client(*, client_id: str | None = None) -> mqtt.Client` encapsulating the exact production Paho v2 client configuration (`clean_session=False`, `manual_ack_set(True)`, `on_connect`, `on_disconnect`, `on_message = mqtt_on_message`, TLS CA cert, `sf-backend` credentials).
   - Updated `start_mqtt()` to call `create_backend_mqtt_client()` directly so there is zero drift between production and E2E verification.
2. **`backend/tests/test_phase3c12_real_backend_mqtt_e2e.py`**
   - Added real End-to-End Telemetry and Gateway LWT tests exercising real Mosquitto MQTTS 8883, real Paho v2, real production `create_backend_mqtt_client()` + `mqtt_on_message()`, real PostgreSQL 16, and real SQLite WAL Spool.
   - Uses runtime-injected `MQTT_TEST_PUBLISHER_USER` / `MQTT_TEST_PUBLISHER_PASSWORD` environment variables (never hardcoded or committed) to publish as `sf-nodered` without weakening Mosquitto least-privilege ACL (`sf-backend` remains strictly `topic read`).
3. **`docs/PHASE_3C1_2_REAL_BACKEND_MQTT_E2E_REPORT.md`**
   - This verification report.

---

## 5. Actual Verification Results (VM `smart-factor-lab-01`)

### 5.1 Full Test Suite (`pytest -v` inside `sf-backend`)

- **Command:** `docker exec -e MQTT_TEST_PUBLISHER_USER=sf-nodered -e MQTT_TEST_PUBLISHER_PASSWORD=<runtime-loaded> sf-backend pytest -v`
- **Result:** **`51 passed, 0 failed, 0 skipped, 1 warning in 170.13s (0:02:50)`**
- **Key Phase 3C.1.2 E2E lines:**
  - `tests/test_phase3c12_real_backend_mqtt_e2e.py::test_e2e_real_backend_mqtt_telemetry_puback_backpressure_restart_and_spool_recovery PASSED [ 78%]`
  - `tests/test_phase3c12_real_backend_mqtt_e2e.py::test_e2e_real_backend_mqtt_gateway_lwt_puback_spool_idempotency_and_branch_isolation PASSED [ 80%]`

### 5.2 Docker Container Healthchecks (`docker ps`)

| Container | Status |
| --- | --- |
| `sf-backend` | `Up 4 minutes (healthy)` |
| `sf-frontend` | `Up 4 minutes (healthy)` |
| `sf-nodered` | `Up 4 minutes (healthy)` |
| `sf-mosquitto` | `Up 4 minutes (healthy)` |
| `sf-postgres` | `Up 4 minutes (healthy)` |
| `sf-victoriametrics` | `Up 4 minutes (healthy)` |

---

## 6. Architectural Guarantees Preserved & Out-of-Scope Notes

- **Preserved:** On-Premise First, strict Branch Isolation (`f1` vs `f2`), Deny-by-Default RBAC & Audit Logging, PLC Read-Only (`sf-backend` remains strictly `topic read` in Mosquitto ACL), zero secrets committed to Git.
- **Not tested in this phase (out of scope):** Browser UI E2E automation (Playwright) and live physical factory floor PLC/energy-meter hardware integration (scheduled for field commissioning).
