"""PostgreSQL operational repositories with strict branch isolation and explicit DB error handling.

Phase 3A Closure Guarantees:
- Never swallows PostgreSQL operational/connection errors as empty lists or fake successes.
- Differentiates between 'no records found' and 'database unavailable' (`DatabaseUnavailableError` -> HTTP 503).
- Enforces `branch_id` filtering on all branch-scoped reads and updates.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from app.auth import LOCAL_BRANCH_ID
from app.db import db_connection


class OperationalRepository:
    """Transactional PostgreSQL persistence for core factory operational entities."""

    def get_setting(self, key: str, default: Any = None, *, branch_id: str = LOCAL_BRANCH_ID) -> Any:
        with db_connection() as conn:
            row = conn.execute(
                "SELECT value_json FROM system_settings WHERE branch_id = %s AND key = %s",
                (branch_id, key),
            ).fetchone()
            if row is None:
                return default
            return json.loads(row["value_json"])

    def set_setting(
        self,
        key: str,
        value: Any,
        *,
        updated_by: str = "system",
        branch_id: str = LOCAL_BRANCH_ID,
    ) -> None:
        with db_connection(as_dict=False) as conn:
            conn.execute(
                """
                INSERT INTO system_settings (key, branch_id, value_json, updated_by, updated_at)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (branch_id, key) DO UPDATE SET
                    value_json = EXCLUDED.value_json,
                    updated_by = EXCLUDED.updated_by,
                    updated_at = NOW()
                """,
                (key, branch_id, json.dumps(value), updated_by),
            )

    # ---------------- WORK ORDERS ----------------
    def load_work_orders(self, *, branch_id: str | None = None) -> dict[str, dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    "SELECT * FROM work_orders WHERE branch_id = %s ORDER BY machine_id ASC",
                    (branch_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM work_orders ORDER BY branch_id ASC, machine_id ASC").fetchall()
            return {str(r["machine_id"]): dict(r) for r in rows}

    def get_work_order(self, machine_id: str, *, branch_id: str | None = None) -> dict[str, Any] | None:
        with db_connection() as conn:
            if branch_id is not None:
                row = conn.execute(
                    "SELECT * FROM work_orders WHERE branch_id = %s AND machine_id = %s",
                    (branch_id, machine_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM work_orders WHERE machine_id = %s",
                    (machine_id,),
                ).fetchone()
            return dict(row) if row else None

    def upsert_work_order(self, wo: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> None:
        with db_connection(as_dict=False) as conn:
            conn.execute(
                """
                INSERT INTO work_orders (
                    machine_id, order_code, product_name, machine_title_ar, protocol_label,
                    target_qty, ideal_cycle_ms, unit_value_egp, downtime_hour_cost_egp, branch_id, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (branch_id, machine_id) DO UPDATE SET
                    order_code = EXCLUDED.order_code,
                    product_name = EXCLUDED.product_name,
                    machine_title_ar = EXCLUDED.machine_title_ar,
                    protocol_label = EXCLUDED.protocol_label,
                    target_qty = EXCLUDED.target_qty,
                    ideal_cycle_ms = EXCLUDED.ideal_cycle_ms,
                    unit_value_egp = EXCLUDED.unit_value_egp,
                    downtime_hour_cost_egp = EXCLUDED.downtime_hour_cost_egp,
                    updated_at = NOW()
                """,
                (
                    wo["machine_id"],
                    wo["order_code"],
                    wo["product_name"],
                    wo.get("machine_title_ar", wo["machine_id"]),
                    wo.get("protocol_label", "Modbus / S7 Read-Only"),
                    int(wo["target_qty"]),
                    float(wo["ideal_cycle_ms"]),
                    float(wo["unit_value_egp"]),
                    float(wo["downtime_hour_cost_egp"]),
                    branch_id,
                ),
            )

    # ---------------- DOWNTIME EVENTS ----------------
    def load_downtime_events(self, *, branch_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, ts, machine_id, state_desc, duration_min, reason_code,
                           reason_label_ar, cost_loss_egp, note, actor, branch_id,
                           downtime_type, work_order_code, event_key
                    FROM downtime_events
                    WHERE branch_id = %s
                    ORDER BY ts DESC, id DESC
                    LIMIT %s
                    """,
                    (branch_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, ts, machine_id, state_desc, duration_min, reason_code,
                           reason_label_ar, cost_loss_egp, note, actor, branch_id,
                           downtime_type, work_order_code, event_key
                    FROM downtime_events
                    ORDER BY ts DESC, id DESC
                    LIMIT %s
                    """,
                    (limit,),
                ).fetchall()
            return [
                {
                    **dict(r),
                    "ts": r["ts"].isoformat() if hasattr(r["ts"], "isoformat") else str(r["ts"]),
                }
                for r in rows
            ]

    def insert_downtime_event(self, ev: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> dict[str, Any]:
        dt_type = str(ev.get("downtime_type", "UNPLANNED")).upper()
        if dt_type not in {"PLANNED", "UNPLANNED"}:
            dt_type = "UNPLANNED"
        event_key = ev.get("event_key")
        dur_min = float(ev["duration_min"])
        if dur_min <= 0.0:
            raise ValueError("duration_min must be strictly positive.")
        raw_start = ev.get("started_at")
        raw_end = ev.get("ended_at")
        if isinstance(raw_start, datetime) and isinstance(raw_end, datetime):
            if raw_end <= raw_start:
                raise ValueError("ended_at must be strictly after started_at.")
            started_at = raw_start
            ended_at = raw_end
            dur_min = round((ended_at - started_at).total_seconds() / 60.0, 2)
            ts_val = ended_at
        elif isinstance(raw_start, datetime) and raw_end is None:
            started_at = raw_start
            ended_at = raw_start + timedelta(minutes=dur_min)
            ts_val = ended_at
        elif raw_start is None and isinstance(raw_end, datetime):
            ended_at = raw_end
            started_at = raw_end - timedelta(minutes=dur_min)
            ts_val = ended_at
        else:
            ts_val = ev.get("ts") if isinstance(ev.get("ts"), datetime) else datetime.now(timezone.utc)
            ended_at = ts_val
            started_at = ended_at - timedelta(minutes=dur_min)
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO downtime_events (
                    ts, machine_id, state_desc, duration_min, reason_code,
                    reason_label_ar, cost_loss_egp, note, actor, branch_id,
                    downtime_type, work_order_code, event_key, started_at, ended_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (branch_id, event_key) WHERE event_key IS NOT NULL DO NOTHING
                RETURNING id, ts, started_at, ended_at
                """,
                (
                    ts_val,
                    ev["machine_id"],
                    ev["state_desc"],
                    dur_min,
                    ev["reason_code"],
                    ev["reason_label_ar"],
                    float(ev["cost_loss_egp"]),
                    ev["note"],
                    ev["actor"],
                    branch_id,
                    dt_type,
                    ev.get("work_order_code", ""),
                    event_key,
                    started_at,
                    ended_at,
                ),
            ).fetchone()
            if row is None and event_key:
                existing = conn.execute(
                    """
                    SELECT id, ts, started_at, ended_at, machine_id, state_desc, duration_min, reason_code,
                           reason_label_ar, cost_loss_egp, note, actor, branch_id,
                           downtime_type, work_order_code, event_key
                    FROM downtime_events
                    WHERE branch_id = %s AND event_key = %s
                    """,
                    (branch_id, event_key),
                ).fetchone()
                if existing:
                    return {
                        **dict(existing),
                        "deduplicated": True,
                        "ts": existing["ts"].isoformat() if hasattr(existing["ts"], "isoformat") else str(existing["ts"]),
                        "started_at": existing["started_at"].isoformat() if hasattr(existing["started_at"], "isoformat") else None,
                        "ended_at": existing["ended_at"].isoformat() if hasattr(existing["ended_at"], "isoformat") else None,
                    }
            return {
                **ev,
                "id": int(row["id"]),
                "branch_id": branch_id,
                "downtime_type": dt_type,
                "duration_min": dur_min,
                "deduplicated": False,
                "ts": row["ts"].isoformat() if hasattr(row["ts"], "isoformat") else str(row["ts"]),
                "started_at": row["started_at"].isoformat() if hasattr(row["started_at"], "isoformat") else None,
                "ended_at": row["ended_at"].isoformat() if hasattr(row["ended_at"], "isoformat") else None,
            }

    def load_downtime_events_window(
        self,
        *,
        branch_id: str | None,
        window_start: datetime,
        window_end: datetime,
        machine_id: str | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Load all downtime events whose [started_at, ended_at] interval overlaps [window_start, window_end]."""
        conditions = [
            "COALESCE(ended_at, ts) > %s",
            "COALESCE(started_at, ts - (GREATEST(duration_min, 0.0) * INTERVAL '1 minute')) < %s",
        ]
        params: list[Any] = [window_start, window_end]
        if branch_id is not None:
            conditions.append("branch_id = %s")
            params.append(branch_id)
        if machine_id is not None:
            conditions.append("machine_id = %s")
            params.append(machine_id)
        where_sql = " AND ".join(conditions)
        with db_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT id, ts, machine_id, duration_min, downtime_type, reason_code,
                       work_order_code, event_key,
                       COALESCE(started_at, ts - (GREATEST(duration_min, 0.0) * INTERVAL '1 minute')) AS started_at,
                       COALESCE(ended_at, ts) AS ended_at
                FROM downtime_events
                WHERE {where_sql}
                ORDER BY started_at ASC, id ASC
                """,
                params,
            ).fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            grouped.setdefault(str(r["machine_id"]), []).append(dict(r))
        return grouped

    def sum_downtime_by_machine(
        self,
        *,
        branch_id: str | None,
        window_start: datetime,
        window_end: datetime,
    ) -> dict[str, dict[str, float]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    """
                    SELECT machine_id,
                           SUM(CASE WHEN downtime_type = 'PLANNED' THEN duration_min * 60.0 ELSE 0.0 END) AS planned_sec,
                           SUM(CASE WHEN downtime_type <> 'PLANNED' THEN duration_min * 60.0 ELSE 0.0 END) AS unplanned_sec
                    FROM downtime_events
                    WHERE branch_id = %s AND ts >= %s AND ts <= %s
                    GROUP BY machine_id
                    """,
                    (branch_id, window_start, window_end),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT machine_id,
                           SUM(CASE WHEN downtime_type = 'PLANNED' THEN duration_min * 60.0 ELSE 0.0 END) AS planned_sec,
                           SUM(CASE WHEN downtime_type <> 'PLANNED' THEN duration_min * 60.0 ELSE 0.0 END) AS unplanned_sec
                    FROM downtime_events
                    WHERE ts >= %s AND ts <= %s
                    GROUP BY machine_id
                    """,
                    (window_start, window_end),
                ).fetchall()
            return {
                str(r["machine_id"]): {
                    "planned_sec": float(r["planned_sec"] or 0.0),
                    "unplanned_sec": float(r["unplanned_sec"] or 0.0),
                }
                for r in rows
            }

    # ---------------- TELEMETRY WINDOW QUERIES ----------------
    def load_telemetry_window(
        self,
        *,
        branch_id: str | None,
        window_start: datetime,
        window_end: datetime,
        machine_id: str | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        conditions = ["ts >= %s", "ts <= %s", "machine_id NOT IN ('ALL', 'GATEWAY', '*')"]
        params: list[Any] = [window_start, window_end]
        if branch_id is not None:
            conditions.append("factory_id = %s")
            params.append(branch_id)
        if machine_id is not None:
            conditions.append("machine_id = %s")
            params.append(machine_id)
        where_sql = " AND ".join(conditions)
        with db_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT ts, factory_id, line_id, machine_id, state_desc, status,
                       total_count, good_count, reject_count, cycle_time_ms,
                       power_kw, current_a, voltage_v, pf, temp_c, data_source,
                       voltage_l1_v, voltage_l2_v, voltage_l3_v,
                       current_l1_a, current_l2_a, current_l3_a, energy_kwh_total
                FROM telemetry
                WHERE {where_sql}
                ORDER BY machine_id ASC, ts ASC
                """,
                params,
            ).fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            m_id = str(r["machine_id"])
            grouped.setdefault(m_id, []).append(dict(r))
        return grouped

    # ---------------- BRANCHES & SHIFTS ----------------
    def get_branch_timezone(self, branch_id: str | None) -> str:
        target = branch_id or LOCAL_BRANCH_ID
        with db_connection() as conn:
            row = conn.execute(
                "SELECT timezone_name FROM branches WHERE branch_id = %s",
                (target,),
            ).fetchone()
            if row and row.get("timezone_name"):
                return str(row["timezone_name"])
            return "UTC"

    def _load_shift_breaks_map(self, conn: Any, *, branch_id: str | None = None) -> dict[tuple[str, str], list[dict[str, Any]]]:
        if branch_id is not None:
            b_rows = conn.execute(
                """
                SELECT branch_id, shift_code, break_name, start_time_local, end_time_local
                FROM shift_breaks
                WHERE branch_id = %s
                ORDER BY start_time_local ASC, id ASC
                """,
                (branch_id,),
            ).fetchall()
        else:
            b_rows = conn.execute(
                """
                SELECT branch_id, shift_code, break_name, start_time_local, end_time_local
                FROM shift_breaks
                ORDER BY branch_id ASC, shift_code ASC, start_time_local ASC, id ASC
                """
            ).fetchall()
        out: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for br in b_rows:
            key = (str(br["branch_id"]), str(br["shift_code"]))
            out.setdefault(key, []).append({
                "break_name": str(br["break_name"]),
                "start_time_local": str(br["start_time_local"]),
                "end_time_local": str(br["end_time_local"]),
            })
        return out

    def get_shift(self, shift_code: str, *, branch_id: str | None) -> dict[str, Any] | None:
        with db_connection() as conn:
            if branch_id is not None:
                row = conn.execute(
                    "SELECT * FROM shifts WHERE branch_id = %s AND shift_code = %s",
                    (branch_id, shift_code),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM shifts WHERE shift_code = %s ORDER BY branch_id ASC LIMIT 1",
                    (shift_code,),
                ).fetchone()
            if row is None:
                return None
            b_map = self._load_shift_breaks_map(conn, branch_id=str(row["branch_id"]))
            return {
                **dict(row),
                "start_time_local": str(row["start_time_local"]),
                "end_time_local": str(row["end_time_local"]),
                "breaks": b_map.get((str(row["branch_id"]), str(row["shift_code"])), []),
                "updated_at": row["updated_at"].isoformat() if hasattr(row["updated_at"], "isoformat") else str(row["updated_at"]),
            }

    def list_telemetry_dedup_archive(self, *, branch_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    """
                    SELECT archive_id, original_id, factory_id, machine_id, ts, conflict_type, migration_ref, archived_at
                    FROM telemetry_dedup_archive
                    WHERE factory_id = %s
                    ORDER BY archived_at DESC, archive_id DESC
                    LIMIT %s
                    """,
                    (branch_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT archive_id, original_id, factory_id, machine_id, ts, conflict_type, migration_ref, archived_at
                    FROM telemetry_dedup_archive
                    ORDER BY archived_at DESC, archive_id DESC
                    LIMIT %s
                    """,
                    (limit,),
                ).fetchall()
            return [
                {
                    **dict(r),
                    "ts": r["ts"].isoformat() if hasattr(r["ts"], "isoformat") else str(r["ts"]),
                    "archived_at": r["archived_at"].isoformat() if hasattr(r["archived_at"], "isoformat") else str(r["archived_at"]),
                }
                for r in rows
            ]

    def load_shifts(self, *, branch_id: str | None = None) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    "SELECT * FROM shifts WHERE branch_id = %s ORDER BY start_time_local ASC",
                    (branch_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM shifts ORDER BY branch_id ASC, start_time_local ASC").fetchall()
            b_map = self._load_shift_breaks_map(conn, branch_id=branch_id)
            return [
                {
                    **dict(r),
                    "start_time_local": str(r["start_time_local"]),
                    "end_time_local": str(r["end_time_local"]),
                    "breaks": b_map.get((str(r["branch_id"]), str(r["shift_code"])), []),
                    "updated_at": r["updated_at"].isoformat() if hasattr(r["updated_at"], "isoformat") else str(r["updated_at"]),
                }
                for r in rows
            ]

    def upsert_shift(self, shift: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> dict[str, Any]:
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO shifts (
                    branch_id, shift_code, name_ar, name_en, start_time_local, end_time_local,
                    planned_break_min, active, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (branch_id, shift_code) DO UPDATE SET
                    name_ar = EXCLUDED.name_ar,
                    name_en = EXCLUDED.name_en,
                    start_time_local = EXCLUDED.start_time_local,
                    end_time_local = EXCLUDED.end_time_local,
                    planned_break_min = EXCLUDED.planned_break_min,
                    active = EXCLUDED.active,
                    updated_at = NOW()
                RETURNING *
                """,
                (
                    branch_id,
                    shift["shift_code"],
                    shift["name_ar"],
                    shift["name_en"],
                    shift["start_time_local"],
                    shift["end_time_local"],
                    float(shift.get("planned_break_min", 0.0)),
                    bool(shift.get("active", True)),
                ),
            ).fetchone()
            if shift.get("breaks") is not None:
                conn.execute(
                    "DELETE FROM shift_breaks WHERE branch_id = %s AND shift_code = %s",
                    (branch_id, shift["shift_code"]),
                )
                for br in shift["breaks"]:
                    conn.execute(
                        """
                        INSERT INTO shift_breaks (branch_id, shift_code, break_name, start_time_local, end_time_local)
                        VALUES (%s, %s, %s, %s, %s)
                        ON CONFLICT (branch_id, shift_code, start_time_local, end_time_local) DO UPDATE SET
                            break_name = EXCLUDED.break_name
                        """,
                        (
                            branch_id,
                            shift["shift_code"],
                            str(br.get("break_name") or "Planned Break"),
                            br["start_time_local"],
                            br["end_time_local"],
                        ),
                    )
            b_map = self._load_shift_breaks_map(conn, branch_id=branch_id)
            return {
                **dict(row),
                "start_time_local": str(row["start_time_local"]),
                "end_time_local": str(row["end_time_local"]),
                "breaks": b_map.get((branch_id, str(row["shift_code"])), []),
                "updated_at": row["updated_at"].isoformat() if hasattr(row["updated_at"], "isoformat") else str(row["updated_at"]),
            }

    # ---------------- MACHINE PROFILES ----------------
    def load_machine_profiles(self, *, branch_id: str | None = None) -> dict[str, dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    "SELECT * FROM machine_profiles WHERE branch_id = %s ORDER BY machine_id ASC",
                    (branch_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM machine_profiles ORDER BY branch_id ASC, machine_id ASC").fetchall()
            return {str(r["machine_id"]): dict(r) for r in rows}

    def upsert_machine_profile(self, prof: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> dict[str, Any]:
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO machine_profiles (
                    branch_id, machine_id, factory_id, site_id, line_id,
                    machine_name_ar, machine_name_en, manufacturer, model, serial_number,
                    machine_type, installation_date, plc_vendor, plc_address, protocol,
                    mqtt_topic, nodered_flow_id, control_mode, floor_x, floor_y, supported_tags, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (branch_id, machine_id) DO UPDATE SET
                    line_id = EXCLUDED.line_id,
                    machine_name_ar = EXCLUDED.machine_name_ar,
                    machine_name_en = EXCLUDED.machine_name_en,
                    manufacturer = EXCLUDED.manufacturer,
                    model = EXCLUDED.model,
                    serial_number = EXCLUDED.serial_number,
                    machine_type = EXCLUDED.machine_type,
                    installation_date = EXCLUDED.installation_date,
                    plc_vendor = EXCLUDED.plc_vendor,
                    plc_address = EXCLUDED.plc_address,
                    protocol = EXCLUDED.protocol,
                    mqtt_topic = EXCLUDED.mqtt_topic,
                    control_mode = 'MONITORING_ONLY',
                    floor_x = EXCLUDED.floor_x,
                    floor_y = EXCLUDED.floor_y,
                    updated_at = NOW()
                RETURNING *
                """,
                (
                    branch_id,
                    prof["machine_id"],
                    branch_id,
                    prof.get("site_id", "s1"),
                    prof.get("line_id", "l1"),
                    prof["machine_name_ar"],
                    prof["machine_name_en"],
                    prof.get("manufacturer", "Unknown"),
                    prof.get("model", "Standard"),
                    prof.get("serial_number", ""),
                    prof.get("machine_type", "Industrial"),
                    prof.get("installation_date", "2026-01-01"),
                    prof.get("plc_vendor", "Standard PLC"),
                    prof.get("plc_address", "Not Configured"),
                    prof.get("protocol", "Modbus TCP Read-Only"),
                    prof.get("mqtt_topic", f"factory/{branch_id}/line/l1/machine/{prof['machine_id']}/telemetry"),
                    prof.get("nodered_flow_id", "tab-real-plc"),
                    "MONITORING_ONLY",
                    int(prof.get("floor_x", 100)),
                    int(prof.get("floor_y", 100)),
                    prof.get("supported_tags", "power_kw,current_a,voltage_v,pf,temp_c,cycle_time_ms,total_count,good_count,reject_count"),
                ),
            ).fetchone()
            return dict(row)

    # ---------------- ASSETS REGISTRY ----------------
    def load_assets(self, *, branch_id: str | None = None) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    "SELECT * FROM assets_registry WHERE branch_id = %s ORDER BY asset_code ASC",
                    (branch_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM assets_registry ORDER BY branch_id ASC, asset_code ASC").fetchall()
            return [dict(r) for r in rows]

    def upsert_asset(self, asset: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> dict[str, Any]:
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO assets_registry (
                    branch_id, asset_code, machine_id, factory_id, site_id, line_id,
                    asset_name_ar, asset_name_en, category, acquisition_date,
                    acquisition_value_egp, warranty_until, lifecycle_stage, criticality, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (branch_id, asset_code) DO UPDATE SET
                    machine_id = EXCLUDED.machine_id,
                    asset_name_ar = EXCLUDED.asset_name_ar,
                    asset_name_en = EXCLUDED.asset_name_en,
                    category = EXCLUDED.category,
                    acquisition_date = EXCLUDED.acquisition_date,
                    acquisition_value_egp = EXCLUDED.acquisition_value_egp,
                    warranty_until = EXCLUDED.warranty_until,
                    lifecycle_stage = EXCLUDED.lifecycle_stage,
                    criticality = EXCLUDED.criticality,
                    updated_at = NOW()
                RETURNING *
                """,
                (
                    branch_id,
                    asset["asset_code"],
                    asset["machine_id"],
                    branch_id,
                    asset.get("site_id", "s1"),
                    asset.get("line_id", "l1"),
                    asset["asset_name_ar"],
                    asset["asset_name_en"],
                    asset.get("category", "Industrial Machinery"),
                    asset.get("acquisition_date", "2026-01-01"),
                    float(asset.get("acquisition_value_egp", 0.0)),
                    asset.get("warranty_until", "2028-01-01"),
                    asset.get("lifecycle_stage", "OPERATIONAL"),
                    asset.get("criticality", "B-HIGH"),
                ),
            ).fetchone()
            return dict(row)

    def delete_asset(self, asset_code: str, *, branch_id: str) -> bool:
        with db_connection(as_dict=False) as conn:
            cur = conn.execute(
                "DELETE FROM assets_registry WHERE branch_id = %s AND asset_code = %s",
                (branch_id, asset_code),
            )
            return cur.rowcount > 0

    # ---------------- ALARM RULES ----------------
    def load_alarm_rules(self, *, branch_id: str | None = None) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    "SELECT * FROM alarm_rules WHERE branch_id = %s ORDER BY rule_id ASC",
                    (branch_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM alarm_rules ORDER BY branch_id ASC, rule_id ASC").fetchall()
            return [dict(r) for r in rows]

    def upsert_alarm_rule(self, rule: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> dict[str, Any]:
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO alarm_rules (
                    branch_id, rule_id, metric_key, operator, threshold, severity,
                    title_ar, title_en, enabled, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (branch_id, rule_id) DO UPDATE SET
                    metric_key = EXCLUDED.metric_key,
                    operator = EXCLUDED.operator,
                    threshold = EXCLUDED.threshold,
                    severity = EXCLUDED.severity,
                    title_ar = EXCLUDED.title_ar,
                    title_en = EXCLUDED.title_en,
                    enabled = EXCLUDED.enabled,
                    updated_at = NOW()
                RETURNING *
                """,
                (
                    branch_id,
                    rule["rule_id"],
                    rule["metric_key"],
                    rule["operator"],
                    float(rule["threshold"]),
                    rule["severity"],
                    rule["title_ar"],
                    rule["title_en"],
                    bool(rule.get("enabled", True)),
                ),
            ).fetchone()
            return dict(row)

    def delete_alarm_rule(self, rule_id: str, *, branch_id: str) -> bool:
        with db_connection(as_dict=False) as conn:
            cur = conn.execute(
                "DELETE FROM alarm_rules WHERE branch_id = %s AND rule_id = %s",
                (branch_id, rule_id),
            )
            return cur.rowcount > 0

    # ---------------- CMMS WORK ORDERS ----------------
    def load_cmms_orders(self, *, branch_id: str | None = None) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, wo_number, machine_id, maintenance_type, priority,
                           title_ar, title_en, assigned_tech, status, trigger_rule,
                           estimated_cost_egp, spare_parts, scheduled_date, branch_id
                    FROM cmms_work_orders
                    WHERE branch_id = %s
                    ORDER BY id DESC
                    """,
                    (branch_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, wo_number, machine_id, maintenance_type, priority,
                           title_ar, title_en, assigned_tech, status, trigger_rule,
                           estimated_cost_egp, spare_parts, scheduled_date, branch_id
                    FROM cmms_work_orders
                    ORDER BY id DESC
                    """
                ).fetchall()
            return [dict(r) for r in rows]

    def get_cmms_order(self, order_id: int, *, branch_id: str | None = None) -> dict[str, Any] | None:
        with db_connection() as conn:
            if branch_id is not None:
                row = conn.execute(
                    """
                    SELECT id, wo_number, machine_id, maintenance_type, priority,
                           title_ar, title_en, assigned_tech, status, trigger_rule,
                           estimated_cost_egp, spare_parts, scheduled_date, branch_id
                    FROM cmms_work_orders
                    WHERE id = %s AND branch_id = %s
                    """,
                    (int(order_id), branch_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT id, wo_number, machine_id, maintenance_type, priority,
                           title_ar, title_en, assigned_tech, status, trigger_rule,
                           estimated_cost_egp, spare_parts, scheduled_date, branch_id
                    FROM cmms_work_orders
                    WHERE id = %s
                    """,
                    (int(order_id),),
                ).fetchone()
            return dict(row) if row else None

    def insert_cmms_order(self, order: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> dict[str, Any]:
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO cmms_work_orders (
                    wo_number, machine_id, maintenance_type, priority, title_ar, title_en,
                    assigned_tech, status, trigger_rule, estimated_cost_egp, spare_parts,
                    scheduled_date, branch_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    order["wo_number"],
                    order["machine_id"],
                    order["maintenance_type"],
                    order["priority"],
                    order["title_ar"],
                    order["title_en"],
                    order["assigned_tech"],
                    order["status"],
                    order["trigger_rule"],
                    float(order["estimated_cost_egp"]),
                    order.get("spare_parts", ""),
                    order["scheduled_date"],
                    branch_id,
                ),
            ).fetchone()
            return {**order, "id": int(row["id"]), "branch_id": branch_id}

    def update_cmms_status(
        self,
        order_id: int,
        new_status: str,
        *,
        branch_id: str | None = None,
    ) -> dict[str, Any] | None:
        with db_connection() as conn:
            if branch_id is not None:
                row = conn.execute(
                    """
                    UPDATE cmms_work_orders
                    SET status = %s
                    WHERE id = %s AND branch_id = %s
                    RETURNING id, wo_number, machine_id, maintenance_type, priority,
                              title_ar, title_en, assigned_tech, status, trigger_rule,
                              estimated_cost_egp, spare_parts, scheduled_date, branch_id
                    """,
                    (new_status.upper(), int(order_id), branch_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    UPDATE cmms_work_orders
                    SET status = %s
                    WHERE id = %s
                    RETURNING id, wo_number, machine_id, maintenance_type, priority,
                              title_ar, title_en, assigned_tech, status, trigger_rule,
                              estimated_cost_egp, spare_parts, scheduled_date, branch_id
                    """,
                    (new_status.upper(), int(order_id)),
                ).fetchone()
            return dict(row) if row else None

    # ---------------- CONTROL COMMAND LOGS ----------------
    def load_control_logs(self, *, branch_id: str | None = None, limit: int = 60) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, ts, machine_id, command_type, target_parameter, requested_value,
                           actor, role, status, interlock_check, branch_id
                    FROM control_command_logs
                    WHERE branch_id = %s
                    ORDER BY ts DESC, id DESC
                    LIMIT %s
                    """,
                    (branch_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, ts, machine_id, command_type, target_parameter, requested_value,
                           actor, role, status, interlock_check, branch_id
                    FROM control_command_logs
                    ORDER BY ts DESC, id DESC
                    LIMIT %s
                    """,
                    (limit,),
                ).fetchall()
            return [
                {**dict(r), "ts": r["ts"].isoformat() if hasattr(r["ts"], "isoformat") else str(r["ts"])}
                for r in rows
            ]

    def insert_control_log(self, entry: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> dict[str, Any]:
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO control_command_logs (
                    ts, machine_id, command_type, target_parameter, requested_value,
                    actor, role, status, interlock_check, branch_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, ts
                """,
                (
                    datetime.now(timezone.utc),
                    entry["machine_id"],
                    entry["command_type"],
                    entry["target_parameter"],
                    entry["requested_value"],
                    entry["actor"],
                    entry["role"],
                    entry["status"],
                    entry["interlock_check"],
                    branch_id,
                ),
            ).fetchone()
            return {
                **entry,
                "id": int(row["id"]),
                "branch_id": branch_id,
                "ts": row["ts"].isoformat() if hasattr(row["ts"], "isoformat") else str(row["ts"]),
            }

    # ---------------- ERP CONNECTIONS & SYNC LOGS ----------------
    def load_erp_connectors(self, *, branch_id: str | None = None) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    "SELECT * FROM erp_connections WHERE branch_id = %s ORDER BY conn_id ASC",
                    (branch_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM erp_connections ORDER BY conn_id ASC").fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["field_mapping"] = json.loads(d.pop("field_mapping_json", "{}") or "{}")
                d["supported_entities"] = ["Production Orders", "Production Results", "Energy Costs", "Maintenance Orders"]
                result.append(d)
            return result

    def get_erp_connector(self, conn_id: str, *, branch_id: str | None = None) -> dict[str, Any] | None:
        with db_connection() as conn:
            if branch_id is not None:
                row = conn.execute(
                    "SELECT * FROM erp_connections WHERE branch_id = %s AND conn_id = %s",
                    (branch_id, conn_id),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM erp_connections WHERE conn_id = %s", (conn_id,)).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["field_mapping"] = json.loads(d.pop("field_mapping_json", "{}") or "{}")
            return d

    def upsert_erp_connector(self, conn_obj: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> None:
        with db_connection(as_dict=False) as conn:
            conn.execute(
                """
                INSERT INTO erp_connections (
                    conn_id, erp_type, display_name, endpoint_url, auth_mode, protocol_type,
                    sync_schedule, enabled, status, field_mapping_json, last_sync_at, last_sync_result, branch_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (branch_id, conn_id) DO UPDATE SET
                    erp_type = EXCLUDED.erp_type,
                    display_name = EXCLUDED.display_name,
                    endpoint_url = EXCLUDED.endpoint_url,
                    auth_mode = EXCLUDED.auth_mode,
                    protocol_type = EXCLUDED.protocol_type,
                    sync_schedule = EXCLUDED.sync_schedule,
                    enabled = EXCLUDED.enabled,
                    status = EXCLUDED.status,
                    field_mapping_json = EXCLUDED.field_mapping_json,
                    last_sync_at = EXCLUDED.last_sync_at,
                    last_sync_result = EXCLUDED.last_sync_result
                """,
                (
                    conn_obj["conn_id"],
                    conn_obj["erp_type"],
                    conn_obj["display_name"],
                    conn_obj["endpoint_url"],
                    conn_obj["auth_mode"],
                    conn_obj.get("protocol_type", "REST API / JSON"),
                    conn_obj.get("sync_schedule", "Every 15 Minutes"),
                    bool(conn_obj.get("enabled", True)),
                    conn_obj.get("status", "STANDBY_READY"),
                    json.dumps(conn_obj.get("field_mapping") or {}),
                    conn_obj.get("last_sync_at", ""),
                    conn_obj.get("last_sync_result", ""),
                    branch_id,
                ),
            )

    def load_erp_sync_logs(self, *, branch_id: str | None = None, limit: int = 60) -> list[dict[str, Any]]:
        with db_connection() as conn:
            if branch_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, ts, conn_id, erp_type, direction, records_count, status, detail, branch_id
                    FROM erp_sync_logs
                    WHERE branch_id = %s
                    ORDER BY ts DESC, id DESC
                    LIMIT %s
                    """,
                    (branch_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, ts, conn_id, erp_type, direction, records_count, status, detail, branch_id
                    FROM erp_sync_logs
                    ORDER BY ts DESC, id DESC
                    LIMIT %s
                    """,
                    (limit,),
                ).fetchall()
            return [
                {**dict(r), "ts": r["ts"].isoformat() if hasattr(r["ts"], "isoformat") else str(r["ts"])}
                for r in rows
            ]

    def insert_erp_sync_log(self, entry: dict[str, Any], *, branch_id: str = LOCAL_BRANCH_ID) -> dict[str, Any]:
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO erp_sync_logs (ts, conn_id, erp_type, direction, records_count, status, detail, branch_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, ts
                """,
                (
                    datetime.now(timezone.utc),
                    entry["conn_id"],
                    entry["erp_type"],
                    entry["direction"],
                    int(entry["records_count"]),
                    entry["status"],
                    entry["detail"],
                    branch_id,
                ),
            ).fetchone()
            return {
                **entry,
                "id": int(row["id"]),
                "branch_id": branch_id,
                "ts": row["ts"].isoformat() if hasattr(row["ts"], "isoformat") else str(row["ts"]),
            }
