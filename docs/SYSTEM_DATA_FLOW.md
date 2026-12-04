# Smart Factory – System Data Flow Documentation

**Repository:** `https://github.com/zedhashem25-svg/smart-factory`  
**Branch:** `main`  
**Described Code / Runtime Baseline Commit:** `f7e33fd525869e4b0808e6a808bfd5d1deacce02` (Phase 3C.1.2.1 — deployed & verified on `smart-factor-lab-01`)  
**Initial Documentation Commit:** `cae084b79810be18ba74eec4eceb568cd4fb775f` *(updated by this corrective documentation review)*

> This document traces the **actual implemented data path** end-to-end — explicitly distinguishing between the **active lab simulator path**, the **disabled initial PLC example templates**, the **unimplemented standalone energy-meter integration**, and the **verified production Backend/MQTT/Storage/Frontend pipeline**. Note that the test VM `smart-factor-lab-01` runs on **VirtualBox NAT** with **no physical or routed OT network connectivity**.

---

## 1. End-to-End Data Flow Overview

```mermaid
sequenceDiagram
    autonumber
    participant SRC as Edge Source (Node-RED Lab Simulator ACTIVE / S7 & Modbus Templates DISABLED)
    participant MQ as Mosquitto 2 (MQTTS :8883, TLS + ACL, QoS 1)
    participant BE as FastAPI Backend (create_backend_mqtt_client + mqtt_on_message)
    participant LOOP as FastAPI Async Event Loop (_ingest_internal)
    participant PG as PostgreSQL 16 (Primary SoR)
    participant VM as VictoriaMetrics (30d TSDB)
    participant SP as SQLite WAL Spool (/var/lib/smartfactor/spool.db)
    participant FE as React Frontend (via Nginx /ws & /api/v1/*)

    SRC->>MQ: PUBLISH QoS 1 (user: sf-nodered, write-only)<br/>factory/f1/line/l1/machine/{id}/telemetry
    MQ->>BE: DELIVER QoS 1 (user: sf-backend, read-only, clean_session=False)
    Note over BE: manual_ack_set(True) — NO auto-PUBACK!
    BE->>BE: JSON parse + Branch check (factory_id == LOCAL_BRANCH_ID)<br/>+ Pydantic Telemetry.model_validate()
    BE->>LOOP: asyncio.run_coroutine_threadsafe(_ingest_internal(item, "mqtt"), event_loop)
    LOOP->>PG: db_insert() -> INSERT INTO telemetry ON CONFLICT DO NOTHING
    alt PostgreSQL Available
        PG-->>LOOP: durable=True (via="postgres", or archived to telemetry_dedup_archive if conflict)
    else PostgreSQL Unavailable
        LOOP->>SP: spool.enqueue("postgres", item)
        alt Spool Has Space (< SPOOL_MAX_ROWS)
            SP-->>LOOP: durable=True (via="spool")
        else Spool Full (PRESERVE_UNSENT_REJECT_NEW)
            SP-->>LOOP: durable=False (SPOOL_CAPACITY_EXCEEDED)
        end
    end
    LOOP->>VM: vm_insert() -> POST /write (Influx Line Protocol; fallback to SQLite spool on outage)
    alt durable == True
        LOOP->>LOOP: _apply_in_memory_telemetry(item)
        LOOP->>FE: hub.broadcast({"type": "telemetry", "data": ...}) over /ws
        LOOP-->>BE: {"durable": True}
        BE->>MQ: client.ack(mid, qos=1) -> Wire-level PUBACK!
    else durable == False (DB Down + Spool Full)
        LOOP-->>BE: {"durable": False} (latest & WS NOT updated!)
        Note over BE,MQ: PUBACK WITHHELD — Mosquitto retains QoS 1 message in persistent session<br/>for redelivery after reconnect or abrupt SIGKILL restart!
    end
    FE->>BE: Throttled GET /api/v1/enterprise/suite (max 1/2.5s on WS + 5s poll)<br/>& GET /api/v1/oee/report (Production/OEE page)
    BE->>PG: Branch-scoped SQL queries + OEE Engine calculation
    PG-->>BE: Rows
    BE-->>FE: JSON Response -> UI Render
```

---

## 2. Stage-by-Stage Technical Breakdown

### Stage 1: Data Source (OT / Edge Layer)

| Path | File / Location | Protocol | Live Status |
| --- | --- | --- | --- |
| **Lab Simulator (`tab-minj`)** | `deploy/nodered/flows.json` (nodes `inject-1s` → `build-telemetry` → `mqtt-out`) | Internal Node-RED JS generator → MQTTS 8883 QoS 1 | **ACTIVE** on `smart-factor-lab-01` (1 msg/sec cycling `M-001`..`M-005`, `data_source: "simulator"`) |
| **Siemens S7 Example Template (`tab-real-plc`)** | `deploy/nodered/flows.json` (nodes `s7-plc-endpoint`, `s7-in-db100`, `s7-to-canonical`) | ISO-on-TCP Port 102 (`node-red-contrib-s7@^3.1.0`), Read-Only example `DB100` offsets | **DISABLED (`disabled: true`)** — initial example targeting `192.168.0.10`, **NOT** a universal S7 data map; omits `data_source: "plc"` and `energy_kwh`; **requires field commissioning & vendor DB mapping** |
| **Modbus TCP Machine Example Template (`tab-real-plc`)** | `deploy/nodered/flows.json` (nodes `modbus-client-ro`, `modbus-read-fc03`, `modbus-to-canonical`) | Modbus TCP Port 502 (`node-red-contrib-modbus@^5.43.0`), Read-Only FC03 example (12 contiguous holding registers) | **DISABLED (`disabled: true`)** — initial machine-telemetry example targeting `192.168.0.20` (`M-MB-01`), **NOT** a universal PLC or energy-meter map; omits `data_source: "plc"` and `energy_kwh`; **requires field commissioning** |
| **Standalone Industrial Energy Meter Integration** | *(Not yet implemented in `flows.json`)* | Modbus TCP / Modbus RTU-over-TCP (vendor-specific IEEE-754 float / cumulative `kWh` register maps) | **NOT IMPLEMENTED** — distinct from the 12-register machine Modbus example above; real `energy_kwh` extraction from a standalone meter (e.g., Schneider/ABB/Janitza) has not been built or field-tested |
| **Backend Protocol Decoders** | `backend/app/protocols.py` + `POST /api/v1/protocols/{modbus,s7}/decode` | HTTP JSON frame decode (pure Python, rejects write function codes via `ReadOnlyProtocolViolationError`) | **Implemented & Unit-Tested** (not in the live MQTT hot path) |
| **HTTP Telemetry Ingest** | `backend/app/main.py` (`POST /api/v1/telemetry`) | HTTPS/HTTP JSON with `X-API-Key` (`TELEMETRY_INGEST_KEY`) or authenticated session | **Implemented & Verified** (returns `202` on durable write, `503` + `X-Backpressure` if both PG down & Spool full) |

**Canonical Telemetry JSON Payload (published by Node-RED):**
```json
{
  "ts": "2026-12-04T13:00:00.000Z",
  "factory_id": "f1",
  "line_id": "l1",
  "machine_id": "M-001",
  "status": 1,
  "state_desc": "RUNNING",
  "total_count": 5842,
  "good_count": 5810,
  "reject_count": 32,
  "cycle_time_ms": 4035,
  "power_kw": 18.4,
  "current_a": 33.2,
  "voltage_v": 385.0,
  "pf": 0.88,
  "temp_c": 59.1,
  "data_source": "simulator"
}
```
*(Important caveats on `data_source` and `energy_kwh`:*
- *In `deploy/nodered/flows.json`, the active lab simulator sets `"data_source": "simulator"`, whereas the disabled `s7-to-canonical` and `modbus-to-canonical` example functions do **not** currently emit `"data_source": "plc"` (leaving `Telemetry.data_source` to fall back to its model default rather than explicitly tagging hardware reads).*
- *Optional cumulative meter field `energy_kwh` is supported by Backend `Telemetry`, PostgreSQL `telemetry`, and `oee_engine.py`, but **neither** the lab simulator **nor** the disabled S7/Modbus example templates extract `energy_kwh` from a physical energy meter yet. Live lab energy calculations therefore rely on trapezoidal `power_kw` integration until a dedicated real energy-meter flow is implemented and field-tested.)*

**Gateway LWT Payload (configured on `broker-mosquitto` in `flows.json` & verified on `factory/f1/gateway/status`):**
```json
{
  "event": "GATEWAY_LWT",
  "factory_id": "f1",
  "line_id": "l1",
  "machine_id": "ALL",
  "status": -1,
  "state_desc": "DISCONNECTED"
}
```
*(Observation: `flows.json` sets `willTopic` to `factory/f1/line/l1/machine/GATEWAY/telemetry` while `mqtt_on_connect` subscribes to both `factory/f1/line/+/machine/+/telemetry` and `factory/f1/gateway/status`, and `mqtt_on_message` intercepts `event == "GATEWAY_LWT"` or `machine_id in {"GATEWAY", "ALL", "*"}` on either topic.)*

---

### Stage 2: MQTT Broker (`sf-mosquitto`)

- **Files:** `deploy/mosquitto.conf`, `deploy/mosquitto/acl` (from `acl.template`), `deploy/mosquitto/passwd`, `deploy/mosquitto/certs/`.
- **Protocol & Security:** MQTTS only (`listener 8883`, TLS with local CA cert), `allow_anonymous false`.
- **Least-Privilege ACL:**
  - `sf-nodered` → `topic write` ONLY on `factory/f1/line/+/machine/+/telemetry` and `factory/f1/gateway/status`.
  - `sf-backend` → `topic read` ONLY on `factory/f1/line/+/machine/+/telemetry` and `factory/f1/gateway/status` (enforces PLC Read-Only at broker level).
- **Persistence & Queuing:** `persistence true`, `persistent_client_expiration 7d`, `max_queued_messages 5000`, `max_inflight_messages 40`. Unacknowledged QoS 1 messages remain queued across Backend restarts and abrupt `SIGKILL` crashes.

---

### Stage 3: Backend Ingestion (`backend/app/main.py`)

- **Client Factory:** `create_backend_mqtt_client()` creates a Paho MQTT v2 client (`CallbackAPIVersion.VERSION2`, `clean_session=False`, `manual_ack_set(True)`, TLS verified against `/run/mqtt-certs/ca.crt`).
- **Callback (`mqtt_on_message`):**
  1. Parses JSON (malformed payloads are logged as `mqtt.message_parse_error` and ACKed so they do not poison the queue).
  2. Enforces **branch isolation**: if `raw["factory_id"] != LOCAL_BRANCH_ID`, logs `mqtt.cross_branch_rejected`, discards without storing, and ACKs.
  3. **Gateway LWT branch:** calls `persist_gateway_event()` (PostgreSQL `gateway_events` with transport-independent `event_key`, falling back to SQLite `retry_spool_gateway_events`). Only if `durable == True` does it call `handle_gateway_lwt()`, broadcast over WebSocket, and send `client.ack(mid, qos)`.
  4. **Telemetry branch:** validates via `Telemetry.model_validate(raw)`, then dispatches `_ingest_internal(item, source="mqtt")` onto the live FastAPI `asyncio` event loop via `asyncio.run_coroutine_threadsafe(...).result(timeout=10.0)` (synchronous fallback only if `event_loop` is absent).
  5. **Durable-Before-PUBACK:** `client.ack(mid, qos)` is invoked **strictly after** `res["durable"] is True`. If `False`, logs `telemetry.delivery_failed` + `mqtt.puback_withheld_not_durable`, leaves `latest` untouched, and returns `False` without sending `PUBACK`.

---

### Stage 4: Storage, Deduplication & Store-and-Forward

1. **PostgreSQL 16 (`db_insert` / `db_write_raw` in `main.py`, `db.py`):**
   - Uses `psycopg_pool` (`DB_POOL_MIN_SIZE=2`, `DB_POOL_MAX_SIZE=16`).
   - Inserts into `telemetry` with `ON CONFLICT (factory_id, machine_id, ts) DO NOTHING`.
   - If a conflict occurs, compares all **20 telemetry fields** against the existing row: identical replays are silently deduplicated; differing payloads are durably archived into `telemetry_dedup_archive` (`ON CONFLICT (conflict_key) DO NOTHING` for crash-safe idempotency).
2. **VictoriaMetrics (`vm_insert` in `main.py`):**
   - Writes InfluxDB line protocol to `http://victoriametrics:8428/write`. On outage, spools into SQLite `retry_spool` (`target='victoriametrics'`). If a VM spool row has a 20-field conflict on flush, it is archived to PostgreSQL (`spool_conflict_flush_vm`) before deletion from SQLite.
3. **SQLite WAL Spool (`backend/app/spool.py` + `spool_flusher_loop` in `main.py`):**
   - Activated automatically when PostgreSQL or VictoriaMetrics is unreachable.
   - Enforces `SPOOL_MAX_ROWS` (default `50000`) with policy **`PRESERVE_UNSENT_REJECT_NEW`** (never drops older unsent rows; triggers backpressure instead).
   - Background task `spool_flusher_loop` flushes pending rows every 5 seconds once targets recover; unrecoverable rows move to `retry_spool_dead_letter`.

---

### Stage 5: API, WebSocket & Frontend Delivery

1. **WebSocket Push (`ConnectionHub` in `main.py`, `/ws`):**
   - Authenticated via the browser's `HttpOnly` session cookie on handshake (`4401` close code if invalid).
   - `_ingest_internal()` broadcasts `{"type": "telemetry", "data": ...}` only after durable persistence succeeds.
   - **Important implementation detail:** `App.jsx` does **not** directly patch individual machine rows from the WS payload; instead, WS messages act as a **real-time invalidation trigger** calling a throttled `fetchSuite()` (`GET /api/v1/enterprise/suite`, at most once per 2.5 seconds while tab is visible), complemented by a 5-second polling fallback.
2. **REST API Read Paths:**
   - `GET /api/v1/enterprise/suite` — Main unified payload consumed by `App.jsx` and passed down to most pages (live machines, financial KPIs, OEE summary, CMMS, alarms, ERP config, control logs, rule-based AI insights).
   - `GET /api/v1/oee/report?shift_code=...` — Called directly by `ProductionOeePage.jsx` to render exact PostgreSQL-backed A×P×Q OEE, shift breaks, downtime categories, and energy breakdown (`oee_engine.py`).
   - `GET /api/v1/system/runtime` — Called directly by `AdminSettingsPage.jsx` to display live component health (`postgres`, `mosquitto`, `victoriametrics`, `nodered`, `edge_spool`) and SQLite spool counters.
   - `GET /api/v1/reports/shift.csv` — Direct CSV download from `ReportsPage.jsx`.

---

## 3. Verified vs. Unverified Segments Summary

| Segment | Verification Evidence | Status |
| --- | --- | --- |
| Node-RED Lab Simulator → Mosquitto MQTTS → Backend → PG16/VM → Frontend | Live on `smart-factor-lab-01` (29,002+ telemetry rows in PG16; all 6 containers `healthy`) | **Working Live (Simulated Source)** |
| MQTT QoS 1 Durable-Before-PUBACK, Async `event_loop`, `SIGKILL` Crash Recovery, Spool & LWT | Verified by 53/53 `pytest` suite including `test_phase3c12_real_backend_mqtt_e2e.py` & `test_phase3c121_production_loop_and_abrupt_restart.py` against live Mosquitto 8883 + PG16 | **Implemented & Verified** |
| Real Physical PLC (Siemens S7 / Modbus TCP) & Power Meter → Node-RED | Only disabled templates exist in `flows.json` (`tab-real-plc`); decoders unit-tested in `test_oee_and_protocols.py` | **Not Yet Field-Tested** |
| Browser End-to-End UI Rendering & WebSocket Flow | Verified manually during Phase 2/3A/3C; no automated Playwright/Cypress browser test suite in repo | **Partially Verified** |
