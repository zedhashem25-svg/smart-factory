# Smart Factory – Project Structure & System Architecture

**Repository:** `https://github.com/zedhashem25-svg/smart-factory`  
**Branch:** `main`  
**Described Code / Runtime Baseline Commit:** `f7e33fd525869e4b0808e6a808bfd5d1deacce02` (Phase 3C.1.2.1 — last code/test commit deployed & verified on `smart-factor-lab-01`)  
**Initial Documentation Commit:** `cae084b79810be18ba74eec4eceb568cd4fb775f` *(updated by this corrective documentation review)*  
**Verified Runtime Environment:** Live VM `smart-factor-lab-01` (VirtualBox NAT lab VM — no physical OT/plant network attached; Docker Compose, PostgreSQL 16 at Alembic `0014_phase3c11_delivery_int`, Mosquitto 2 MQTTS 8883, VictoriaMetrics, Node-RED, FastAPI Backend, React/Nginx Frontend — 53/53 backend tests passing).

> This document reflects the **actual code, configuration, schema, and runtime state** currently present in the repository and verified on `smart-factor-lab-01`. Where a component is simulated, rule-based, or template-only, it is explicitly labeled as such.

---

## 1. Project Structure

```text
smart-factory/
├── .env.example                          # On-prem branch environment template (zero secrets)
├── .gitignore                            # Excludes .env, certs, passwd, runtime data, node_modules
├── docker-compose.yml                    # Full 7-service on-prem stack (6 default + 1 engineering profile)
├── plan.md / TODO.md                     # Historical roadmap & phase tracking notes
│
├── backend/                              # FastAPI Industrial Core, OEE Engine, Auth/RBAC, MQTT, Spool
│   ├── Dockerfile                        # python:3.12-slim; runs `alembic upgrade head && uvicorn app.main:app`
│   ├── requirements.txt                  # FastAPI 0.115.6, psycopg 3.2.3 + pool, paho-mqtt 2.1.0, Alembic 1.14.0
│   ├── alembic.ini                       # Alembic configuration pointing to backend/alembic
│   ├── sample-telemetry.json             # Sample telemetry payload fixture
│   ├── alembic/
│   │   ├── env.py                        # Reads DATABASE_URL from env and runs SQL/DDL migrations
│   │   └── versions/                     # 14 sequential migrations (0001_initial_telemetry -> 0014_phase3c11_delivery_int)
│   ├── app/                              # 11 Python modules (~8,770 lines total)
│   │   ├── main.py                       # FastAPI lifespan, 45 routes (44 HTTP + /ws), MQTT client, ingestion
│   │   ├── db.py                         # psycopg_pool (min 2..max 16) + transactional db_connection()
│   │   ├── auth.py                       # scrypt password hashing, HttpOnly sessions, DB IP rate limiter, lockout
│   │   ├── rbac.py                       # Role/permission matrix, CSRF check, ingest API key, AuditTrail
│   │   ├── repositories.py               # Branch-scoped PostgreSQL CRUD (OperationalRepository)
│   │   ├── oee_engine.py                 # Real A×P×Q OEE, shift breaks, downtime overlap merging, 3-phase/trapezoidal energy
│   │   ├── commercial.py                 # Shift financial KPIs, work orders, alerts, downtime Pareto, ROI calculator
│   │   ├── enterprise.py                 # Enterprise suite aggregator, CMMS, ERP connectors (simulated sync), rule-based AI, PLC safety interlocks
│   │   ├── protocols.py                  # Pure read-only Modbus TCP (FC03/FC04) & Siemens S7 DB100 decoders
│   │   ├── spool.py                      # SQLite WAL Store-and-Forward buffer, capacity guard, dead-letter, 20-field conflict tracking
│   │   └── runtime_obs.py                # Structured JSON logging with secret redaction, X-Correlation-ID, RuntimeHealthTracker
│   └── tests/                            # 14 pytest files (53 tests covering security, OEE, migrations, real Mosquitto/PG16 E2E)
│
├── frontend/                             # React + Vite SPA served behind Nginx reverse proxy
│   ├── Dockerfile                        # Multi-stage: node:22-alpine build -> nginx:1.27-alpine (HTTP 80 + self-signed HTTPS 443)
│   ├── package.json                      # React + Vite (zero heavy UI/chart frameworks; custom CSS tokens & SVG/DOM charts)
│   ├── index.html                        # SPA entry point
│   └── src/
│       ├── main.jsx                      # React root mount
│       ├── App.jsx                       # Auth gate, hash router (#/<page>?tab=&m=), 5s polling + throttled /ws, global modals
│       ├── config/navigation.js          # 5 navigation domains, 11 authenticated pages (AR/EN)
│       ├── services/api.js               # Unified fetch client (credentials:'include', X-Requested-With CSRF header) & getWsUrl()
│       ├── utils/format.js               # Bilingual formatting helpers (numbers, EGP, durations, timestamps)
│       ├── styles/ (tokens.css, app.css) # Dark/Light industrial theme tokens & RTL/LTR layout
│       ├── components/                   # Sidebar, Topbar, Modals (Downtime & WorkOrder), UiPrimitives
│       └── pages/                        # 12 pages (LoginPage + 11 operational/admin pages)
│
├── deploy/                               # On-premises service configurations & security templates
│   ├── nginx.conf                        # Reverse proxy (/api/, /health, /ws -> backend:8000) + SPA fallback + TLS 1.2/1.3
│   ├── mosquitto.conf                    # MQTTS 8883 only, allow_anonymous false, persistence true, ACL + passwd + TLS
│   ├── mosquitto/acl.template            # Least-privilege branch ACL: sf-nodered (write-only), sf-backend (read-only)
│   ├── nodered/settings.js               # Fail-closed adminAuth (bcrypt env hash), httpNodeRoot disabled by default
│   ├── nodered/flows.json                # Tab 1: Active 5-machine simulator; Tab 2: Disabled initial S7 & Modbus machine example templates (NOT universal register maps)
│   ├── nodered/package.json              # node-red-contrib-s7@^3.1.0, node-red-contrib-modbus@^5.43.0
│   ├── grafana/provisioning/             # Optional engineering-profile Grafana datasource provisioning
│   └── SECURITY_README.md                # On-prem TLS/credential setup guidance
│
└── docs/                                 # Architecture, research, field commissioning, and phase verification reports (35+ docs)
```

---

## 2. System Architecture

Smart Factory follows an **On-Premise Autonomous Branch Architecture** (MINJ-inspired stack). Each factory branch runs a self-contained Docker Compose server (`LOCAL_BRANCH_ID=f1` by default) with zero cloud dependency for telemetry ingestion, persistence, or operations.

```mermaid
flowchart LR
    subgraph OT["OT / Plant Edge (Read-Only)"]
        PLC["PLCs & Energy Meters\n(Siemens S7 / Modbus TCP)\n[Templates Disabled in Lab]"]
        SIM["Node-RED Simulator Tab\n(M-001..M-005, 1 msg/s)\n[ACTIVE in Lab]"]
    end

    subgraph EDGE["Edge Gateway & Broker (sf-internal)"]
        NR["sf-nodered\nNode-RED\n(127.0.0.1:1880)"]
        MQ["sf-mosquitto\nMosquitto 2\nMQTTS :8883 (TLS + ACL)"]
    end

    subgraph CORE["Backend Core (sf-internal)"]
        BE["sf-backend\nFastAPI + Uvicorn (:8000)\nPaho v2 Manual PUBACK"]
        SP[("SQLite WAL Spool\n/var/lib/smartfactor/spool.db\n(backend-spool volume)")]
    end

    subgraph STORAGE["Persistent Data Stores (sf-internal)"]
        PG[("sf-postgres\nPostgreSQL 16\n25 Tables (Alembic 0014)")]
        VM[("sf-victoriametrics\nVictoriaMetrics\n30d Retention (:8428)")]
    end

    subgraph UI["User Interface (sf-internal)"]
        FE["sf-frontend\nNginx 1.27 + React SPA\nHTTP :3000 / HTTPS :3443"]
        USR["Operator / Engineer / Admin\nBrowser"]
    end

    PLC -. "S7 Port 102 / Modbus Port 502\n(Read-Only, Disabled in Lab)" .-> NR
    SIM --> NR
    NR -- "MQTTS 8883 QoS 1\nuser: sf-nodered (write-only)" --> MQ
    MQ -- "MQTTS 8883 QoS 1\nuser: sf-backend (read-only)\nManual PUBACK" --> BE
    BE -- "Primary Durable Write\n(psycopg_pool)" --> PG
    BE -- "Influx Line Protocol\n(Best-Effort + Spool)" --> VM
    BE <-- "Fallback Store-and-Forward\n(when PG/VM unavailable)" --> SP
    FE -- "Reverse Proxy\n/api/*, /health, /ws" --> BE
    USR -- "HTTPS :3443 / HTTP :3000\nHttpOnly Cookie + CSRF + WS" --> FE
```

### Service Roles & Inter-Service Dependencies

| Service | Container | Responsibility | Key Dependencies |
| --- | --- | --- | --- |
| **Mosquitto 2** | `sf-mosquitto` | Authenticated TLS MQTT broker (QoS 1, persistent sessions up to 7d, branch ACL) | None (leaf service) |
| **PostgreSQL 16** | `sf-postgres` | System of record for telemetry, OEE master data, downtime, CMMS, auth/RBAC, audit logs, dedup/conflict archives | None (leaf service) |
| **VictoriaMetrics** | `sf-victoriametrics` | High-speed time-series metrics store (30-day retention, InfluxDB line protocol write endpoint) | None (leaf service) |
| **Node-RED** | `sf-nodered` | Edge gateway (lab simulator active; initial read-only Siemens S7 & Modbus TCP machine example templates installed & disabled — not universal device maps, no standalone energy-meter flow yet) | `mosquitto` (`service_healthy`) |
| **FastAPI Backend** | `sf-backend` | MQTT QoS 1 subscriber, HTTP/WS API, OEE engine, Auth/RBAC, SQLite WAL Spool flusher | `postgres`, `mosquitto`, `victoriametrics` (`service_healthy`) |
| **Nginx + React Frontend** | `sf-frontend` | Serves compiled React SPA and reverse-proxies `/api/`, `/health`, and `/ws` to `backend:8000` | `backend` (`service_healthy`) |
| **Grafana OSS** *(Optional)* | `sf-grafana` | Engineering diagnostics (`profiles: ["engineering"]`, **not started by default**) | `victoriametrics`, `postgres` (`service_healthy`) |

---

## 3. Backend Deep Dive (`backend/app/`)

The backend is structured as 11 focused Python modules centered on `main.py` (45 FastAPI routes: 44 HTTP + 1 WebSocket `/ws`). All routes except `/health`, `/ready`, `/api/v1/auth/status`, `/api/v1/auth/bootstrap`, `/api/v1/auth/login`, and `/api/v1/telemetry` (which accepts either authenticated session or `X-API-Key` gateway key) enforce **deny-by-default authentication**.

| Domain | Primary Module(s) | Key Endpoints / Functions | Current Status |
| --- | --- | --- | --- |
| **Authentication & Sessions** | `auth.py`, `main.py` | `/api/v1/auth/{status,bootstrap,login,logout,me,change-password}`, `/api/v1/users*`; scrypt hashing, HttpOnly `SameSite=Lax` cookie, `X-Requested-With` CSRF check, DB-backed atomic IP rate limiter (`login_rate_limits`), per-user lockout, atomic single-admin bootstrap | **Complete & Verified** |
| **RBAC & Audit Logging** | `rbac.py`, `repositories.py` | Roles (`system_admin`, `plant_manager`, `production_engineer`, `maintenance_engineer`, `operator`, `viewer`); `require_permission(...)`; branch-scoped `GET /api/v1/audit-logs` | **Complete & Verified** |
| **Branch Isolation** | `auth.py`, `rbac.py`, `repositories.py`, `main.py` | `LOCAL_BRANCH_ID` (`f1`), composite branch keys (`0007`), MQTT topic + payload `factory_id` check, strict SQL `WHERE branch_id = %s` / `factory_id = %s` | **Complete & Verified** |
| **Telemetry Ingestion & MQTT Lifecycle** | `main.py` | `create_backend_mqtt_client()`, `mqtt_on_message()`, `_ingest_internal()`, `POST /api/v1/telemetry`; Paho v2 `clean_session=False`, `manual_ack_set(True)`, durable-before-`PUBACK`, HTTP `503` + `X-Backpressure` | **Complete & Verified** (incl. real Mosquitto + async `event_loop` + `SIGKILL` E2E) |
| **SQLite WAL Store-and-Forward** | `spool.py`, `main.py` | `SpoolBuffer` (`retry_spool`, `retry_spool_gateway_events`, `retry_spool_dead_letter`, `retry_spool_conflicts`); `PRESERVE_UNSENT_REJECT_NEW` capacity guard, 20-field conflict archival, background `spool_flusher_loop` every 5s | **Complete & Verified** |
| **OEE Engine** | `oee_engine.py`, `repositories.py`, `main.py` | `GET /api/v1/oee/report`, `GET/POST /api/v1/shifts`, `PUT /api/v1/oee/target`; exact A×P×Q reconciliation, overnight shifts, explicit `shift_breaks`, interval-merged planned/unplanned downtime, gap/insufficient-data honesty flags | **Complete & Verified** |
| **Energy Monitoring** | `oee_engine.py`, `commercial.py`, `enterprise.py` | Direct cumulative `energy_kwh` meter delta (with reset/corrupt-decrease detection), 3-phase `V×I×PF`, trapezoidal power integration (`kW` over `Δt`), idle power waste tracking | **Complete & Verified** (math & DB); lab data is from simulator |
| **Downtime & Maintenance (CMMS)** | `commercial.py`, `enterprise.py`, `repositories.py` | `POST /api/v1/downtime/annotate`, `PUT /api/v1/work-orders/{id}`, `POST /api/v1/cmms/work-orders`, `PUT /api/v1/cmms/work-orders/{id}/status`, `GET/POST/DELETE /api/v1/assets*` | **Complete & Verified** (note: spare-parts catalog is static reference data) |
| **Alerts & Alarm Rules** | `commercial.py`, `enterprise.py`, `repositories.py` | `GET/POST/DELETE /api/v1/alarm-rules*`, `POST /api/v1/alerts/{id}/ack`; evaluates live telemetry against DB `alarm_rules` | **Partially Complete** (`alarm_rules` DB-backed; `system_alerts` table currently 0 rows—active alerts evaluated dynamically) |
| **OT Safety & PLC Protocols** | `protocols.py`, `enterprise.py`, `main.py` | `POST /api/v1/protocols/{modbus,s7}/decode`, `POST /api/v1/control/command`; strict PLC Read-Only (`ReadOnlyProtocolViolationError` blocks write function codes; `evaluate_control_command` blocks `PLC_START/STOP/WRITE`) | **Complete & Verified** (decoders unit-tested; no live PLC hardware tested) |
| **ERP Integration** | `enterprise.py`, `repositories.py`, `main.py` | `POST /api/v1/integrations/erp`, `POST /api/v1/integrations/erp/{id}/sync` | **Simulated Sync** (persists connector & sync log to PG16, does **not** perform real outbound HTTP/XML-RPC calls) |
| **Advisory Analytics ("AI")** | `enterprise.py`, `main.py` | `POST /api/v1/ai/ask`, `generate_ai_insights()` | **Rule-Based / Deterministic** (keyword matching over live PG metrics; not ML/LLM; contains minor hardcoded lab references like `M-004`/`CMMS-2026-01`) |
| **Runtime Health & Observability** | `runtime_obs.py`, `main.py` | `GET /ready`, `GET /health`, `GET /api/v1/system/runtime`, `CorrelationIdMiddleware` (`X-Correlation-ID`), JSON structured logging with secret redaction | **Complete & Verified** |

---

## 4. Frontend Deep Dive (`frontend/src/`)

- **Stack & Build:** React + Vite (`frontend/package.json`), compiled into static assets served by `nginx:1.27-alpine`. Supports Arabic (`rtl`, default) and English (`ltr`), plus Dark/Light themes via CSS custom properties (`styles/tokens.css`, `styles/app.css`).
- **Routing:** Custom lightweight hash router in `App.jsx` (`parseHashRoute()` supporting `#/<page>?tab=<tab>&m=<machine>` across 11 authenticated pages defined in `config/navigation.js`). No external router library.
- **API Client (`services/api.js`):** Single `requestJson()` wrapper sending `credentials: 'include'` (HttpOnly session cookie) and `X-Requested-With: SmartFactory` (CSRF protection) on all requests; relative base path proxied by Nginx to `backend:8000`.
- **Auth Flow (`App.jsx` + `LoginPage.jsx`):** On mount, calls `GET /api/v1/auth/status` (`initialized`, `branch_id`). If uninitialized, displays first-time Admin Bootstrap form (`POST /api/v1/auth/bootstrap`); otherwise checks `GET /api/v1/auth/me` and shows login form (`POST /api/v1/auth/login`) if `401`. Any `401` on subsequent API calls clears `currentUser` and returns to `LoginPage`.
- **State & Real-Time Updates (`App.jsx`):**
  - Central React state (`suite`, `currentUser`, `wsConnected`, `roiResult`) held in `App.jsx` and passed down as props to pages.
  - Opens authenticated WebSocket (`getWsUrl()` → `/ws` via Nginx upgrade). Incoming `{type: "telemetry"}` frames trigger a **throttled** `fetchSuite()` (max once every 2.5s when `!document.hidden`), backed by a 5-second visibility-aware polling interval.
- **Data Source Indicators:** `DashboardPage.jsx` and `MachinesPage.jsx` display explicit badges distinguishing live `simulator` telemetry from `plc` telemetry based on the `data_source` field persisted in PostgreSQL.

### Frontend Page-by-Page Data Reality

| Page | File | Primary Data Source(s) | Reality / Caveats |
| --- | --- | --- | --- |
| **Login / Bootstrap** | `LoginPage.jsx` | `/api/v1/auth/{status,bootstrap,login}` | **Real Backend Auth** |
| **Live Dashboard** | `DashboardPage.jsx` | `suite` (`/api/v1/enterprise/suite`) | **Real Backend + PG16** (values currently fed by Node-RED simulator) |
| **Machines & Shop Floor** | `MachinesPage.jsx` | `suite.machines` + Downtime modal | **Real Backend + PG16** (simulator telemetry in lab) |
| **Production, OEE & Downtime** | `ProductionOeePage.jsx` | Direct `GET /api/v1/oee/report?shift_code=...` + `suite` + WorkOrder & Downtime modals | **Real OEE Engine + PG16** (shift/break master-data CRUD UI not yet built; uses API/defaults) |
| **Energy & Utilities** | `EnergyPage.jsx` | `suite` (energy KPIs, idle waste, 3-phase telemetry) | **Real Backend + PG16** (simulator telemetry in lab; no real utility sub-meters yet) |
| **Maintenance & Assets** | `MaintenanceAssetsPage.jsx` | `suite.cmms` + `POST/PUT /api/v1/cmms/work-orders*` | **Real PG16 CMMS & Assets**; **Spare Parts tab is read-only static reference catalog** |
| **Alarms & Events** | `AlarmsPage.jsx` | `suite.alarms_center` + `POST /api/v1/alerts/{id}/ack` | **Real Backend** (rule creation/deletion UI not yet exposed; Backend API exists) |
| **Reports, Export & ROI** | `ReportsPage.jsx` | `GET /api/v1/reports/shift.csv` + `POST /api/v1/roi/calculate` | **Real CSV Export** + **Deterministic ROI Simulator** (user-entered financial assumptions) |
| **Advisory Analytics ("AI")** | `AiAssistantPage.jsx` | `suite.ai_assistant` + `POST /api/v1/ai/ask` | **Rule-Based Advisory Q&A** (not ML/LLM) |
| **OT Safety & Control** | `ControlCenterPage.jsx` | `suite.control_center` + `POST /api/v1/control/command` | **Real Interlock & Audit Log** (strictly blocks PLC writes; logs MES setpoints only) |
| **ERP Integrations** | `IntegrationsPage.jsx` | `suite.erp` + `POST /api/v1/integrations/erp*` | **Config Persisted in PG16; Sync Action is Simulated** (no real external ERP HTTP calls) |
| **Branch & System Admin** | `AdminSettingsPage.jsx` | Direct `GET /api/v1/system/runtime` + `/api/v1/users*` + `/api/v1/auth/change-password` + `suite` | **Real Runtime Health, Spool Counters, User Management & Audit Logs** |

---

## 5. Database Documentation (PostgreSQL 16 + Alembic)

Verified live on `sf-postgres` at Alembic head **`0014_phase3c11_delivery_int`** (25 tables total in `public` schema).

### 5.1 Alembic Migration History (`backend/alembic/versions/`)

| # | Revision ID | Key Schema Changes |
| --- | --- | --- |
| 0001 | `0001_initial_telemetry` | Created `telemetry` |
| 0002 | `0002_rbac_audit_log` | Created `audit_logs` |
| 0003 | `0003_commercial_suite` | Created `work_orders`, `downtime_events`, `system_alerts` |
| 0004 | `0004_enterprise_suite` | Created `factory_sites`, `machine_profiles`, `assets_registry`, `alarm_rules`, `cmms_work_orders`, `erp_connections`, `erp_sync_logs`, `control_command_logs` |
| 0005 | `0005_auth_and_branch_foundation` | Created `branches`, `users`, `user_sessions`, `system_settings`; added branch scoping foundations |
| 0006 | `0006_security_closure_fixes` | Created `login_rate_limits` (atomic multi-worker DB IP rate limiter) |
| 0007 | `0007_composite_branch_keys` | Enforced composite branch-scoped unique keys on `work_orders`, `erp_connections`, `system_settings` |
| 0008 | `0008_industrial_data_and_oee` | Created `shifts`, `telemetry_dedup_archive`; added unique `(factory_id, machine_id, ts)` on `telemetry`, `data_source`, `energy_kwh`, branch FKs/indexes on `machine_profiles`, `assets_registry`, `alarm_rules`, `downtime_events` |
| 0009 | `0009_phase3b_closure_integrity` | Added `timezone` on `branches`, `started_at`/`ended_at`/`category` on `downtime_events`, `conflict_reason` on `telemetry_dedup_archive` |
| 0010 | `0010_phase3b1_shift_breaks` | Created `shift_breaks`, `downtime_integrity_audit`; tightened `downtime_events` time-range constraints |
| 0011 | `0011_phase3b2_hist_integrity` | Created `telemetry_dedup_reclassification_audit`; historical 20-field reclassification & downtime audit backfill |
| 0012 | `0012_phase3b3_evidence_class` | Strict 20-key completeness validation (`unverifiable_incomplete_archive` vs `payload_conflict`) |
| 0013 | `0013_phase3b3_audit_evidence` | Separated `missing_keys` from `differing_fields` in `telemetry_dedup_reclassification_audit` (append-only evidence preservation) |
| 0014 | `0014_phase3c11_delivery_int` | Created `gateway_events` (durable idempotent LWT store with `event_key`); added `conflict_key` unique index on `telemetry_dedup_archive` |

### 5.2 All 25 PostgreSQL Tables (Live Row Counts Verified on `smart-factor-lab-01`)

| Table | Purpose | Branch Column / Isolation | Live Rows | Active Usage Status |
| --- | --- | --- | ---: | --- |
| `telemetry` | Raw machine telemetry (`UNIQUE (factory_id, machine_id, ts)`) | `factory_id` | 29,002 | **Actively Used** (MQTT + HTTP ingestion, OEE & energy queries) |
| `telemetry_dedup_archive` | Preserves duplicate/conflicting telemetry payloads (`UNIQUE conflict_key`) | `factory_id` | 175 | **Actively Used** (PG & VM conflict archival) |
| `telemetry_dedup_reclassification_audit` | Append-only audit of historical archive reclassifications (`missing_keys` vs `differing_fields`) | `factory_id` | 4 | **Actively Used** (migration & integrity evidence) |
| `gateway_events` | Durable Gateway LWT / disconnect events (`UNIQUE event_key`) | `branch_id` | 21 | **Actively Used** (MQTT LWT durable-before-PUBACK + spool flush) |
| `shifts` | Branch shift schedules (`code`, `start_time`, `end_time`, overnight support) | `branch_id` (FK → `branches`) | 3 | **Actively Used** (OEE Engine) |
| `shift_breaks` | Planned breaks inside shifts (`FK shift_id → shifts`) | via `shifts.branch_id` | 3 | **Actively Used** (OEE Engine planned downtime deduction) |
| `machine_profiles` | Machine master data (ideal cycle time, rated power, tariffs) | `branch_id` | 5 | **Actively Used** (OEE, Energy, Commercial KPIs) |
| `work_orders` | Active production work orders per machine (`UNIQUE (branch_id, machine_id)`) | `branch_id` | 5 | **Actively Used** (Production & OEE) |
| `downtime_events` | Annotated downtime intervals (`started_at`, `ended_at`, `category`: `PLANNED`/`UNPLANNED`) | `branch_id` | 20 | **Actively Used** (OEE Availability & Downtime Pareto) |
| `downtime_integrity_audit` | Records legacy/anomalous downtime intervals detected during migrations | `branch_id` | 0 | **Conditional** (0 anomalies on clean data) |
| `assets_registry` | Industrial asset inventory | `branch_id` | 6 | **Actively Used** (Maintenance & Assets page) |
| `cmms_work_orders` | Maintenance work orders (`OPEN` / `IN_PROGRESS` / `COMPLETED`) | `branch_id` | 24 | **Actively Used** (CMMS page & API) |
| `alarm_rules` | Threshold rules for live telemetry alarming | `branch_id` | 5 | **Actively Used** (Alarms evaluation) |
| `control_command_logs` | Immutable log of blocked PLC commands & logged MES setpoints | `branch_id` | 20 | **Actively Used** (OT Safety & Control page) |
| `branches` | Authoritative branch registry (`branch_id`, `timezone`) | `branch_id` (PK) | 2 | **Actively Used** (Branch isolation & local shift date math) |
| `users` | Local user accounts (`scrypt` hash, `role`, `branch_id`, lockout fields) | `branch_id` | 1 | **Actively Used** (Auth & User Management) |
| `user_sessions` | Server-side session tokens (`token_hash`, `expires_at`, `revoked_at`) | via `users` | 1 | **Actively Used** (HttpOnly cookie auth) |
| `login_rate_limits` | Atomic per-IP login failure counters & lockout windows | Global (IP-scoped) | 0 | **Conditional** (populated during failed login bursts) |
| `audit_logs` | Security & operational audit trail (RBAC denials, writes, logins) | `branch_id` | 1,190 | **Actively Used** |
| `system_settings` | Branch-scoped key/value settings (`UNIQUE (branch_id, setting_key)`) | `branch_id` | 3 | **Actively Used** (`ideal_cycle_time_ms`, etc.) |
| `erp_connections` | Registered ERP connector metadata (`UNIQUE (branch_id, conn_id)`) | `branch_id` | 0 | **Configured on Demand** (in-memory defaults shown until user saves via API) |
| `erp_sync_logs` | History of simulated ERP sync runs | `branch_id` | 0 | **Configured on Demand** (populated when sync triggered) |
| `system_alerts` | Persisted alert records (created in `0003`) | `branch_id` | 0 | **Unused / Legacy** (alerts currently evaluated dynamically from `alarm_rules` + live telemetry; acks handled in memory/audit) |
| `factory_sites` | Legacy site metadata table (created in `0004`) | `site_id` | 0 | **Unused / Superseded** by `branches` (`0005`) |
| `alembic_version` | Tracks current Alembic schema revision (`0014_phase3c11_delivery_int`) | System | 1 | **System Table** |

### 5.3 SQLite WAL Edge Spool Schema (`/var/lib/smartfactor/spool.db`)

Managed by `backend/app/spool.py` on the `backend-spool` Docker volume (`PRAGMA journal_mode=WAL`, `PRAGMA synchronous=FULL`):
- `retry_spool` — Pending telemetry rows for `postgres` and `victoriametrics` (`max_rows=50000`, `PRESERVE_UNSENT_REJECT_NEW`).
- `retry_spool_gateway_events` — Pending Gateway LWT events awaiting PostgreSQL recovery.
- `retry_spool_dead_letter` — Poisoned/unrecoverable payloads moved after max retry exhaustion.
- `retry_spool_conflicts` — Local conflict audit log before durable PostgreSQL archival.
