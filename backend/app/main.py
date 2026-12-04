from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
import urllib.request
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, model_validator

from app.auth import (
    COOKIE_SECURE,
    LOCAL_BRANCH_ID,
    SESSION_COOKIE_NAME,
    AuthStore,
    BootstrapAlreadyInitializedError,
    login_ip_limiter,
)
from app.commercial import CommercialStore, calculate_factory_roi
from app.db import (
    DatabaseIntegrityError,
    DatabaseUnavailableError,
    close_db_pool,
    db_connection,
    get_pool_stats,
    init_db_pool,
    is_db_configured,
)
from app.runtime_obs import CorrelationIdMiddleware, RuntimeHealthTracker, log_event
from app.spool import SpoolBuffer, compute_gateway_event_key
from app.enterprise import EnterpriseEngine
from app.oee_engine import (
    aggregate_plant_oee,
    compute_machine_timeseries_oee_and_energy,
    compute_shift_break_overlap_sec,
    get_branch_local_date,
    resolve_shift_window,
)
from app.protocols import (
    ReadOnlyProtocolViolationError,
    decode_modbus_holding_registers,
    decode_s7_db_payload,
)
from app.rbac import (
    AuditTrail,
    Principal,
    ROLE_PERMISSIONS,
    VALID_ROLES,
    extract_session_token,
    require_authenticated,
    require_permission,
    require_telemetry_ingest,
)
from app.repositories import OperationalRepository

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover
    psycopg = None
    dict_row = None

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover
    mqtt = None

DATABASE_URL = os.getenv("DATABASE_URL", "")
MQTT_BROKER = os.getenv("MQTT_BROKER", "mosquitto")
MQTT_PORT = int(os.getenv("MQTT_PORT", "8883"))
MQTT_USERNAME = os.getenv("MQTT_USERNAME", "")
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD", "")
MQTT_TLS = os.getenv("MQTT_TLS", "true").lower() == "true"
MQTT_CA_FILE = os.getenv("MQTT_CA_FILE", "/run/mqtt-certs/ca.crt")
VM_URL = os.getenv("VM_URL", "http://victoriametrics:8428")
BUFFER_DB_PATH = os.getenv("BUFFER_DB_PATH", "/var/lib/smartfactor/spool.db")
FLUSH_INTERVAL_SEC = float(os.getenv("FLUSH_INTERVAL_SEC", "5"))
IDEAL_CYCLE_TIME_MS = float(os.getenv("IDEAL_CYCLE_TIME_MS", "4000.0"))
PLC_STALE_TIMEOUT_SEC = float(os.getenv("PLC_STALE_TIMEOUT_SEC", "15.0"))

@asynccontextmanager
async def lifespan(_app: FastAPI):
    global event_loop, flush_task
    event_loop = asyncio.get_running_loop()
    pool_ok = await asyncio.to_thread(init_db_pool)
    if pool_ok:
        runtime_health.record_ok("postgres", **get_pool_stats())
    await asyncio.to_thread(spool.init)
    await asyncio.to_thread(load_state_from_db)
    flush_task = asyncio.create_task(spool_flush_loop())
    start_mqtt()
    log_event(
        "INFO",
        "backend.startup",
        version=_app.version,
        branch_id=LOCAL_BRANCH_ID,
        db_pooled=pool_ok,
        mqtt_tls=MQTT_TLS,
    )
    try:
        await asyncio.to_thread(
            audit.record,
            actor="system",
            role="system_admin",
            action="system:startup",
            resource="sf-backend",
            outcome="ALLOWED",
            detail=f"Started Smart Factory API v{_app.version} (Phase 3C Lifespan + DB Pool + Hardened Edge Spool)",
        )
    except Exception:
        pass
    try:
        yield
    finally:
        if flush_task is not None:
            flush_task.cancel()
            try:
                await flush_task
            except asyncio.CancelledError:
                pass
            flush_task = None
        stop_mqtt()
        await asyncio.to_thread(close_db_pool)
        log_event("INFO", "backend.shutdown", branch_id=LOCAL_BRANCH_ID)


app = FastAPI(title="Smart Factory On-Premises API", version="3.3.0-phase3c", lifespan=lifespan)
app.add_middleware(CorrelationIdMiddleware)


@app.exception_handler(DatabaseUnavailableError)
async def _handle_db_unavailable(_request: Request, _exc: DatabaseUnavailableError) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "Database service temporarily unavailable. Operation was not saved."},
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        o.strip()
        for o in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000,https://localhost:3443,http://localhost:5173",
        ).split(",")
        if o.strip()
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-Requested-With", "X-Gateway-Key"],
)


class Telemetry(BaseModel):
    ts: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    factory_id: str = "f1"
    line_id: str = "l1"
    machine_id: str = Field(min_length=1, max_length=80)
    status: int = Field(default=1, ge=-1, le=1)
    state_desc: str = "RUNNING"
    total_count: int = Field(default=0, ge=0)
    good_count: int = Field(default=0, ge=0)
    reject_count: int = Field(default=0, ge=0)
    cycle_time_ms: float = Field(default=0, ge=0)
    power_kw: float = Field(default=0, ge=0)
    current_a: float = Field(default=0, ge=0)
    voltage_v: float = Field(default=0, ge=0)
    pf: float = Field(default=0, ge=0, le=1)
    temp_c: float = 0
    data_source: str = "stream"
    voltage_l1_v: float | None = Field(default=None, ge=0)
    voltage_l2_v: float | None = Field(default=None, ge=0)
    voltage_l3_v: float | None = Field(default=None, ge=0)
    current_l1_a: float | None = Field(default=None, ge=0)
    current_l2_a: float | None = Field(default=None, ge=0)
    current_l3_a: float | None = Field(default=None, ge=0)
    energy_kwh_total: float | None = Field(default=None, ge=0)


def compute_oee_metrics(
    samples: list[Telemetry],
    ideal_cycle_time_ms: float | None = None,
) -> dict[str, Any]:
    """Reconcile Availability, Performance, Quality, and OEE across telemetry samples."""
    target_cycle_ms = ideal_cycle_time_ms if ideal_cycle_time_ms is not None else runtime_settings["ideal_cycle_time_ms"]
    if not samples:
        return {
            "availability_pct": 0.0,
            "performance_pct": 0.0,
            "quality_pct": 0.0,
            "oee_pct": 0.0,
            "ideal_cycle_time_ms": target_cycle_ms,
        }

    running_items = [s for s in samples if s.state_desc.upper() == "RUNNING"]
    availability = len(running_items) / len(samples)

    by_machine: dict[str, list[Telemetry]] = defaultdict(list)
    for item in samples:
        by_machine[item.machine_id].append(item)

    perf_ratios: list[float] = []
    for m_items in by_machine.values():
        ordered = sorted(m_items, key=lambda x: x.ts)
        if len(ordered) >= 2:
            first, last = ordered[0], ordered[-1]
            elapsed_ms = max((last.ts - first.ts).total_seconds() * 1000.0, 0.0)
            m_avail = sum(1 for x in ordered if x.state_desc.upper() == "RUNNING") / len(ordered)
            run_time_ms = elapsed_ms * m_avail
            delta_count = max(last.total_count - first.total_count, 0)
            if run_time_ms > 0 and delta_count > 0:
                ratio = (target_cycle_ms * delta_count) / run_time_ms
                perf_ratios.append(min(max(ratio, 0.0), 1.0))
                continue
        latest_m = ordered[-1]
        if latest_m.state_desc.upper() == "RUNNING" and latest_m.cycle_time_ms > 0:
            ratio = target_cycle_ms / latest_m.cycle_time_ms
            perf_ratios.append(min(max(ratio, 0.0), 1.0))

    performance = (sum(perf_ratios) / len(perf_ratios)) if perf_ratios else 0.0

    latest_per_machine = [sorted(v, key=lambda x: x.ts)[-1] for v in by_machine.values()]
    good = sum(item.good_count for item in latest_per_machine)
    rejects = sum(item.reject_count for item in latest_per_machine)
    quality = (good / (good + rejects)) if (good + rejects) > 0 else 0.0

    oee = availability * performance * quality
    return {
        "availability_pct": round(availability * 100.0, 1),
        "performance_pct": round(performance * 100.0, 1),
        "quality_pct": round(quality * 100.0, 1),
        "oee_pct": round(oee * 100.0, 1),
        "ideal_cycle_time_ms": target_cycle_ms,
    }


def apply_stale_watchdog(now: datetime | None = None, timeout_sec: float | None = None) -> list[str]:
    """Mark machines whose latest telemetry is older than timeout_sec as DISCONNECTED (-1)."""
    ref_now = now or datetime.now(timezone.utc)
    max_age = timeout_sec if timeout_sec is not None else runtime_settings["plc_stale_timeout_sec"]
    marked: list[str] = []
    for machine_id, item in list(latest.items()):
        if item.state_desc.upper() == "DISCONNECTED" or item.status == -1:
            continue
        age_sec = (ref_now - item.ts).total_seconds()
        if age_sec > max_age:
            latest[machine_id] = item.model_copy(
                update={
                    "status": -1,
                    "state_desc": "DISCONNECTED",
                    "power_kw": 0.0,
                    "current_a": 0.0,
                    "cycle_time_ms": 0.0,
                }
            )
            marked.append(machine_id)
    return marked


def handle_gateway_lwt(payload: dict[str, Any]) -> list[str]:
    """Handle MQTT Last Will & Testament (LWT) disconnect notification from an Edge Gateway."""
    target_factory = payload.get("factory_id")
    target_line = payload.get("line_id")
    target_machine = payload.get("machine_id")
    affected: list[str] = []
    for machine_id, item in list(latest.items()):
        if target_machine and target_machine not in {"ALL", "*", machine_id}:
            continue
        if target_factory and item.factory_id != target_factory:
            continue
        if target_line and item.line_id != target_line:
            continue
        latest[machine_id] = item.model_copy(
            update={
                "status": -1,
                "state_desc": "DISCONNECTED",
                "power_kw": 0.0,
                "current_a": 0.0,
                "cycle_time_ms": 0.0,
            }
        )
        affected.append(machine_id)
    return affected


class ConnectionHub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.clients.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self.clients.discard(websocket)

    async def broadcast(self, event: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for client in self.clients:
            try:
                await client.send_json(event)
            except Exception:
                dead.append(client)
        for client in dead:
            self.disconnect(client)


hub = ConnectionHub()
runtime_health = RuntimeHealthTracker()
spool = SpoolBuffer(BUFFER_DB_PATH)
auth_store = AuthStore()
repo = OperationalRepository()
audit = AuditTrail()
commercial = CommercialStore(repo=repo)
enterprise = EnterpriseEngine(DATABASE_URL, repo=repo)
runtime_settings: dict[str, float] = {
    "ideal_cycle_time_ms": IDEAL_CYCLE_TIME_MS,
    "plc_stale_timeout_sec": PLC_STALE_TIMEOUT_SEC,
}
latest: dict[str, Telemetry] = {}
counts: defaultdict[str, int] = defaultdict(int)
mqtt_client = None
mqtt_state = "disabled"
event_loop: asyncio.AbstractEventLoop | None = None
flush_task: asyncio.Task | None = None


def db_write_raw(item: Telemetry) -> bool:
    if not is_db_configured():
        return False
    payload = item.model_dump()
    try:
        with db_connection(timeout=2, as_dict=True) as conn:
            cur = conn.execute("""
                INSERT INTO telemetry
                (ts, factory_id, line_id, machine_id, state_desc, status, total_count, good_count,
                 reject_count, cycle_time_ms, power_kw, current_a, voltage_v, pf, temp_c, data_source,
                 voltage_l1_v, voltage_l2_v, voltage_l3_v, current_l1_a, current_l2_a, current_l3_a, energy_kwh_total)
                VALUES (%(ts)s, %(factory_id)s, %(line_id)s, %(machine_id)s, %(state_desc)s, %(status)s,
                        %(total_count)s, %(good_count)s, %(reject_count)s, %(cycle_time_ms)s,
                        %(power_kw)s, %(current_a)s, %(voltage_v)s, %(pf)s, %(temp_c)s, %(data_source)s,
                        %(voltage_l1_v)s, %(voltage_l2_v)s, %(voltage_l3_v)s,
                        %(current_l1_a)s, %(current_l2_a)s, %(current_l3_a)s, %(energy_kwh_total)s)
                ON CONFLICT (factory_id, machine_id, ts) DO NOTHING
            """, payload)
            if cur.rowcount == 0:
                existing = conn.execute(
                    """
                    SELECT line_id, state_desc, status, total_count, good_count, reject_count,
                           cycle_time_ms, power_kw, current_a, voltage_v, pf, temp_c, data_source,
                           voltage_l1_v, voltage_l2_v, voltage_l3_v,
                           current_l1_a, current_l2_a, current_l3_a, energy_kwh_total
                    FROM telemetry
                    WHERE factory_id = %s AND machine_id = %s AND ts = %s
                    """,
                    (item.factory_id, item.machine_id, item.ts),
                ).fetchone()

                def _eq_opt_float(a: Any, b: Any) -> bool:
                    if a is None and b is None:
                        return True
                    if a is None or b is None:
                        return False
                    return float(a) == float(b)

                is_exact = existing is not None and (
                    str(existing["line_id"]) == str(item.line_id)
                    and str(existing["state_desc"]) == str(item.state_desc)
                    and int(existing["status"]) == int(item.status)
                    and int(existing["total_count"]) == int(item.total_count)
                    and int(existing["good_count"]) == int(item.good_count)
                    and int(existing["reject_count"]) == int(item.reject_count)
                    and float(existing["cycle_time_ms"]) == float(item.cycle_time_ms)
                    and float(existing["power_kw"]) == float(item.power_kw)
                    and float(existing["current_a"]) == float(item.current_a)
                    and float(existing["voltage_v"]) == float(item.voltage_v)
                    and float(existing["pf"]) == float(item.pf)
                    and float(existing["temp_c"]) == float(item.temp_c)
                    and str(existing["data_source"]) == str(item.data_source)
                    and _eq_opt_float(existing["voltage_l1_v"], item.voltage_l1_v)
                    and _eq_opt_float(existing["voltage_l2_v"], item.voltage_l2_v)
                    and _eq_opt_float(existing["voltage_l3_v"], item.voltage_l3_v)
                    and _eq_opt_float(existing["current_l1_a"], item.current_l1_a)
                    and _eq_opt_float(existing["current_l2_a"], item.current_l2_a)
                    and _eq_opt_float(existing["current_l3_a"], item.current_l3_a)
                    and _eq_opt_float(existing["energy_kwh_total"], item.energy_kwh_total)
                )
                conflict_type = "EXACT_DUPLICATE" if is_exact else "PAYLOAD_CONFLICT"
                conn.execute(
                    """
                    INSERT INTO telemetry_dedup_archive (
                        original_id, factory_id, machine_id, ts, conflict_type, migration_ref, payload_json
                    )
                    VALUES (NULL, %s, %s, %s, %s, 'runtime_ingest', %s::jsonb)
                    """,
                    (
                        item.factory_id,
                        item.machine_id,
                        item.ts,
                        conflict_type,
                        json.dumps(item.model_dump(mode="json")),
                    ),
                )
        return True
    except Exception:
        return False


def db_insert(item: Telemetry) -> dict[str, Any]:
    """Durably persist to PostgreSQL or Edge Spool. Returns explicit durability outcome."""
    if db_write_raw(item):
        return {"durable": True, "via": "postgres", "deduplicated": False, "conflict": False, "reason": None}
    sp_res = spool.enqueue("postgres", item)
    return {
        "durable": bool(sp_res.get("durable")),
        "via": "spool" if sp_res.get("durable") else "none",
        "deduplicated": bool(sp_res.get("deduplicated")),
        "conflict": bool(sp_res.get("conflict")),
        "diff_fields": sp_res.get("diff_fields", []),
        "reason": sp_res.get("reason"),
    }


def vm_write_raw(item: Telemetry) -> bool:
    labels = f'factory_id="{item.factory_id}",line_id="{item.line_id}",machine_id="{item.machine_id}"'
    running = 1 if item.state_desc.upper() == "RUNNING" else 0
    ts_ms = int(item.ts.timestamp() * 1000)
    body = "\n".join([
        f"smart_factor_power_kw{{{labels}}} {item.power_kw} {ts_ms}",
        f"smart_factor_machine_status{{{labels}}} {running} {ts_ms}",
        f"smart_factor_temperature_c{{{labels}}} {item.temp_c} {ts_ms}",
        f"smart_factor_total_count{{{labels}}} {item.total_count} {ts_ms}",
    ]) + "\n"
    try:
        request = urllib.request.Request(
            f"{VM_URL}/api/v1/import/prometheus",
            data=body.encode(),
            headers={"Content-Type": "text/plain"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=2):
            pass
        return True
    except Exception:
        return False


def vm_insert(item: Telemetry) -> dict[str, Any]:
    if vm_write_raw(item):
        return {"durable": True, "via": "victoriametrics", "reason": None}
    sp_res = spool.enqueue("victoriametrics", item)
    return {
        "durable": bool(sp_res.get("durable")),
        "via": "spool" if sp_res.get("durable") else "none",
        "reason": sp_res.get("reason"),
    }


def persist_gateway_event(raw: dict[str, Any], *, source: str = "mqtt", mid: int | None = None) -> dict[str, Any]:
    """Durably persist a Gateway LWT/connectivity event to PostgreSQL or SQLite Spool before ACK."""
    branch_id = str(raw.get("factory_id") or LOCAL_BRANCH_ID)
    gateway_id = str(raw.get("gateway_id") or raw.get("machine_id") or "GATEWAY")
    event_type = str(raw.get("event") or "GATEWAY_LWT")
    event_ts = str(raw.get("ts") or datetime.now(timezone.utc).isoformat())
    core_payload = {**raw, "factory_id": branch_id, "gateway_id": gateway_id, "event": event_type, "ts": event_ts}
    core_canonical = json.dumps(core_payload, sort_keys=True)
    event_key = str(raw.get("event_key") or compute_gateway_event_key(branch_id, gateway_id, event_type, event_ts, core_canonical))
    enriched = {**core_payload}
    if mid is not None:
        enriched["mqtt_mid"] = mid
    canonical = json.dumps(enriched, sort_keys=True)

    if is_db_configured():
        try:
            with db_connection(timeout=2, as_dict=False) as conn:
                conn.execute(
                    """
                    INSERT INTO gateway_events (
                        branch_id, gateway_id, event_type, event_ts, event_key, source, payload_json
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                    ON CONFLICT (branch_id, event_key) DO NOTHING
                    """,
                    (branch_id, gateway_id, event_type, event_ts, event_key, source, canonical),
                )
            return {"durable": True, "via": "postgres", "event_key": event_key, "reason": None}
        except Exception:
            pass

    sp_res = spool.enqueue_gateway_event(
        branch_id=branch_id,
        gateway_id=gateway_id,
        event_type=event_type,
        event_ts=event_ts,
        event_key=event_key,
        source=source,
        payload_dict=enriched,
    )
    return {
        "durable": bool(sp_res.get("durable")),
        "via": "spool" if sp_res.get("durable") else "none",
        "event_key": event_key,
        "deduplicated": bool(sp_res.get("deduplicated")),
        "reason": sp_res.get("reason"),
    }


def flush_spool_once() -> int:
    delivered_total = 0
    flush_error: str | None = None

    batch = spool.fetch_batch(limit=100)
    if batch:
        delivered: list[int] = []
        for row_id, target, payload in batch:
            try:
                item = Telemetry.model_validate(json.loads(payload))
            except Exception as exc:
                spool.move_to_dead_letter(row_id, target, payload, f"Invalid JSON/Telemetry: {type(exc).__name__}")
                continue
            ok = db_write_raw(item) if target == "postgres" else vm_write_raw(item)
            if ok:
                delivered.append(row_id)
            else:
                spool.mark_retry_failed(row_id)
                flush_error = f"{target}_write_failed"
                log_event("WARNING", "spool.flush_retry_failed", target=target, row_id=row_id, machine_id=item.machine_id)
                break
        spool.delete_ids(delivered)
        delivered_total += len(delivered)

    # Flush ALL spooled payload conflicts (BOTH postgres AND victoriametrics targets!) idempotently
    # into PostgreSQL telemetry_dedup_archive BEFORE deleting from SQLite!
    conflicts = spool.fetch_conflicts(limit=100)
    if conflicts and is_db_configured():
        flushed_cids: list[int] = []
        try:
            with db_connection(timeout=2, as_dict=False) as conn:
                for cid, target, ckey, f_id, m_id, ev_ts, payload in conflicts:
                    mig_ref = f"spool_conflict_flush_{target}"
                    conn.execute(
                        """
                        INSERT INTO telemetry_dedup_archive (
                            original_id, factory_id, machine_id, ts, conflict_type, conflict_key, migration_ref, payload_json
                        ) VALUES (NULL, %s, %s, %s, 'PAYLOAD_CONFLICT', %s, %s, %s::jsonb)
                        ON CONFLICT (factory_id, conflict_key) WHERE conflict_key IS NOT NULL DO NOTHING
                        """,
                        (f_id, m_id, ev_ts, ckey, mig_ref, payload),
                    )
                    flushed_cids.append(cid)
            # Only delete from SQLite AFTER PostgreSQL transaction commits!
            spool.delete_conflict_ids(flushed_cids)
            delivered_total += len(flushed_cids)
        except Exception as exc:
            flush_error = flush_error or f"conflict_flush_failed:{type(exc).__name__}"

    # Flush spooled Gateway LWT events idempotently into PostgreSQL gateway_events BEFORE deleting from SQLite!
    gw_events = spool.fetch_gateway_events(limit=100)
    if gw_events and is_db_configured():
        flushed_gw_ids: list[int] = []
        try:
            with db_connection(timeout=2, as_dict=False) as conn:
                for gw_id, b_id, gate_id, ev_type, ev_ts, ev_key, src, payload in gw_events:
                    conn.execute(
                        """
                        INSERT INTO gateway_events (
                            branch_id, gateway_id, event_type, event_ts, event_key, source, payload_json
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                        ON CONFLICT (branch_id, event_key) DO NOTHING
                        """,
                        (b_id, gate_id, ev_type, ev_ts, ev_key, src, payload),
                    )
                    flushed_gw_ids.append(gw_id)
            spool.delete_gateway_event_ids(flushed_gw_ids)
            delivered_total += len(flushed_gw_ids)
        except Exception as exc:
            flush_error = flush_error or f"gateway_flush_failed:{type(exc).__name__}"

    if batch or conflicts or gw_events:
        spool.record_flush_result(delivered_total, error=flush_error)
        if delivered_total:
            log_event("INFO", "spool.flushed", delivered=delivered_total, remaining=spool.count()["total"])
    return delivered_total


async def spool_flush_loop() -> None:
    while True:
        await asyncio.sleep(FLUSH_INTERVAL_SEC)
        await asyncio.to_thread(flush_spool_once)
        stale_machines = apply_stale_watchdog()
        for m_id in stale_machines:
            await hub.broadcast({"type": "telemetry", "data": latest[m_id].model_dump(mode="json")})


def load_state_from_db() -> None:
    if not is_db_configured():
        return
    try:
        with db_connection(timeout=3, as_dict=True) as conn:
            latest_rows = conn.execute("""
                SELECT DISTINCT ON (machine_id)
                    ts, factory_id, line_id, machine_id, state_desc, status,
                    total_count, good_count, reject_count, cycle_time_ms,
                    power_kw, current_a, voltage_v, pf, temp_c
                FROM telemetry
                WHERE machine_id NOT IN ('ALL', 'GATEWAY', '*')
                ORDER BY machine_id, ts DESC, id DESC
            """).fetchall()
            for row in latest_rows:
                item = Telemetry.model_validate(row)
                latest[item.machine_id] = item
                commercial.record_sample(item)

            count_rows = conn.execute("""
                SELECT machine_id, COUNT(*) AS cnt
                FROM telemetry
                GROUP BY machine_id
            """).fetchall()
            for row in count_rows:
                counts[str(row["machine_id"])] = int(row["cnt"])
    except Exception:
        pass
    commercial.load_from_db()
    enterprise.load_from_db()
    saved_cycle = repo.get_setting("ideal_cycle_time_ms")
    if saved_cycle is not None:
        try:
            runtime_settings["ideal_cycle_time_ms"] = float(saved_cycle)
        except (TypeError, ValueError):
            pass
    try:
        auth_store.ensure_env_bootstrap_admin()
    except Exception:
        pass


def _ack_mqtt_message(client: Any, message: Any) -> None:
    """Explicitly send PUBACK for QoS > 0 messages ONLY after durable persistence is confirmed."""
    if client is None or message is None:
        return
    qos = int(getattr(message, "qos", 0) or 0)
    mid = getattr(message, "mid", None)
    if qos > 0 and mid is not None and hasattr(client, "ack"):
        try:
            client.ack(mid, qos)
        except Exception as exc:
            log_event("WARNING", "mqtt.manual_ack_failed", mid=mid, qos=qos, error=type(exc).__name__)


def mqtt_on_connect(client, _userdata, _flags, reason_code, _properties=None) -> None:
    global mqtt_state
    rc_ok = (reason_code == 0) if isinstance(reason_code, int) else (not getattr(reason_code, "is_failure", False))
    if rc_ok:
        mqtt_state = "connected"
        client.subscribe(f"factory/{LOCAL_BRANCH_ID}/line/+/machine/+/telemetry", qos=1)
        client.subscribe(f"factory/{LOCAL_BRANCH_ID}/gateway/status", qos=1)
        runtime_health.record_ok("mqtt", broker=MQTT_BROKER, port=MQTT_PORT, tls=MQTT_TLS, branch_id=LOCAL_BRANCH_ID)
    else:
        mqtt_state = f"error:{reason_code}"
        runtime_health.record_state("mqtt", "UNAVAILABLE", error=f"MQTT connect failed rc={reason_code}")


def mqtt_on_disconnect(_client, _userdata, _flags, reason_code, _properties=None) -> None:
    global mqtt_state
    rc_val = int(reason_code.value) if hasattr(reason_code, "value") else int(reason_code or 0)
    if rc_val != 0:
        mqtt_state = "recovering"
        runtime_health.record_mqtt_disconnect(rc_val)
    else:
        mqtt_state = "stopped"


def mqtt_on_message(client, _userdata, message) -> bool:
    """Handle incoming MQTT QoS 1 message with strict durable-before-PUBACK guarantee.

    Returns True if PUBACK was sent (or message cleanly discarded as invalid/cross-branch),
    False if PUBACK was intentionally withheld due to persistence backpressure.
    """
    try:
        raw = json.loads(message.payload.decode())
    except Exception as exc:
        log_event("WARNING", "mqtt.message_parse_error", error=type(exc).__name__)
        _ack_mqtt_message(client, message)
        return True

    # Enforce branch isolation at MQTT ingestion boundary
    msg_branch = str(raw.get("factory_id") or LOCAL_BRANCH_ID)
    if msg_branch != LOCAL_BRANCH_ID:
        log_event(
            "WARNING",
            "mqtt.cross_branch_rejected",
            expected_branch=LOCAL_BRANCH_ID,
            received_branch=msg_branch,
            topic=getattr(message, "topic", ""),
        )
        _ack_mqtt_message(client, message)
        return True

    if raw.get("event") == "GATEWAY_LWT" or raw.get("machine_id") in {"GATEWAY", "ALL", "*"}:
        # STRICT DURABLE-BEFORE-PUBACK for Gateway LWT events!
        gw_res = persist_gateway_event(raw, source="mqtt", mid=getattr(message, "mid", None))
        if not gw_res.get("durable"):
            log_event(
                "ERROR",
                "mqtt.lwt_puback_withheld_not_durable",
                branch_id=msg_branch,
                topic=getattr(message, "topic", ""),
                reason=gw_res.get("reason"),
            )
            runtime_health.record_state("mqtt", "DEGRADED", error=f"LWT PUBACK withheld: {gw_res.get('reason')}")
            return False
        log_event("WARNING", "gateway.lwt_persisted", branch_id=msg_branch, via=gw_res["via"], event_key=gw_res["event_key"])
        affected = handle_gateway_lwt(raw)
        if event_loop is not None and event_loop.is_running():
            for m_id in affected:
                asyncio.run_coroutine_threadsafe(
                    hub.broadcast({"type": "telemetry", "data": latest[m_id].model_dump(mode="json")}),
                    event_loop,
                )
        _ack_mqtt_message(client, message)
        return True

    try:
        item = Telemetry.model_validate(raw)
    except Exception as exc:
        log_event("WARNING", "mqtt.telemetry_validation_error", error=type(exc).__name__)
        _ack_mqtt_message(client, message)
        return True

    # STRICT DURABLE-BEFORE-PUBACK: wait for durable write (PostgreSQL or Edge Spool) BEFORE acking!
    try:
        if event_loop is not None and event_loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(_ingest_internal(item, source="mqtt"), event_loop)
            res = fut.result(timeout=10.0)
        else:
            pg_res = db_insert(item)
            vm_insert(item)
            res = {"durable": pg_res["durable"], "reason": pg_res.get("reason")}
            if pg_res["durable"]:
                _apply_in_memory_telemetry(item)
    except Exception as exc:
        log_event("ERROR", "mqtt.ingest_execution_failed", machine_id=item.machine_id, error=type(exc).__name__)
        runtime_health.record_state("mqtt", "DEGRADED", error=f"PUBACK withheld: {type(exc).__name__}")
        return False

    if not res.get("durable"):
        # DO NOT SEND PUBACK! Broker retains QoS 1 message in persistent session for redelivery!
        log_event(
            "ERROR",
            "mqtt.puback_withheld_not_durable",
            branch_id=item.factory_id,
            machine_id=item.machine_id,
            mid=getattr(message, "mid", None),
            reason=res.get("reason"),
        )
        runtime_health.record_state(
            "mqtt",
            "DEGRADED",
            error=f"PUBACK withheld (backpressure): {res.get('reason')}",
        )
        return False

    runtime_health.record_mqtt_rx(item.machine_id, item.factory_id)
    _ack_mqtt_message(client, message)
    return True


def create_backend_mqtt_client(*, client_id: str | None = None) -> Any:
    """Create the production Paho MQTT v2 client configured with manual PUBACK and TLS."""
    if mqtt is None:
        return None
    cid = client_id or f"sf-backend-{LOCAL_BRANCH_ID}"
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=cid,
        clean_session=False,
    )
    client.manual_ack_set(True)
    client.on_connect = mqtt_on_connect
    client.on_disconnect = mqtt_on_disconnect
    client.on_message = mqtt_on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    if MQTT_USERNAME:
        client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    if MQTT_TLS:
        client.tls_set(ca_certs=MQTT_CA_FILE)
        client.tls_insecure_set(False)
    return client


def start_mqtt() -> None:
    global mqtt_client, mqtt_state
    if mqtt is None:
        mqtt_state = "library-missing"
        runtime_health.record_state("mqtt", "UNAVAILABLE", error="paho-mqtt not installed")
        return
    try:
        mqtt_client = create_backend_mqtt_client()
        mqtt_client.connect_async(MQTT_BROKER, MQTT_PORT, keepalive=30)
        mqtt_client.loop_start()
        mqtt_state = "connecting"
        runtime_health.record_state("mqtt", "RECOVERING", error="Connecting to broker")
    except Exception as exc:
        mqtt_state = "unavailable"
        runtime_health.record_state("mqtt", "UNAVAILABLE", error=type(exc).__name__)


def stop_mqtt() -> None:
    global mqtt_client, mqtt_state
    if mqtt_client is not None:
        try:
            mqtt_client.loop_stop()
            mqtt_client.disconnect()
        except Exception:
            pass
    mqtt_state = "stopped"


def _probe_postgres() -> tuple[bool, dict[str, Any]]:
    pool_stats = get_pool_stats()
    if not is_db_configured():
        runtime_health.record_state("postgres", "UNAVAILABLE", error="DATABASE_URL not configured")
        return False, pool_stats
    try:
        with db_connection(timeout=2, as_dict=False) as conn:
            conn.execute("SELECT 1")
        pool_stats = get_pool_stats()
        runtime_health.record_ok("postgres", **pool_stats)
        return True, pool_stats
    except Exception as exc:
        runtime_health.record_state("postgres", "UNAVAILABLE", error=type(exc).__name__)
        return False, pool_stats


def _compute_overall_runtime_status(db_ok: bool, spool_st: dict[str, Any], services: dict[str, Any]) -> str:
    if not db_ok:
        return "UNAVAILABLE"
    statuses = [
        services["postgres"]["status"],
        services["mqtt"]["status"],
        services["nodered"]["status"],
        spool_st["status"],
    ]
    if any(s == "UNAVAILABLE" for s in statuses):
        return "DEGRADED"
    if any(s == "RECOVERING" for s in statuses):
        return "RECOVERING"
    if any(s == "DEGRADED" for s in statuses):
        return "DEGRADED"
    return "HEALTHY"


@app.get("/ready")
def readiness() -> JSONResponse:
    """Strict readiness probe: returns HTTP 200 ONLY when PostgreSQL is healthy, else HTTP 503."""
    db_ok, pool_stats = _probe_postgres()
    if not db_ok:
        return JSONResponse(
            status_code=503,
            content={
                "ready": False,
                "status": "UNAVAILABLE",
                "database": "UNAVAILABLE",
                "branch_id": LOCAL_BRANCH_ID,
            },
        )
    return JSONResponse(
        status_code=200,
        content={
            "ready": True,
            "status": "HEALTHY",
            "database": "HEALTHY",
            "branch_id": LOCAL_BRANCH_ID,
            "db_pool": pool_stats,
        },
    )


@app.get("/health")
def health() -> dict[str, Any]:
    db_ok, pool_stats = _probe_postgres()
    runtime_health.probe_nodered()
    spool_st = spool.stats()
    runtime_health.record_state("edge_spool", spool_st["status"], error=spool_st.get("last_flush_error"))
    services = runtime_health.snapshot()
    overall = _compute_overall_runtime_status(db_ok, spool_st, services)
    return {
        "status": "ok" if db_ok else "degraded",
        "runtime_status": overall,
        "service": "smart-factory-api",
        "version": app.version,
        "branch_id": LOCAL_BRANCH_ID,
        "database": "up" if db_ok else "degraded",
        "db_pool": pool_stats,
        "mqtt": mqtt_state,
        "mqtt_tls": MQTT_TLS,
        "machines": len(latest),
        "spool_pending": spool_st["total_pending"],
        "edge_spool": spool_st,
        "services": services,
        "safety_mode": "strict-read-only",
        "plc_watchdog_timeout_sec": runtime_settings["plc_stale_timeout_sec"],
    }


@app.get("/api/v1/system/runtime")
def system_runtime_endpoint(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    """Authenticated operational visibility endpoint for Factory Ops UI (branch-scoped)."""
    eff_branch = principal.effective_branch()
    h = health()
    scoped_items = _scoped_latest_items(eff_branch)
    now_utc = datetime.now(timezone.utc)
    machine_sources = []
    for item in sorted(scoped_items, key=lambda x: x.machine_id):
        age_sec = round(max((now_utc - item.ts.astimezone(timezone.utc)).total_seconds(), 0.0), 1)
        is_disc = item.state_desc.upper() == "DISCONNECTED" or item.status == -1
        m_status = "UNAVAILABLE" if is_disc else ("DEGRADED" if age_sec > runtime_settings["plc_stale_timeout_sec"] else "HEALTHY")
        machine_sources.append({
            "machine_id": item.machine_id,
            "factory_id": item.factory_id,
            "state_desc": item.state_desc,
            "data_source": item.data_source,
            "last_rx_at": item.ts.isoformat(),
            "age_sec": age_sec,
            "status": m_status,
        })
    return {
        "branch_id": eff_branch or LOCAL_BRANCH_ID,
        "runtime_status": h["runtime_status"],
        "version": h["version"],
        "safety_mode": h["safety_mode"],
        "plc_watchdog_timeout_sec": h["plc_watchdog_timeout_sec"],
        "services": h["services"],
        "db_pool": h["db_pool"],
        "edge_spool": h["edge_spool"],
        "machine_sources": machine_sources,
    }


# ================= AUTHENTICATION & USER MANAGEMENT (PHASE 3A) =================

class BootstrapAdminPayload(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9._-]+$")
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=128)


class LoginPayload(BaseModel):
    username: str = Field(min_length=2, max_length=50)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordPayload(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class CreateUserPayload(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9._-]+$")
    full_name: str = Field(min_length=2, max_length=120)
    role: str
    password: str = Field(min_length=8, max_length=128)
    branch_id: str = Field(default=LOCAL_BRANCH_ID, min_length=1, max_length=40)
    scope: str = Field(default="branch", pattern=r"^(branch|global)$")


class UpdateUserPayload(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    role: str | None = None
    is_active: bool | None = None
    branch_id: str | None = Field(default=None, min_length=1, max_length=40)
    scope: str | None = Field(default=None, pattern=r"^(branch|global)$")
    new_password: str | None = Field(default=None, min_length=8, max_length=128)


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=COOKIE_SECURE,
        path="/",
    )


@app.get("/api/v1/auth/status")
def auth_status() -> dict[str, Any]:
    return {
        "initialized": auth_store.has_any_users(),
        "branch_id": LOCAL_BRANCH_ID,
    }


@app.post("/api/v1/auth/bootstrap", status_code=201)
def auth_bootstrap(payload: BootstrapAdminPayload, request: Request) -> JSONResponse:
    ip = request.client.host if request.client else ""
    ua = request.headers.get("user-agent", "")
    try:
        token, user, expires_at = auth_store.bootstrap_first_admin(
            username=payload.username,
            full_name=payload.full_name,
            password=payload.password,
            branch_id=LOCAL_BRANCH_ID,
            ip_address=ip,
            user_agent=ua,
        )
    except BootstrapAlreadyInitializedError as exc:
        raise HTTPException(status_code=409, detail="System already initialized.") from exc
    except DatabaseIntegrityError as exc:
        raise HTTPException(status_code=409, detail="Admin account already exists.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    audit.record(
        actor=user.username,
        role=user.role,
        action="auth:bootstrap",
        resource="users",
        outcome="ALLOWED",
        detail="Initial system_admin account created atomically",
        branch_id=user.branch_id,
    )
    resp = JSONResponse(
        status_code=201,
        content={
            "initialized": True,
            "token": token,
            "expires_at": expires_at.isoformat(),
            "user": {
                "id": user.user_id,
                "username": user.username,
                "full_name": user.full_name,
                "role": user.role,
                "branch_id": user.branch_id,
                "scope": user.scope,
                "permissions": sorted(ROLE_PERMISSIONS.get(user.role, set())),
            },
        },
    )
    _set_session_cookie(resp, token)
    return resp


@app.post("/api/v1/auth/login")
def auth_login(payload: LoginPayload, request: Request) -> JSONResponse:
    ip = request.client.host if request.client else "unknown"
    ua = request.headers.get("user-agent", "")
    # Atomic per-IP rate limit check + slot consumption under PostgreSQL advisory lock
    if not login_ip_limiter.consume_if_allowed(ip):
        audit.record(
            actor=payload.username.strip().lower(),
            role="unauthenticated",
            action="auth:login",
            resource="POST /api/v1/auth/login",
            outcome="DENIED_RATE_LIMITED",
            detail=f"IP rate limit exceeded ({ip})",
        )
        raise HTTPException(status_code=429, detail="Too many failed login attempts. Try again later.")

    try:
        token, user, expires_at = auth_store.authenticate_and_create_session(
            username=payload.username,
            password=payload.password,
            ip_address=ip,
            user_agent=ua,
        )
    except PermissionError as exc:
        code = str(exc)
        audit.record(
            actor=payload.username.strip().lower(),
            role="unauthenticated",
            action="auth:login",
            resource="POST /api/v1/auth/login",
            outcome=f"DENIED_{code}",
            detail=f"Failed login from {ip}",
        )
        if code == "ACCOUNT_LOCKED":
            raise HTTPException(status_code=429, detail="Account temporarily locked due to repeated failed attempts.") from exc
        if code == "ACCOUNT_DISABLED":
            raise HTTPException(status_code=403, detail="Account is disabled. Contact system administrator.") from exc
        raise HTTPException(status_code=401, detail="Invalid username or password.") from exc

    login_ip_limiter.clear(ip)
    audit.record(
        actor=user.username,
        role=user.role,
        action="auth:login",
        resource="POST /api/v1/auth/login",
        outcome="ALLOWED",
        detail=f"Session created from {ip}",
        branch_id=user.branch_id,
    )
    resp = JSONResponse(
        content={
            "authenticated": True,
            "token": token,
            "expires_at": expires_at.isoformat(),
            "user": {
                "id": user.user_id,
                "username": user.username,
                "full_name": user.full_name,
                "role": user.role,
                "branch_id": user.branch_id,
                "scope": user.scope,
                "permissions": sorted(ROLE_PERMISSIONS.get(user.role, set())),
            },
        }
    )
    _set_session_cookie(resp, token)
    return resp


@app.post("/api/v1/auth/logout")
def auth_logout(
    authorization: str | None = Header(default=None, alias="Authorization"),
    sf_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    principal: Principal = Depends(require_authenticated(auth_store, audit)),
) -> JSONResponse:
    token, _ = extract_session_token(authorization, sf_session)
    auth_store.revoke_session(token)
    audit.record(
        actor=principal.actor,
        role=principal.role,
        action="auth:logout",
        resource="POST /api/v1/auth/logout",
        outcome="ALLOWED",
        detail="Session revoked",
        branch_id=principal.branch_id,
    )
    resp = JSONResponse(content={"logged_out": True})
    resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return resp


@app.get("/api/v1/auth/me")
def auth_me(principal: Principal = Depends(require_authenticated(auth_store, audit))) -> dict[str, Any]:
    return {
        "user": {
            "id": principal.user_id,
            "username": principal.actor,
            "full_name": principal.full_name,
            "role": principal.role,
            "branch_id": principal.branch_id,
            "scope": principal.scope,
            "permissions": sorted(ROLE_PERMISSIONS.get(principal.role, set())),
        }
    }


@app.post("/api/v1/auth/change-password")
def auth_change_password(
    payload: ChangePasswordPayload,
    principal: Principal = Depends(require_authenticated(auth_store, audit)),
) -> dict[str, Any]:
    if principal.user_id is None:
        raise HTTPException(status_code=400, detail="Invalid user session.")
    try:
        auth_store.change_own_password(
            user_id=principal.user_id,
            current_password=payload.current_password,
            new_password=payload.new_password,
            keep_session_id=principal.session_id,
        )
    except PermissionError as exc:
        audit.record(
            actor=principal.actor,
            role=principal.role,
            action="auth:change_password",
            resource=f"users/{principal.user_id}",
            outcome="DENIED_INVALID_CURRENT_PASSWORD",
            detail="Current password mismatch",
            branch_id=principal.branch_id,
        )
        raise HTTPException(status_code=400, detail="Current password is incorrect.") from exc

    audit.record(
        actor=principal.actor,
        role=principal.role,
        action="auth:change_password",
        resource=f"users/{principal.user_id}",
        outcome="ALLOWED",
        detail="Password updated and other active sessions revoked",
        branch_id=principal.branch_id,
    )
    return {"updated": True}


@app.get("/api/v1/users")
def list_users_endpoint(
    principal: Principal = Depends(require_permission("user:manage", auth_store, audit)),
) -> dict[str, Any]:
    branch_filter = principal.effective_branch()
    return {"users": auth_store.list_users(branch_id=branch_filter), "roles": sorted(VALID_ROLES)}


@app.post("/api/v1/users", status_code=201)
def create_user_endpoint(
    payload: CreateUserPayload,
    principal: Principal = Depends(require_permission("user:manage", auth_store, audit)),
) -> dict[str, Any]:
    if payload.role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role. Allowed: {sorted(VALID_ROLES)}")
    # Enforce branch isolation: branch-scoped admins cannot create users in other branches or global scope
    eff_branch = principal.effective_branch()
    if eff_branch is not None:
        if payload.branch_id != eff_branch or payload.scope == "global":
            audit.record(
                actor=principal.actor,
                role=principal.role,
                action="user:create",
                resource=f"branch/{payload.branch_id}",
                outcome="DENIED_CROSS_BRANCH",
                detail=f"Blocked cross-branch user creation for branch '{payload.branch_id}'",
                branch_id=principal.branch_id,
            )
            raise HTTPException(status_code=403, detail="Forbidden: cannot create users outside your branch.")
    try:
        created = auth_store.create_user(
            username=payload.username,
            full_name=payload.full_name,
            role=payload.role,
            password=payload.password,
            branch_id=payload.branch_id,
            scope=payload.scope,
        )
    except DatabaseIntegrityError as exc:
        raise HTTPException(status_code=409, detail="Username already exists or invalid branch.") from exc

    audit.record(
        actor=principal.actor,
        role=principal.role,
        action="user:create",
        resource=f"users/{created['username']}",
        outcome="ALLOWED",
        detail=f"Created user '{created['username']}' with role '{created['role']}'",
        branch_id=principal.branch_id,
    )
    return {"created": True, "user": created}


@app.patch("/api/v1/users/{user_id}")
def update_user_endpoint(
    user_id: int,
    payload: UpdateUserPayload,
    principal: Principal = Depends(require_permission("user:manage", auth_store, audit)),
) -> dict[str, Any]:
    if payload.role is not None and payload.role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role. Allowed: {sorted(VALID_ROLES)}")
    if principal.user_id == user_id and payload.is_active is False:
        raise HTTPException(status_code=400, detail="Cannot deactivate your own active admin account.")

    eff_branch = principal.effective_branch()
    scoped_target = auth_store.get_user_by_id(user_id, branch_id=eff_branch)
    if scoped_target is None:
        if eff_branch is not None and auth_store.get_user_by_id(user_id) is not None:
            audit.record(
                actor=principal.actor,
                role=principal.role,
                action="user:update",
                resource=f"users/{user_id}",
                outcome="DENIED_CROSS_BRANCH",
                detail="Blocked cross-branch user modification",
                branch_id=principal.branch_id,
            )
            raise HTTPException(status_code=403, detail="Forbidden: target user belongs to another branch.")
        raise HTTPException(status_code=404, detail="User not found.")
    if eff_branch is not None:
        if (payload.branch_id is not None and payload.branch_id != eff_branch) or payload.scope == "global":
            raise HTTPException(status_code=403, detail="Forbidden: cannot escalate user outside your branch.")

    updated = auth_store.update_user(
        user_id,
        full_name=payload.full_name,
        role=payload.role,
        is_active=payload.is_active,
        branch_id=payload.branch_id,
        scope=payload.scope,
        new_password=payload.new_password,
        required_branch_id=eff_branch,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="User not found or no changes provided.")
    audit.record(
        actor=principal.actor,
        role=principal.role,
        action="user:update",
        resource=f"users/{updated['username']}",
        outcome="ALLOWED",
        detail=f"Updated role={updated['role']} active={updated['is_active']}",
        branch_id=principal.branch_id,
    )
    return {"updated": True, "user": updated}


def _apply_in_memory_telemetry(item: Telemetry) -> None:
    """Update live in-memory machine state ONLY after durable persistence succeeds."""
    prev = latest.get(item.machine_id)
    if prev is None or item.ts >= prev.ts:
        latest[item.machine_id] = item
    counts[item.machine_id] += 1
    commercial.record_sample(item)


async def _ingest_internal(item: Telemetry, source: str = "mqtt") -> dict[str, Any]:
    # STEP 1: Durably persist FIRST (PostgreSQL or Edge Spool) before touching live state or UI!
    pg_res = await asyncio.to_thread(db_insert, item)
    vm_res = await asyncio.to_thread(vm_insert, item)

    if not pg_res["durable"]:
        runtime_health.record_state("edge_spool", "UNAVAILABLE", error=pg_res.get("reason") or "PERSISTENCE_FAILED")
        log_event(
            "ERROR",
            "telemetry.delivery_failed",
            source=source,
            branch_id=item.factory_id,
            machine_id=item.machine_id,
            reason=pg_res.get("reason"),
            vm_durable=vm_res["durable"],
        )
        return {
            "accepted": False,
            "durable": False,
            "via": "none",
            "vm_durable": vm_res["durable"],
            "vm_via": vm_res["via"],
            "reason": pg_res.get("reason") or "PERSISTENCE_FAILED",
            "source": source,
            "machine_id": item.machine_id,
            "received_at": datetime.now(timezone.utc),
        }

    # STEP 2: Only now update live machine state, counters, commercial store, and broadcast to WebSocket UI!
    _apply_in_memory_telemetry(item)
    await hub.broadcast({"type": "telemetry", "data": item.model_dump(mode="json")})
    return {
        "accepted": True,
        "durable": True,
        "via": pg_res["via"],
        "vm_durable": vm_res["durable"],
        "vm_via": vm_res["via"],
        "deduplicated": pg_res.get("deduplicated", False),
        "conflict": pg_res.get("conflict", False),
        "source": source,
        "machine_id": item.machine_id,
        "received_at": datetime.now(timezone.utc),
    }


@app.post("/api/v1/telemetry", status_code=202)
async def ingest(
    item: Telemetry,
    source: str = "http",
    principal: Principal = Depends(require_telemetry_ingest(auth_store, audit)),
) -> dict[str, Any]:
    res = await _ingest_internal(item, source=source)
    if not res["durable"]:
        raise HTTPException(
            status_code=503,
            detail=f"Telemetry could not be durably persisted ({res.get('reason')}). No data was accepted.",
            headers={"X-Backpressure": str(res.get("reason") or "spool-unavailable")},
        )
    return res


class ModbusReadFrame(BaseModel):
    factory_id: str = "f1"
    line_id: str = "l1"
    machine_id: str = Field(min_length=1, max_length=80)
    function_code: int = 3
    registers: list[int] = Field(min_length=12, max_length=32)


class S7ReadFrame(BaseModel):
    factory_id: str = "f1"
    line_id: str = "l1"
    machine_id: str = Field(min_length=1, max_length=80)
    operation: str = "READ_DB"
    area: str = "DB"
    db_number: int = 100
    fields: dict[str, Any]


class OeeTargetUpdate(BaseModel):
    ideal_cycle_time_ms: float = Field(gt=100.0, le=600000.0)
    reason: str = Field(default="Standard shift calibration", min_length=3, max_length=200)


class DowntimeAnnotation(BaseModel):
    machine_id: str = Field(min_length=1, max_length=80)
    reason_code: str = Field(min_length=2, max_length=80)
    duration_min: float = Field(default=15.0, gt=0.0, le=720.0)
    downtime_type: str = Field(default="UNPLANNED", pattern=r"^(PLANNED|UNPLANNED)$")
    work_order_code: str = Field(default="", max_length=60)
    event_key: str | None = Field(default=None, max_length=120)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    note: str = Field(default="", max_length=250)

    @model_validator(mode="after")
    def _validate_interval(self) -> "DowntimeAnnotation":
        if self.started_at is not None and self.ended_at is not None:
            if self.ended_at <= self.started_at:
                raise ValueError("ended_at must be strictly greater than started_at.")
            span_min = (self.ended_at - self.started_at).total_seconds() / 60.0
            if span_min > 1440.0:
                raise ValueError("Downtime event interval cannot exceed 24 hours (1440 minutes).")
        return self


class ShiftBreakPayload(BaseModel):
    break_name: str = Field(default="Planned Break", min_length=1, max_length=80)
    start_time_local: str = Field(pattern=r"^\d{2}:\d{2}(:\d{2})?$")
    end_time_local: str = Field(pattern=r"^\d{2}:\d{2}(:\d{2})?$")


class ShiftPayload(BaseModel):
    shift_code: str = Field(min_length=2, max_length=40)
    name_ar: str = Field(min_length=2, max_length=120)
    name_en: str = Field(min_length=2, max_length=120)
    start_time_local: str = Field(pattern=r"^\d{2}:\d{2}(:\d{2})?$")
    end_time_local: str = Field(pattern=r"^\d{2}:\d{2}(:\d{2})?$")
    planned_break_min: float = Field(default=0.0, ge=0.0, le=180.0)
    breaks: list[ShiftBreakPayload] | None = None
    active: bool = True


class MachineProfilePayload(BaseModel):
    machine_id: str = Field(min_length=1, max_length=80)
    line_id: str = Field(default="l1", max_length=40)
    machine_name_ar: str = Field(min_length=2, max_length=160)
    machine_name_en: str = Field(min_length=2, max_length=160)
    manufacturer: str = Field(default="Unknown", max_length=120)
    model: str = Field(default="Standard", max_length=120)
    serial_number: str = Field(default="", max_length=120)
    machine_type: str = Field(default="Industrial", max_length=120)
    installation_date: str = Field(default="2026-01-01", max_length=40)
    plc_vendor: str = Field(default="Standard PLC", max_length=120)
    plc_address: str = Field(default="Not Configured", max_length=120)
    protocol: str = Field(default="Modbus TCP Read-Only", max_length=120)


class AssetPayload(BaseModel):
    asset_code: str = Field(min_length=2, max_length=60)
    machine_id: str = Field(min_length=1, max_length=80)
    asset_name_ar: str = Field(min_length=2, max_length=180)
    asset_name_en: str = Field(min_length=2, max_length=180)
    category: str = Field(default="Industrial Machinery", max_length=100)
    acquisition_date: str = Field(default="2026-01-01", max_length=40)
    acquisition_value_egp: float = Field(default=0.0, ge=0.0)
    warranty_until: str = Field(default="2028-01-01", max_length=40)
    lifecycle_stage: str = Field(default="OPERATIONAL", max_length=40)
    criticality: str = Field(default="B-HIGH", max_length=40)


class AlarmRulePayload(BaseModel):
    rule_id: str = Field(min_length=2, max_length=40)
    metric_key: str = Field(min_length=2, max_length=60)
    operator: str = Field(pattern=r"^(==|!=|>=|<=|>|<)$")
    threshold: float
    severity: str = Field(pattern=r"^(CRITICAL|HIGH|MEDIUM|LOW|INFO)$")
    title_ar: str = Field(min_length=2, max_length=180)
    title_en: str = Field(min_length=2, max_length=180)
    enabled: bool = True


class WorkOrderUpdatePayload(BaseModel):
    order_code: str = Field(min_length=2, max_length=60)
    product_name: str = Field(min_length=2, max_length=120)
    target_qty: int = Field(ge=100, le=1000000)
    ideal_cycle_ms: float = Field(default=4000.0, ge=500.0, le=600000.0)
    unit_value_egp: float = Field(default=3.5, ge=0.1, le=10000.0)
    downtime_hour_cost_egp: float = Field(default=6500.0, ge=100.0, le=500000.0)


class RoiCalculationRequest(BaseModel):
    machines_count: int = Field(default=10, ge=1, le=200)
    unplanned_downtime_hours_month: float = Field(default=35.0, ge=1.0, le=720.0)
    downtime_hour_cost_egp: float = Field(default=6500.0, ge=200.0, le=250000.0)
    idle_power_kw: float = Field(default=30.0, ge=0.0, le=5000.0)
    idle_hours_month: float = Field(default=40.0, ge=0.0, le=720.0)
    electricity_tariff_egp: float = Field(default=2.65, ge=0.5, le=20.0)
    engineers_count: int = Field(default=3, ge=1, le=100)
    engineer_monthly_salary_egp: float = Field(default=10000.0, ge=3000.0, le=150000.0)


@app.post("/api/v1/protocols/modbus/decode", status_code=200)
async def modbus_decode_endpoint(
    frame: ModbusReadFrame,
    ingest_reading: bool = False,
    principal: Principal = Depends(require_permission("protocol:decode", auth_store, audit)),
) -> dict[str, Any]:
    try:
        decoded = decode_modbus_holding_registers(
            frame.registers,
            machine_id=frame.machine_id,
            factory_id=frame.factory_id,
            line_id=frame.line_id,
            function_code=frame.function_code,
        )
    except ReadOnlyProtocolViolationError as exc:
        await asyncio.to_thread(
            audit.record,
            actor=principal.actor,
            role=principal.role,
            action="protocol:modbus_write_blocked",
            resource=f"machine/{frame.machine_id}",
            outcome="BLOCKED_SAFETY_VIOLATION",
            detail=str(exc),
        )
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    item = Telemetry.model_validate(decoded)
    if ingest_reading:
        await _ingest_internal(item, source="modbus-ro")
    return {"protocol": "modbus-tcp-ro", "function_code": frame.function_code, "telemetry": item.model_dump(mode="json")}


@app.post("/api/v1/protocols/s7/decode", status_code=200)
async def s7_decode_endpoint(
    frame: S7ReadFrame,
    ingest_reading: bool = False,
    principal: Principal = Depends(require_permission("protocol:decode", auth_store, audit)),
) -> dict[str, Any]:
    try:
        decoded = decode_s7_db_payload(
            frame.fields,
            machine_id=frame.machine_id,
            factory_id=frame.factory_id,
            line_id=frame.line_id,
            operation=frame.operation,
            area=frame.area,
        )
    except ReadOnlyProtocolViolationError as exc:
        await asyncio.to_thread(
            audit.record,
            actor=principal.actor,
            role=principal.role,
            action="protocol:s7_write_blocked",
            resource=f"machine/{frame.machine_id}",
            outcome="BLOCKED_SAFETY_VIOLATION",
            detail=str(exc),
        )
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    item = Telemetry.model_validate(decoded)
    if ingest_reading:
        await _ingest_internal(item, source="s7-ro")
    return {"protocol": "siemens-s7-ro", "db_number": frame.db_number, "telemetry": item.model_dump(mode="json")}


@app.put("/api/v1/oee/target", status_code=200)
async def update_oee_target(
    payload: OeeTargetUpdate,
    principal: Principal = Depends(require_permission("oee:configure", auth_store, audit)),
) -> dict[str, Any]:
    old_val = runtime_settings["ideal_cycle_time_ms"]
    runtime_settings["ideal_cycle_time_ms"] = payload.ideal_cycle_time_ms
    await asyncio.to_thread(
        repo.set_setting,
        "ideal_cycle_time_ms",
        payload.ideal_cycle_time_ms,
        updated_by=principal.actor,
        branch_id=principal.branch_id,
    )
    entry = await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="oee:configure",
        resource="settings/ideal_cycle_time_ms",
        outcome="ALLOWED",
        detail=f"Changed ideal_cycle_time_ms from {old_val} to {payload.ideal_cycle_time_ms} ({payload.reason})",
    )
    return {"updated": True, "ideal_cycle_time_ms": payload.ideal_cycle_time_ms, "audit": entry}


def _scoped_latest_items(branch_id: str | None) -> list[Telemetry]:
    apply_stale_watchdog()
    items = list(latest.values())
    if branch_id is not None:
        return [it for it in items if it.factory_id == branch_id]
    return items


@app.post("/api/v1/downtime/annotate", status_code=201)
async def annotate_downtime(
    payload: DowntimeAnnotation,
    principal: Principal = Depends(require_permission("downtime:annotate", auth_store, audit)),
) -> dict[str, Any]:
    eff_branch = principal.effective_branch()
    m_item = latest.get(payload.machine_id)
    if eff_branch is not None and m_item is not None and m_item.factory_id != eff_branch:
        raise HTTPException(status_code=403, detail="Forbidden: machine belongs to another branch.")
    event_entry = commercial.add_downtime_event(
        machine_id=payload.machine_id,
        reason_code=payload.reason_code,
        duration_min=payload.duration_min,
        note=payload.note,
        actor=principal.actor,
        branch_id=principal.branch_id,
        downtime_type=payload.downtime_type,
        work_order_code=payload.work_order_code,
        event_key=payload.event_key,
        started_at=payload.started_at,
        ended_at=payload.ended_at,
    )
    entry = await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="downtime:annotate",
        resource=f"machine/{payload.machine_id}",
        outcome="ALLOWED",
        detail=f"Reason={payload.reason_code} Duration={payload.duration_min}m Loss={event_entry['cost_loss_egp']} EGP Note={payload.note}",
        branch_id=principal.branch_id,
    )
    return {"recorded": True, "downtime_event": event_entry, "audit": entry}


@app.put("/api/v1/work-orders/{machine_id}", status_code=200)
async def update_machine_work_order(
    machine_id: str,
    payload: WorkOrderUpdatePayload,
    principal: Principal = Depends(require_permission("oee:configure", auth_store, audit)),
) -> dict[str, Any]:
    # Composite PK (branch_id, machine_id) isolates each branch's work orders independently
    updated = commercial.update_work_order(
        machine_id,
        order_code=payload.order_code,
        product_name=payload.product_name,
        target_qty=payload.target_qty,
        ideal_cycle_ms=payload.ideal_cycle_ms,
        unit_value_egp=payload.unit_value_egp,
        downtime_hour_cost_egp=payload.downtime_hour_cost_egp,
        branch_id=principal.branch_id,
    )
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="oee:configure",
        resource=f"work-orders/{machine_id}",
        outcome="ALLOWED",
        detail=f"Updated work order {payload.order_code} ({payload.product_name}) target={payload.target_qty}",
        branch_id=principal.branch_id,
    )
    return {"updated": True, "work_order": updated}


@app.post("/api/v1/alerts/{alert_id}/ack", status_code=200)
async def acknowledge_alert(
    alert_id: str,
    principal: Principal = Depends(require_permission("alerts:ack", auth_store, audit)),
) -> dict[str, Any]:
    commercial.acknowledge_alert(alert_id, actor=principal.actor, branch_id=principal.branch_id)
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="alerts:ack",
        resource=f"alerts/{alert_id}",
        outcome="ALLOWED",
        detail=f"Acknowledged alert {alert_id}",
        branch_id=principal.branch_id,
    )
    return {"acknowledged": True, "alert_id": alert_id}


@app.post("/api/v1/roi/calculate", status_code=200)
def roi_calculator_endpoint(
    req: RoiCalculationRequest,
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    return calculate_factory_roi(**req.model_dump())


def _compute_branch_oee_bundle(
    branch_id: str | None,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    window_hours: float = 8.0,
    machine_id: str | None = None,
    shift_code: str | None = None,
    shift_date: date | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Compute real PostgreSQL time-series OEE & energy for a branch over [window_start, window_end] or a branch shift."""
    if not is_db_configured():
        return aggregate_plant_oee([]), {}

    shift_ctx: dict[str, Any] | None = None
    shift_break_intervals: list[tuple[datetime, datetime]] | None = None
    tz_name = repo.get_branch_timezone(branch_id)
    now_utc = datetime.now(timezone.utc)

    if shift_code:
        shift_row = repo.get_shift(shift_code, branch_id=branch_id)
        if shift_row is None:
            raise HTTPException(status_code=404, detail=f"Shift '{shift_code}' not found in your branch.")
        # Default shift date uses the branch's LOCAL timezone, never UTC date!
        target_date = shift_date or get_branch_local_date(tz_name, now_utc)
        shift_win = resolve_shift_window(shift_row, target_date, tz_name, breaks=shift_row.get("breaks", []))
        ws = window_start or shift_win["window_start_utc"]
        we = window_end or shift_win["window_end_utc"]
        shift_break_intervals = shift_win["break_intervals_utc"]
        effective_break_sec = compute_shift_break_overlap_sec(shift_win, ws, we)
        shift_ctx = {
            "shift_code": shift_win["shift_code"],
            "name_ar": shift_win["name_ar"],
            "name_en": shift_win["name_en"],
            "timezone_name": shift_win["timezone_name"],
            "shift_date": shift_win["shift_date"],
            "crosses_midnight": shift_win["crosses_midnight"],
            "window_start_local": shift_win["window_start_local"],
            "window_end_local": shift_win["window_end_local"],
            "window_start_utc": shift_win["window_start_utc"].isoformat(),
            "window_end_utc": shift_win["window_end_utc"].isoformat(),
            "shift_span_sec": shift_win["shift_span_sec"],
            "planned_break_sec": shift_win["planned_break_sec"],
            "breaks": shift_win["breaks"],
            "effective_planned_break_sec": round(effective_break_sec, 1),
        }
    else:
        we = window_end or now_utc
        ws = window_start or (we - timedelta(hours=max(window_hours, 0.05)))

    grouped = repo.load_telemetry_window(
        branch_id=branch_id,
        window_start=ws,
        window_end=we,
        machine_id=machine_id,
    )
    dt_events = repo.load_downtime_events_window(
        branch_id=branch_id,
        window_start=ws,
        window_end=we,
        machine_id=machine_id,
    )
    wos = repo.load_work_orders(branch_id=branch_id)
    default_cycle = float(runtime_settings["ideal_cycle_time_ms"])

    machine_ids = sorted(set(grouped.keys()) | set(dt_events.keys()) | ({machine_id} if machine_id else set()))
    per_machine: dict[str, dict[str, Any]] = {}
    for m_id in machine_ids:
        wo = wos.get(m_id)
        ideal_ms = float(wo["ideal_cycle_ms"]) if wo else default_cycle
        per_machine[m_id] = compute_machine_timeseries_oee_and_energy(
            grouped.get(m_id, []),
            window_start=ws,
            window_end=we,
            ideal_cycle_time_ms=ideal_ms,
            downtime_events=dt_events.get(m_id, []),
            shift_break_intervals=shift_break_intervals,
            reference_now=now_utc,
        )

    plant = aggregate_plant_oee(list(per_machine.values()))
    plant["window_start"] = ws.isoformat()
    plant["window_end"] = we.isoformat()
    plant["branch_timezone"] = tz_name
    if shift_ctx is not None:
        plant["shift_context"] = shift_ctx
    return plant, per_machine


@app.get("/api/v1/oee/report")
def oee_report_endpoint(
    window_hours: float = 8.0,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    machine_id: str | None = None,
    shift_code: str | None = None,
    shift_date: date | None = None,
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    eff_branch = principal.effective_branch()
    plant, per_machine = _compute_branch_oee_bundle(
        eff_branch,
        window_start=window_start,
        window_end=window_end,
        window_hours=window_hours,
        machine_id=machine_id,
        shift_code=shift_code,
        shift_date=shift_date,
    )
    return {
        "branch_id": eff_branch or "all",
        "shift_context": plant.get("shift_context"),
        "plant": plant,
        "machines": per_machine,
    }


@app.get("/api/v1/shifts")
def list_shifts_endpoint(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    return {"shifts": repo.load_shifts(branch_id=principal.effective_branch())}


@app.post("/api/v1/shifts", status_code=201)
async def upsert_shift_endpoint(
    payload: ShiftPayload,
    principal: Principal = Depends(require_permission("oee:configure", auth_store, audit)),
) -> dict[str, Any]:
    saved = repo.upsert_shift(payload.model_dump(), branch_id=principal.branch_id)
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="shift:configure",
        resource=f"shifts/{saved['shift_code']}",
        outcome="ALLOWED",
        detail=f"Configured shift {saved['shift_code']} ({saved['start_time_local']} - {saved['end_time_local']})",
        branch_id=principal.branch_id,
    )
    return {"saved": True, "shift": saved}


@app.get("/api/v1/machine-profiles")
def list_machine_profiles_endpoint(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    return {"profiles": list(repo.load_machine_profiles(branch_id=principal.effective_branch()).values())}


@app.post("/api/v1/machine-profiles", status_code=201)
async def upsert_machine_profile_endpoint(
    payload: MachineProfilePayload,
    principal: Principal = Depends(require_permission("oee:configure", auth_store, audit)),
) -> dict[str, Any]:
    saved = repo.upsert_machine_profile(payload.model_dump(), branch_id=principal.branch_id)
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="machine_profile:configure",
        resource=f"machine_profiles/{saved['machine_id']}",
        outcome="ALLOWED",
        detail=f"Saved read-only machine profile for {saved['machine_id']}",
        branch_id=principal.branch_id,
    )
    return {"saved": True, "profile": saved}


@app.get("/api/v1/assets")
def list_assets_endpoint(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    return {"assets": repo.load_assets(branch_id=principal.effective_branch())}


@app.post("/api/v1/assets", status_code=201)
async def upsert_asset_endpoint(
    payload: AssetPayload,
    principal: Principal = Depends(require_permission("maintenance:log", auth_store, audit)),
) -> dict[str, Any]:
    saved = repo.upsert_asset(payload.model_dump(), branch_id=principal.branch_id)
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="asset:configure",
        resource=f"assets/{saved['asset_code']}",
        outcome="ALLOWED",
        detail=f"Saved asset {saved['asset_code']} ({saved['machine_id']})",
        branch_id=principal.branch_id,
    )
    return {"saved": True, "asset": saved}


@app.delete("/api/v1/assets/{asset_code}")
async def delete_asset_endpoint(
    asset_code: str,
    principal: Principal = Depends(require_permission("maintenance:log", auth_store, audit)),
) -> dict[str, Any]:
    deleted = repo.delete_asset(asset_code, branch_id=principal.branch_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Asset not found in your branch.")
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="asset:delete",
        resource=f"assets/{asset_code}",
        outcome="ALLOWED",
        detail=f"Deleted asset {asset_code}",
        branch_id=principal.branch_id,
    )
    return {"deleted": True, "asset_code": asset_code}


@app.get("/api/v1/alarm-rules")
def list_alarm_rules_endpoint(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    return {"alarm_rules": repo.load_alarm_rules(branch_id=principal.effective_branch())}


@app.post("/api/v1/alarm-rules", status_code=201)
async def upsert_alarm_rule_endpoint(
    payload: AlarmRulePayload,
    principal: Principal = Depends(require_permission("oee:configure", auth_store, audit)),
) -> dict[str, Any]:
    saved = repo.upsert_alarm_rule(payload.model_dump(), branch_id=principal.branch_id)
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="alarm_rule:configure",
        resource=f"alarm_rules/{saved['rule_id']}",
        outcome="ALLOWED",
        detail=f"Saved alarm rule {saved['rule_id']} ({saved['metric_key']} {saved['operator']} {saved['threshold']})",
        branch_id=principal.branch_id,
    )
    return {"saved": True, "alarm_rule": saved}


@app.delete("/api/v1/alarm-rules/{rule_id}")
async def delete_alarm_rule_endpoint(
    rule_id: str,
    principal: Principal = Depends(require_permission("oee:configure", auth_store, audit)),
) -> dict[str, Any]:
    deleted = repo.delete_alarm_rule(rule_id, branch_id=principal.branch_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Alarm rule not found in your branch.")
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="alarm_rule:delete",
        resource=f"alarm_rules/{rule_id}",
        outcome="ALLOWED",
        detail=f"Deleted alarm rule {rule_id}",
        branch_id=principal.branch_id,
    )
    return {"deleted": True, "rule_id": rule_id}


@app.get("/api/v1/dashboard/commercial")
def commercial_dashboard_endpoint(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    eff_branch = principal.effective_branch()
    items = _scoped_latest_items(eff_branch)
    plant_oee, per_machine = _compute_branch_oee_bundle(eff_branch)
    oee_summary = _build_summary(items, plant_oee=plant_oee)
    return commercial.build_commercial_snapshot(items, oee_summary, branch_id=eff_branch, timeseries_reports=per_machine)


class CmmsCreatePayload(BaseModel):
    machine_id: str = Field(min_length=1, max_length=80)
    maintenance_type: str = Field(default="PREVENTIVE", max_length=40)
    priority: str = Field(default="HIGH", max_length=30)
    title_ar: str = Field(min_length=3, max_length=200)
    assigned_tech: str = Field(default="فريق الصيانة الميداني", max_length=120)
    estimated_cost_egp: float = Field(default=1200.0, ge=0.0)
    spare_parts: str = Field(default="", max_length=200)


class CmmsStatusUpdatePayload(BaseModel):
    status: str = Field(min_length=2, max_length=40)


class ErpConnectionPayload(BaseModel):
    conn_id: str | None = None
    erp_type: str = Field(min_length=2, max_length=60)
    display_name: str = Field(min_length=2, max_length=120)
    protocol_type: str = Field(default="REST API / JSON", max_length=80)
    endpoint_url: str = Field(min_length=4, max_length=250)
    auth_mode: str = Field(default="OAuth2 / API Key", max_length=80)
    sync_schedule: str = Field(default="Every 15 Minutes", max_length=80)
    enabled: bool = True
    field_mapping: dict[str, str] | None = None


class ControlCommandPayload(BaseModel):
    machine_id: str = Field(min_length=1, max_length=80)
    command_type: str = Field(min_length=2, max_length=60)
    target_parameter: str = Field(default="CYCLE_SETPOINT_MS", max_length=80)
    requested_value: str = Field(min_length=1, max_length=80)


class AiQueryPayload(BaseModel):
    question: str = Field(min_length=2, max_length=400)


@app.get("/api/v1/enterprise/suite")
def enterprise_suite_endpoint(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    eff_branch = principal.effective_branch()
    items = _scoped_latest_items(eff_branch)
    plant_oee, per_machine = _compute_branch_oee_bundle(eff_branch)
    oee_summary = _build_summary(items, plant_oee=plant_oee)
    comm_snap = commercial.build_commercial_snapshot(items, oee_summary, branch_id=eff_branch, timeseries_reports=per_machine)
    # Audit logs are strictly gated by audit:read AND scoped to user's branch
    recent_audit = audit.recent(25, branch_id=eff_branch) if principal.has_permission("audit:read") else []
    health_snap = {**health(), "rbac_roles": sorted(ROLE_PERMISSIONS.keys())}
    return enterprise.build_enterprise_payload(comm_snap, health_snap, recent_audit, branch_id=eff_branch)


@app.post("/api/v1/cmms/work-orders", status_code=201)
async def create_cmms_work_order_endpoint(
    payload: CmmsCreatePayload,
    principal: Principal = Depends(require_permission("maintenance:log", auth_store, audit)),
) -> dict[str, Any]:
    order = enterprise.create_cmms_order(payload.model_dump(), branch_id=principal.branch_id)
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="maintenance:log",
        resource=f"cmms/{order['wo_number']}",
        outcome="ALLOWED",
        detail=f"Created CMMS {order['maintenance_type']} order for {order['machine_id']}: {order['title_ar']}",
        branch_id=principal.branch_id,
    )
    return {"created": True, "work_order": order}


@app.put("/api/v1/cmms/work-orders/{order_id}/status", status_code=200)
async def update_cmms_work_order_status_endpoint(
    order_id: int,
    payload: CmmsStatusUpdatePayload,
    principal: Principal = Depends(require_permission("maintenance:log", auth_store, audit)),
) -> dict[str, Any]:
    eff_branch = principal.effective_branch()
    existing = repo.get_cmms_order(order_id, branch_id=eff_branch)
    if existing is None:
        if eff_branch is not None and repo.get_cmms_order(order_id) is not None:
            raise HTTPException(status_code=403, detail="Forbidden: CMMS work order belongs to another branch.")
        raise HTTPException(status_code=404, detail="CMMS work order not found")
    updated = enterprise.update_cmms_status(order_id, payload.status, branch_id=eff_branch)
    if updated is None:
        raise HTTPException(status_code=404, detail="CMMS work order not found")
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="maintenance:log",
        resource=f"cmms/{updated['wo_number']}",
        outcome="ALLOWED",
        detail=f"Updated CMMS status to {updated['status']}",
        branch_id=principal.branch_id,
    )
    return {"updated": True, "work_order": updated}


@app.post("/api/v1/integrations/erp", status_code=201)
async def register_erp_connector_endpoint(
    payload: ErpConnectionPayload,
    principal: Principal = Depends(require_permission("erp:manage", auth_store, audit)),
) -> dict[str, Any]:
    # Composite PK (branch_id, conn_id) keeps each branch's connectors strictly isolated
    conn = enterprise.register_or_update_erp(payload.model_dump(), branch_id=principal.branch_id)
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="erp:configure",
        resource=f"erp/{conn['conn_id']}",
        outcome="ALLOWED",
        detail=f"Configured Universal ERP connector {conn['erp_type']} ({conn['endpoint_url']})",
        branch_id=principal.branch_id,
    )
    return {"configured": True, "connector": conn}


@app.post("/api/v1/integrations/erp/{conn_id}/sync", status_code=200)
async def trigger_erp_sync_endpoint(
    conn_id: str,
    principal: Principal = Depends(require_permission("erp:manage", auth_store, audit)),
) -> dict[str, Any]:
    eff_branch = principal.effective_branch()
    try:
        log_entry = enterprise.trigger_erp_sync(conn_id, max(len(_scoped_latest_items(eff_branch)), 1), branch_id=eff_branch)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Forbidden: ERP connector belongs to another branch.") from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="erp:sync",
        resource=f"erp/{conn_id}",
        outcome="ALLOWED",
        detail=log_entry["detail"],
        branch_id=principal.branch_id,
    )
    return {"synced": True, "sync_log": log_entry}


@app.post("/api/v1/control/command", status_code=200)
async def execute_control_command_endpoint(
    payload: ControlCommandPayload,
    principal: Principal = Depends(require_permission("oee:configure", auth_store, audit)),
) -> dict[str, Any]:
    eff_branch = principal.effective_branch()
    m_item = latest.get(payload.machine_id)
    if eff_branch is not None and m_item is not None and m_item.factory_id != eff_branch:
        raise HTTPException(status_code=403, detail="Forbidden: machine belongs to another branch.")
    result = enterprise.evaluate_control_command(
        machine_id=payload.machine_id,
        command_type=payload.command_type,
        target_parameter=payload.target_parameter,
        requested_value=payload.requested_value,
        actor=principal.actor,
        role=principal.role,
        branch_id=principal.branch_id,
    )
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action=f"control:{payload.command_type.lower()}",
        resource=f"machine/{payload.machine_id}",
        outcome=result["status"],
        detail=result["interlock_check"],
        branch_id=principal.branch_id,
    )
    return {"command": result}


@app.post("/api/v1/ai/ask", status_code=200)
def ask_ai_industrial_assistant_endpoint(
    payload: AiQueryPayload,
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    suite_data = enterprise_suite_endpoint(principal=principal)
    return enterprise.answer_ai_question(payload.question, suite_data)


@app.get("/api/v1/reports/shift.csv")
def export_shift_csv(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> Response:
    eff_branch = principal.effective_branch()
    items = _scoped_latest_items(eff_branch)
    oee_summary = _build_summary(items)
    csv_data = commercial.generate_shift_csv(items, oee_summary, branch_id=eff_branch)
    return Response(
        content=csv_data.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="smart-factory-shift-report.csv"'},
    )


@app.get("/api/v1/audit-logs")
async def get_audit_logs(
    limit: int = 50,
    principal: Principal = Depends(require_permission("audit:read", auth_store, audit)),
) -> dict[str, Any]:
    eff_branch = principal.effective_branch()
    await asyncio.to_thread(
        audit.record,
        actor=principal.actor,
        role=principal.role,
        action="audit:read",
        resource="audit_logs",
        outcome="ALLOWED",
        detail=f"Queried recent {limit} audit log entries",
        branch_id=principal.branch_id,
    )
    logs = await asyncio.to_thread(audit.recent, limit, branch_id=eff_branch)
    return {"actor": principal.actor, "role": principal.role, "branch_id": principal.branch_id, "count": len(logs), "logs": logs}


@app.get("/api/v1/rbac/roles")
def list_rbac_roles(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, list[str]]:
    return {role: sorted(perms) for role, perms in ROLE_PERMISSIONS.items()}


@app.get("/api/v1/machines")
def machines(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> list[dict[str, Any]]:
    items = _scoped_latest_items(principal.effective_branch())
    return [item.model_dump(mode="json") for item in sorted(items, key=lambda x: x.machine_id)]


def _build_summary(
    items: list[Telemetry] | None = None,
    *,
    plant_oee: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if items is None:
        apply_stale_watchdog()
        items = list(latest.values())
    running = sum(1 for item in items if item.state_desc.upper() == "RUNNING")
    faults = sum(1 for item in items if item.state_desc.upper() in {"FAULT", "ERROR"})
    idle = sum(1 for item in items if item.state_desc.upper() == "IDLE")
    disconnected = sum(1 for item in items if item.state_desc.upper() == "DISCONNECTED" or item.status == -1)
    power = round(sum(item.power_kw for item in items), 2)
    total = sum(item.total_count for item in items)
    good = sum(item.good_count for item in items)
    rejects = sum(item.reject_count for item in items)
    if plant_oee is not None:
        avail_pct = plant_oee["availability_pct"]
        perf_pct = plant_oee["performance_pct"]
        qual_pct = plant_oee["quality_pct"]
        oee_pct = plant_oee["oee_pct"]
        reliability = plant_oee["data_reliability"]
        provenance = plant_oee.get("data_provenance", "INSUFFICIENT_DATA")
        energy_reliability = plant_oee.get("energy_reliability", "INSUFFICIENT_DATA")
        breakdown = plant_oee.get("audit_breakdown")
    else:
        oee_metrics = compute_oee_metrics(items)
        avail_pct = oee_metrics["availability_pct"]
        perf_pct = oee_metrics["performance_pct"]
        qual_pct = oee_metrics["quality_pct"]
        oee_pct = oee_metrics["oee_pct"]
        reliability = "SNAPSHOT_FALLBACK"
        provenance = "DERIVED"
        energy_reliability = "INSUFFICIENT_DATA"
        breakdown = None
    return {
        "machines": len(items),
        "running": running,
        "idle": idle,
        "faults": faults,
        "disconnected": disconnected,
        "power_kw": power,
        "total_count": total,
        "good_count": good,
        "reject_count": rejects,
        "availability_pct": avail_pct,
        "performance_pct": perf_pct,
        "quality_pct": qual_pct,
        "oee_estimate": oee_pct,
        "oee_reliability": reliability,
        "data_provenance": provenance,
        "energy_reliability": energy_reliability,
        "oee_breakdown": breakdown,
        "ideal_cycle_time_ms": runtime_settings["ideal_cycle_time_ms"],
        "samples": sum(counts.values()),
        "spool_pending": spool.count()["total"],
    }


@app.get("/api/v1/summary")
def summary(
    principal: Principal = Depends(require_permission("telemetry:read", auth_store, audit)),
) -> dict[str, Any]:
    eff_branch = principal.effective_branch()
    plant_oee, _ = _compute_branch_oee_bundle(eff_branch)
    return _build_summary(_scoped_latest_items(eff_branch), plant_oee=plant_oee)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    token = websocket.cookies.get(SESSION_COOKIE_NAME) or websocket.query_params.get("token")
    try:
        user = auth_store.resolve_session(token)
    except DatabaseUnavailableError:
        await websocket.close(code=1011)
        return
    if user is None:
        await websocket.close(code=4401)
        return
    await hub.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        hub.disconnect(websocket)
