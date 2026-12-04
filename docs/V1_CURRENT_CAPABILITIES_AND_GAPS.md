# Smart Factory – Current Capabilities, Limitations & V1 Gap Analysis

**Repository:** `https://github.com/zedhashem25-svg/smart-factory`  
**Branch:** `main`  
**Described Code / Runtime Baseline Commit:** `f7e33fd525869e4b0808e6a808bfd5d1deacce02` (Phase 3C.1.2.1 — deployed & verified on `smart-factor-lab-01`)  
**Initial Documentation Commit:** `cae084b79810be18ba74eec4eceb568cd4fb775f` *(updated by this corrective documentation review)*  
**Test Suite Evidence:** **53 / 53** backend tests passing on live VM `smart-factor-lab-01` (VirtualBox NAT lab VM — no live OT/plant network attached; PostgreSQL 16 + Mosquitto MQTTS 8883 + Node-RED + VictoriaMetrics).

> This document provides an **honest, evidence-backed engineering assessment** of what works today, what is simulated or incomplete, and what is required before commercial **Smart Factory V1** deployment on a real factory floor — without expanding scope into ML, Operations Research, or Digital Twin.

---

## 1. Module-by-Module Capability Classification

| Module / Capability | Classification | Evidence (Files & Executed Tests) | Factory Deployment Blockers / Notes |
| --- | --- | --- | --- |
| **Authentication, Sessions, Lockout & IP Rate Limiting** | **Implemented and Verified** | `backend/app/auth.py`, `main.py`; `test_oee_and_protocols.py`, `test_phase3a_closure.py`, `test_phase3a_final_hardening.py` (incl. multi-process atomic rate limiter) | Production HTTPS should set `COOKIE_SECURE=true` and replace Nginx self-signed cert with factory CA/TLS cert. |
| **RBAC, CSRF & Branch-Scoped Audit Logging** | **Implemented and Verified** | `backend/app/rbac.py`, `repositories.py`; `test_oee_and_protocols.py`, `test_phase3a_closure.py` | None for V1 core. |
| **Branch Isolation (`LOCAL_BRANCH_ID`, Composite Keys, MQTT Boundary)** | **Implemented and Verified** | `migrations 0005, 0007, 0008`; `test_phase3a_closure.py`, `test_phase3a_final_hardening.py`, `test_phase3c12*.py` | None for single-branch autonomous on-prem deployment. |
| **MQTT QoS 1 Ingestion, Durable-Before-PUBACK & `SIGKILL` Crash Recovery** | **Implemented and Verified** | `backend/app/main.py`, `deploy/mosquitto.conf`, `acl.template`; `test_phase3c1*.py`, `test_phase3c11*.py`, `test_phase3c12*.py`, `test_phase3c121*.py` (real Mosquitto 8883 + async `event_loop` + `SIGKILL`) | Ready for production load testing under real factory message rates. |
| **SQLite WAL Store-and-Forward Spool & 20-Field Conflict Archival** | **Implemented and Verified** | `backend/app/spool.py`, `migrations 0008..0014`; `test_phase3b*.py`, `test_phase3c*.py` | Ready; monitor disk usage on `backend-spool` volume during prolonged outages. |
| **OEE Engine (A×P×Q, Shifts, Breaks, Overnight, Downtime Overlap Merging)** | **Implemented and Verified** | `backend/app/oee_engine.py`, `migrations 0008..0013`; `test_phase3b*.py` (all 13 Phase 3B tests) | **UI Gap:** Frontend does not yet provide CRUD screens for `shifts`, `shift_breaks`, or `machine_profiles` (only Backend APIs exist). |
| **Energy Monitoring (Cumulative Meter, 3-Phase, Trapezoidal Integration, Idle Waste)** | **Implemented but Partially Verified** (Backend math) / **Not Implemented** (Real Meter Edge Flow) | `backend/app/oee_engine.py`, `commercial.py`, `frontend/src/pages/EnergyPage.jsx`; math & DB verified in `test_phase3b*.py` | Live lab telemetry comes from **simulator** without cumulative `energy_kwh`. **Extracting `energy_kwh` from a standalone physical energy meter is NOT yet implemented** in Node-RED (separate from the 12-register Modbus machine example) and **requires field testing** against real meter hardware. |
| **Downtime Tracking & Pareto Analysis** | **Implemented and Verified** | `backend/app/repositories.py`, `commercial.py`, `Modals.jsx`, `ProductionOeePage.jsx`; `test_phase3b*.py` | Automatic downtime detection from PLC stop-to-run transitions is basic; operator annotation works end-to-end. |
| **Basic Maintenance (CMMS Work Orders & Asset Registry)** | **Implemented but Partially Verified** | `backend/app/enterprise.py`, `repositories.py`, `MaintenanceAssetsPage.jsx` | CMMS CRUD & Assets are PG16-backed, but **Spare Parts tab is a static read-only catalog**; no dedicated automated test suite for CMMS lifecycle or asset deletion UI. |
| **Alarms & Alarm Rules** | **Implemented but Partially Verified** | `backend/app/enterprise.py`, `commercial.py`, `AlarmsPage.jsx`, `alarm_rules` table | Backend CRUD API exists (`/api/v1/alarm-rules`), but Frontend has **no UI to create/edit/delete alarm rules**; `system_alerts` table is currently unused (`0` rows — alerts evaluated dynamically, acks not durably persisted across restarts). |
| **Reports & CSV Export** | **Implemented but Partially Verified** | `GET /api/v1/reports/shift.csv`, `ReportsPage.jsx` | Single shift CSV export + browser print exist; no multi-day date-range report UI, PDF export, or scheduled report generation. |
| **ROI Calculator** | **Mock / Simulation** | `POST /api/v1/roi/calculate`, `ReportsPage.jsx` | Pure financial assumption simulator (intentional commercial sales tool, not factory telemetry). |
| **Runtime Health & Observability (`/ready`, `/health`, `/api/v1/system/runtime`)** | **Implemented and Verified** | `backend/app/runtime_obs.py`, `AdminSettingsPage.jsx`; `test_phase3c_runtime_and_edge.py` | Verified; external alerting (e.g., host disk/RAM monitoring) is outside app scope. |
| **OT Read-Only Safety Interlocks & PLC Protocol Decoders** | **Implemented but Partially Verified** | `backend/app/protocols.py`, `enterprise.py` (`evaluate_control_command`), `ControlCenterPage.jsx`; unit-tested in `test_oee_and_protocols.py` | Decoders are unit-tested only; **zero testing against physical Siemens S7 or Modbus TCP hardware**. |
| **Node-RED Edge Telemetry Collection** | **Mock / Simulation** (Live) / **Incomplete** (Field PLC & Standalone Meter) | `deploy/nodered/flows.json` (`tab-minj` active simulator; `tab-real-plc` disabled initial S7 & Modbus machine example templates) | **Primary blocker for real factory deployment:** Test VM uses VirtualBox NAT with **no OT network**. Existing S7 (`DB100`) & Modbus (`M-MB-01` 12-register) templates are **initial examples only** (not universal device maps), **omit `data_source: "plc"`**, and **do not extract `energy_kwh`**. Separate standalone energy-meter integration is not implemented yet. **All OT connectivity requires field testing.** |
| **Frontend React Dashboard & WebSocket UI** | **Implemented but Partially Verified** | `frontend/src/**` (12 pages, Nginx reverse proxy) | **No automated frontend/browser tests** (no Vitest/Playwright); UI verified manually only. |
| **ERP Integration (Odoo / ERPNext / REST)** | **Mock / Simulation** | `backend/app/enterprise.py` (`register_or_update_erp`, `trigger_erp_sync`), `IntegrationsPage.jsx` | Connector config and sync logs persist in PG16, but **`trigger_erp_sync` performs zero real outbound HTTP/XML-RPC calls**. |
| **Advisory Analytics ("AI Assistant")** | **Mock / Simulation** (Rule-Based) | `backend/app/enterprise.py` (`generate_ai_insights`, `answer_ai_question`), `AiAssistantPage.jsx` | Deterministic keyword-matching over PG metrics with a few hardcoded lab machine/CMMS strings (`M-004`, `CMMS-2026-01`). Out of V1 scope for ML/LLM. |
| **Automated PostgreSQL Backup / Restore & TLS Certificate Lifecycle** | **Not Implemented** | `docker-compose.yml`, `deploy/SECURITY_README.md` | No automated `pg_dump` cron/retention script or cert renewal runbook automated in repo; Nginx uses build-time self-signed cert. |

---

## 2. Smart Factory V1 Commercial Readiness Assessment

Evaluating the current codebase strictly against the **8 core V1 commercial pillars**:

| V1 Pillar | What Exists Today | What Is Missing for Commercial V1 | V1 Readiness |
| --- | --- | --- | --- |
| **1. Machine Monitoring** | Live status (`RUNNING`/`IDLE`/`FAULT`/`DISCONNECTED`), cycle time, temperature, power/current/voltage/PF, Gateway LWT durability, stale watchdog, data-source badges (`plc` vs `simulator`), WebSocket + 5s polling. | Field commissioning with real PLCs (enable `tab-real-plc`, add `data_source: "plc"` in S7/Modbus templates, validate real cycle/counter rollover handling on actual hardware). | **~80% Ready** |
| **2. Production Monitoring** | Work orders per machine (`work_orders`), `total_count`/`good_count`/`reject_count` tracking, shift completion %, PostgreSQL deduplication & conflict archival. | Work order history/lifecycle (currently 1 active row per `(branch_id, machine_id)` updated in place; no completed work-order archive or batch/lot tracking). | **~70% Ready** |
| **3. OEE** | Industrial-grade `oee_engine.py` with exact A×P×Q math, overnight shifts, explicit `shift_breaks`, interval-merged planned/unplanned downtime, gap honesty flags, `/api/v1/oee/report` UI integration. | Admin UI for managing `shifts`, `shift_breaks`, and `machine_profiles` (Backend APIs already exist, Frontend CRUD forms missing); historical multi-day OEE trend charts. | **~85% Ready** |
| **4. Energy Monitoring** | Cumulative meter delta (with reset/corrupt protection), 3-phase `V×I×PF`, trapezoidal `kW` integration, idle power waste calculation, `EnergyPage.jsx`. | Real Modbus TCP energy meter commissioning (passing cumulative `energy_kwh` from Node-RED), configurable electricity tariff UI per branch/time-of-use. | **~75% Ready** |
| **5. Downtime Tracking** | Operator downtime annotation modal (`PLANNED`/`UNPLANNED`, reason codes, time ranges), overlap merging, Pareto analysis, historical integrity audit. | Automatic micro-stoppage / fault-event capture into `downtime_events` (currently manual annotation); reason-code catalog management UI. | **~75% Ready** |
| **6. Basic Maintenance** | PG16-backed CMMS work orders (`OPEN`/`IN_PROGRESS`/`COMPLETED`), asset registry, UI for creating & updating CMMS statuses. | Persistent alarm-to-CMMS linkage; replacing static spare-parts reference list if inventory tracking is needed (or keeping explicitly out of V1); basic preventive schedule reminders. | **~75% Ready** |
| **7. Reports & Analytics** | Shift CSV download (`/api/v1/reports/shift.csv`), printable view, live shift OEE report. | Date-range / shift-range historical report selector (daily/weekly/monthly OEE, downtime, and energy exports); clean PDF/Excel export; removing hardcoded lab references (`M-004`, `CMMS-2026-01`) from rule-based summaries. | **~55% Ready** |
| **8. On-Premise Deployment** | Self-contained 6-container Docker Compose stack, healthchecks, restart policies, Mosquitto TLS+ACL, Node-RED fail-closed auth, SQLite WAL spool, Alembic auto-upgrade, structured JSON logs with secret redaction. | Automated PostgreSQL backup/restore scripts & disaster-recovery test, production CA-signed TLS cert & `COOKIE_SECURE=true` hardening checklist, OT VLAN/firewall deployment guide, `$$` escaping in `.env` for bcrypt hash, and automated UI smoke tests (Playwright). | **~80% Ready** |

---

## 3. Summary of Key Blockers Before First Factory Pilot (Strictly V1 Scope)

1. **Field PLC & Energy Meter Commissioning (Highest Priority):** Replace active simulator (`tab-minj`) with real read-only Siemens S7 / Modbus TCP connections (`tab-real-plc`), explicitly tagging `data_source: "plc"` and `energy_kwh` where available.
2. **Master-Data & Alarm-Rule Admin UI:** Expose Frontend forms for the already-built Backend APIs (`shifts`, `shift_breaks`, `machine_profiles`, `alarm_rules`) so factory engineers do not need direct API/SQL calls during onboarding.
3. **Durable Alert Persistence:** Persist active/acknowledged alerts to the existing `system_alerts` table so alarm history and acknowledgements survive Backend restarts.
4. **Historical Reporting (Date-Range Exports):** Extend `/api/v1/reports/shift.csv` and `ReportsPage.jsx` to support arbitrary date/shift windows for production, OEE, downtime, and energy.
5. **Production Operations Hardening:** Add automated PostgreSQL backup/restore scripts, enable `COOKIE_SECURE=true` with a proper local CA certificate on Nginx `:3443`, and add a minimal Playwright smoke test suite for Login → Dashboard → OEE → Downtime → Logout.
6. **Honest Positioning of Non-V1 / Simulated Features:** Keep ERP Sync clearly labeled as a connector/mapping stub until a target customer's ERP API is implemented, and keep Advisory Analytics clearly labeled as rule-based (removing hardcoded `M-004`/`CMMS-2026-01` strings).
