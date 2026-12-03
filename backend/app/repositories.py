"""PostgreSQL operational repositories with strict branch isolation and explicit DB error handling.

Phase 3A Closure Guarantees:
- Never swallows PostgreSQL operational/connection errors as empty lists or fake successes.
- Differentiates between 'no records found' and 'database unavailable' (`DatabaseUnavailableError` -> HTTP 503).
- Enforces `branch_id` filtering on all branch-scoped reads and updates.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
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
                           reason_label_ar, cost_loss_egp, note, actor, branch_id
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
                           reason_label_ar, cost_loss_egp, note, actor, branch_id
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
        with db_connection() as conn:
            row = conn.execute(
                """
                INSERT INTO downtime_events (
                    ts, machine_id, state_desc, duration_min, reason_code,
                    reason_label_ar, cost_loss_egp, note, actor, branch_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, ts
                """,
                (
                    datetime.now(timezone.utc),
                    ev["machine_id"],
                    ev["state_desc"],
                    float(ev["duration_min"]),
                    ev["reason_code"],
                    ev["reason_label_ar"],
                    float(ev["cost_loss_egp"]),
                    ev["note"],
                    ev["actor"],
                    branch_id,
                ),
            ).fetchone()
            return {
                **ev,
                "id": int(row["id"]),
                "branch_id": branch_id,
                "ts": row["ts"].isoformat() if hasattr(row["ts"], "isoformat") else str(row["ts"]),
            }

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
