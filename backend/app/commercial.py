"""Commercial Shop-Floor & Financial Intelligence Engine (MINJ Stack v1.0).

Translates raw industrial telemetry into Egyptian Pounds (EGP) financial KPIs:
- Unplanned Downtime & Micro-Stoppage Financial Loss (EGP)
- Idle Energy Waste (kW drawn while machine is IDLE/FAULT) & Specific Energy Consumption (SEC kWh/1,000 parts)
- Speed Loss (Cycle Time Creep vs Ideal Cycle Time -> Lost Production Units & EGP)
- Active Work Orders (Progress %, Remaining Units, ETA minutes, Dynamics AX Staging rows)
- Automated Industrial Alert Engine & Pareto Downtime Analysis
- Interactive B2B Factory ROI & Payback Period Calculator (per Doc 11 & Doc 12)
"""
from __future__ import annotations

import csv
import io
from collections import deque
from datetime import datetime, timezone
from typing import Any

DEFAULT_WORK_ORDERS: dict[str, dict[str, Any]] = {
    "M-001": {
        "machine_id": "M-001",
        "order_code": "AX-WO-26101",
        "product_name": "عبوات دوائية معقمة HDPE 500ml",
        "machine_title_ar": "ماكينة حقن بلاستيك Arburg 320T",
        "protocol_label": "Modbus TCP (FC03)",
        "target_qty": 7500,
        "ideal_cycle_ms": 4000.0,
        "unit_value_egp": 3.80,
        "downtime_hour_cost_egp": 6500.0,
    },
    "M-002": {
        "machine_id": "M-002",
        "order_code": "AX-WO-26102",
        "product_name": "جركن زيوت صناعية 4 لتر",
        "machine_title_ar": "ماكينة حقن بلاستيك Engel 500T",
        "protocol_label": "Modbus TCP (FC03)",
        "target_qty": 7000,
        "ideal_cycle_ms": 4000.0,
        "unit_value_egp": 5.20,
        "downtime_hour_cost_egp": 7800.0,
    },
    "M-003": {
        "machine_id": "M-003",
        "order_code": "AX-WO-26103",
        "product_name": "زجاجات عصائر PET 1 Liter",
        "machine_title_ar": "خط نفخ عبوات Sidel Blowing",
        "protocol_label": "Siemens S7-1500 (DB100)",
        "target_qty": 8000,
        "ideal_cycle_ms": 4000.0,
        "unit_value_egp": 2.90,
        "downtime_hour_cost_egp": 6200.0,
    },
    "M-004": {
        "machine_id": "M-004",
        "order_code": "AX-WO-26104",
        "product_name": "كرتون تغليف مضلع 12 عبوة",
        "machine_title_ar": "خط تعبئة وتغليف كرتون أوتوماتيك",
        "protocol_label": "Siemens S7-1200 (DB100)",
        "target_qty": 7200,
        "ideal_cycle_ms": 4000.0,
        "unit_value_egp": 4.10,
        "downtime_hour_cost_egp": 8500.0,
    },
    "M-005": {
        "machine_id": "M-005",
        "order_code": "AX-WO-26105",
        "product_name": "أطباق تغليف غذائي PP Thermoform",
        "machine_title_ar": "مكبس تشكيل حراري Illig 70",
        "protocol_label": "Siemens S7-1500 (DB100)",
        "target_qty": 7500,
        "ideal_cycle_ms": 4000.0,
        "unit_value_egp": 3.40,
        "downtime_hour_cost_egp": 7000.0,
    },
}

DOWNTIME_REASON_CATALOG: dict[str, str] = {
    "MOLD_CHANGE": "تغيير وضبط قالب الحقن (Setup / Mold Change)",
    "RAW_MATERIAL_WAIT": "انتظار تغذية خامة البلاستيك (Material Starvation)",
    "HYDRAULIC_PRESSURE": "انخفاض ضغط/حرارة دائرة الهيدروليك",
    "HEATER_THERMOCOUPLE": "عطل حساس حرارة السخانات (Thermocouple Fault)",
    "CONVEYOR_JAM": "انحشار عبوات في سير الخروج والتعبئة",
    "QUALITY_CALIBRATION": "ضبط أبعاد وجودة القطعة مع مهندس الجودة",
    "OPERATOR_BREAK": "توقف راحة / تبديل وردية بدون إيقاف السخانات",
}

INITIAL_DOWNTIME_EVENTS: list[dict[str, Any]] = [
    {
        "id": 1,
        "ts": "2026-11-27T16:15:00+00:00",
        "machine_id": "M-004",
        "state_desc": "FAULT",
        "duration_min": 24.0,
        "reason_code": "CONVEYOR_JAM",
        "reason_label_ar": DOWNTIME_REASON_CATALOG["CONVEYOR_JAM"],
        "cost_loss_egp": 3400.0,
        "note": "انحشار كرتونة في بوابة اللحام الحراري وتم التنظيف",
        "actor": "maint-01",
    },
    {
        "id": 2,
        "ts": "2026-11-27T17:10:00+00:00",
        "machine_id": "M-002",
        "state_desc": "IDLE",
        "duration_min": 18.0,
        "reason_code": "MOLD_CHANGE",
        "reason_label_ar": DOWNTIME_REASON_CATALOG["MOLD_CHANGE"],
        "cost_loss_egp": 2340.0,
        "note": "ضبط خلوص قالب جركن 4 لتر ومعايرة ضغط الحقن",
        "actor": "eng-01",
    },
    {
        "id": 3,
        "ts": "2026-11-27T18:05:00+00:00",
        "machine_id": "M-005",
        "state_desc": "IDLE",
        "duration_min": 20.0,
        "reason_code": "RAW_MATERIAL_WAIT",
        "reason_label_ar": DOWNTIME_REASON_CATALOG["RAW_MATERIAL_WAIT"],
        "cost_loss_egp": 2333.3,
        "note": "تأخر وصول رول خامة PP من المخزن مع بقاء السخانات شغالة",
        "actor": "operator-01",
    },
    {
        "id": 4,
        "ts": "2026-11-27T18:40:00+00:00",
        "machine_id": "M-004",
        "state_desc": "FAULT",
        "duration_min": 12.0,
        "reason_code": "HEATER_THERMOCOUPLE",
        "reason_label_ar": DOWNTIME_REASON_CATALOG["HEATER_THERMOCOUPLE"],
        "cost_loss_egp": 1700.0,
        "note": "توقف دقيق متكرر بسبب تذبذب قراءة حرارة السخان رقم 3",
        "actor": "maint-01",
    },
]


class CommercialStore:
    """Manages work orders, financial accumulators, sparklines, alerts, and downtime Pareto."""

    def __init__(self, repo: Any | None = None) -> None:
        self.repo = repo
        self.electricity_tariff_egp: float = 2.65  # EGP / kWh (industrial medium/high voltage tariff)
        self.shift_name_ar: str = "الوردية الأولى (صباحية 08:00 - 16:00)"
        self.shift_hours_elapsed: float = 6.5
        self.work_orders: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in DEFAULT_WORK_ORDERS.items()
        }
        self.downtime_events: deque[dict[str, Any]] = deque(
            [dict(e) for e in reversed(INITIAL_DOWNTIME_EVENTS)], maxlen=100
        )
        self._next_event_id: int = 5
        self.sparklines_power: dict[str, deque[float]] = {}
        self.sparklines_cycle: dict[str, deque[float]] = {}
        self.machine_state_counts: dict[str, dict[str, int]] = {}
        self.machine_energy_kwh: dict[str, float] = {
            "M-001": 118.4,
            "M-002": 134.8,
            "M-003": 112.0,
            "M-004": 98.5,
            "M-005": 109.2,
        }
        self.machine_idle_kwh: dict[str, float] = {
            "M-001": 2.1,
            "M-002": 9.4,
            "M-003": 1.8,
            "M-004": 14.6,
            "M-005": 19.8,
        }
        self.acknowledged_alerts: set[str] = set()

    def load_from_db(self) -> None:
        """Hydrate persistent work orders, downtime events, and acknowledged alerts from PostgreSQL."""
        if self.repo is None:
            return
        db_wos = self.repo.load_work_orders()
        if db_wos:
            for m_id, wo in db_wos.items():
                self.work_orders[m_id] = wo
        else:
            for wo in self.work_orders.values():
                try:
                    self.repo.upsert_work_order(wo)
                except Exception:
                    pass

        db_dt = self.repo.load_downtime_events(limit=100)
        if db_dt:
            self.downtime_events = deque(db_dt, maxlen=100)
            self._next_event_id = max((int(e["id"]) for e in db_dt), default=4) + 1

        acked = self.repo.get_setting("acknowledged_alerts", [])
        if isinstance(acked, list):
            self.acknowledged_alerts = {str(a) for a in acked}

    def acknowledge_alert(self, alert_id: str, *, actor: str = "system", branch_id: str = "f1") -> None:
        if self.repo is not None:
            existing = self.repo.get_setting("acknowledged_alerts", [], branch_id=branch_id)
            acked = set(existing) if isinstance(existing, list) else set()
            acked.add(alert_id)
            self.repo.set_setting("acknowledged_alerts", sorted(acked), updated_by=actor, branch_id=branch_id)
            if branch_id == "f1":
                self.acknowledged_alerts = acked
            return
        self.acknowledged_alerts.add(alert_id)

    def record_sample(self, item: Any) -> None:
        m_id = item.machine_id
        if m_id not in self.work_orders:
            self.work_orders[m_id] = {
                "machine_id": m_id,
                "order_code": f"AX-WO-{m_id}",
                "product_name": f"منتج خط {item.line_id}",
                "machine_title_ar": f"ماكينة إنتاج {m_id}",
                "protocol_label": "Modbus / S7 Read-Only",
                "target_qty": 7500,
                "ideal_cycle_ms": 4000.0,
                "unit_value_egp": 3.50,
                "downtime_hour_cost_egp": 6500.0,
            }
        if m_id not in self.sparklines_power:
            self.sparklines_power[m_id] = deque(maxlen=18)
            self.sparklines_cycle[m_id] = deque(maxlen=18)
        self.sparklines_power[m_id].append(round(float(item.power_kw), 2))
        self.sparklines_cycle[m_id].append(round(float(item.cycle_time_ms), 0))

        state_key = item.state_desc.upper()
        if m_id not in self.machine_state_counts:
            self.machine_state_counts[m_id] = {"RUNNING": 0, "IDLE": 0, "FAULT": 0, "DISCONNECTED": 0}
        bucket = state_key if state_key in self.machine_state_counts[m_id] else "IDLE"
        self.machine_state_counts[m_id][bucket] += 1

        # Accumulate kWh assuming ~5s per machine poll cycle (5 / 3600 hr)
        delta_kwh = max(float(item.power_kw), 0.0) * (5.0 / 3600.0)
        self.machine_energy_kwh[m_id] = round(self.machine_energy_kwh.get(m_id, 90.0) + delta_kwh, 3)
        if state_key != "RUNNING" and float(item.power_kw) > 0.5:
            self.machine_idle_kwh[m_id] = round(self.machine_idle_kwh.get(m_id, 5.0) + delta_kwh, 3)

    def add_downtime_event(
        self,
        *,
        machine_id: str,
        reason_code: str,
        duration_min: float = 15.0,
        note: str = "",
        actor: str = "operator-01",
        state_desc: str = "FAULT",
        branch_id: str = "f1",
        downtime_type: str = "UNPLANNED",
        work_order_code: str = "",
        event_key: str | None = None,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
    ) -> dict[str, Any]:
        wo = self.work_orders.get(machine_id, DEFAULT_WORK_ORDERS["M-001"])
        hr_cost = float(wo.get("downtime_hour_cost_egp", 6500.0))
        if started_at is not None and ended_at is not None and ended_at > started_at:
            duration_min = round((ended_at - started_at).total_seconds() / 60.0, 2)
        cost_loss = round((max(duration_min, 1.0) / 60.0) * hr_cost, 1)
        label_ar = DOWNTIME_REASON_CATALOG.get(reason_code, reason_code)
        entry = {
            "id": self._next_event_id,
            "ts": ended_at if ended_at is not None else datetime.now(timezone.utc),
            "started_at": started_at,
            "ended_at": ended_at,
            "machine_id": machine_id,
            "state_desc": state_desc,
            "duration_min": round(float(duration_min), 1),
            "reason_code": reason_code,
            "reason_label_ar": label_ar,
            "cost_loss_egp": cost_loss,
            "note": note or "تم التوثيق من شاشة صالة الإنتاج",
            "actor": actor,
            "branch_id": branch_id,
            "downtime_type": str(downtime_type).upper(),
            "work_order_code": work_order_code or wo.get("order_code", ""),
            "event_key": event_key,
        }
        if self.repo is not None:
            # Do NOT swallow DB errors; fail fast with 503 if PostgreSQL is down
            entry = self.repo.insert_downtime_event(entry, branch_id=branch_id)
        self._next_event_id = max(self._next_event_id + 1, int(entry["id"]) + 1)
        if not entry.get("deduplicated"):
            self.downtime_events.appendleft(entry)
        return entry

    def update_work_order(
        self,
        machine_id: str,
        *,
        order_code: str,
        product_name: str,
        target_qty: int,
        ideal_cycle_ms: float,
        unit_value_egp: float,
        downtime_hour_cost_egp: float,
        branch_id: str = "f1",
    ) -> dict[str, Any]:
        db_existing = self.repo.get_work_order(machine_id, branch_id=branch_id) if self.repo is not None else None
        existing = dict(db_existing or self.work_orders.get(machine_id, DEFAULT_WORK_ORDERS["M-001"]))
        existing.update({
            "machine_id": machine_id,
            "order_code": order_code,
            "product_name": product_name,
            "target_qty": max(int(target_qty), 100),
            "ideal_cycle_ms": max(float(ideal_cycle_ms), 500.0),
            "unit_value_egp": max(float(unit_value_egp), 0.1),
            "downtime_hour_cost_egp": max(float(downtime_hour_cost_egp), 100.0),
            "branch_id": branch_id,
        })
        if self.repo is not None:
            # Composite PK (branch_id, machine_id) ensures branch_id is never altered or hijacked
            self.repo.upsert_work_order(existing, branch_id=branch_id)
        if branch_id == "f1":
            self.work_orders[machine_id] = existing
        return existing

    def build_commercial_snapshot(
        self,
        latest_machines: list[Any],
        oee_summary: dict[str, Any],
        *,
        branch_id: str | None = None,
        timeseries_reports: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        enriched_machines: list[dict[str, Any]] = []
        active_alerts: list[dict[str, Any]] = []

        if self.repo is not None:
            branch_wos = self.repo.load_work_orders(branch_id=branch_id)
            branch_dt = self.repo.load_downtime_events(branch_id=branch_id, limit=100)
            acked_raw = self.repo.get_setting("acknowledged_alerts", [], branch_id=(branch_id or "f1"))
            acked_set = set(acked_raw) if isinstance(acked_raw, list) else set()
        else:
            branch_wos = self.work_orders
            branch_dt = list(self.downtime_events)
            acked_set = self.acknowledged_alerts

        total_energy_kwh = 0.0
        total_idle_kwh = 0.0
        total_scrap_loss_egp = 0.0
        total_speed_loss_parts = 0
        total_speed_loss_egp = 0.0
        total_target_qty = 0
        total_good_qty = 0

        for item in sorted(latest_machines, key=lambda x: x.machine_id):
            m_id = item.machine_id
            wo = branch_wos.get(m_id, DEFAULT_WORK_ORDERS.get(m_id, DEFAULT_WORK_ORDERS["M-001"]))
            ideal_ms = float(wo["ideal_cycle_ms"])
            target_qty = int(wo["target_qty"])
            unit_val = float(wo["unit_value_egp"])
            hr_cost = float(wo["downtime_hour_cost_egp"])

            actual_ms = float(item.cycle_time_ms)
            state_upper = item.state_desc.upper()

            # Speed loss calculation (when machine is running slower than ideal cycle time)
            if state_upper == "RUNNING" and actual_ms > ideal_ms:
                slowdown_pct = round(((actual_ms - ideal_ms) / ideal_ms) * 100.0, 1)
                lost_parts = int(round(item.total_count * ((actual_ms - ideal_ms) / actual_ms)))
            else:
                slowdown_pct = 0.0
                lost_parts = 0

            speed_loss_egp = round(lost_parts * unit_val, 1)
            scrap_loss_egp = round(int(item.reject_count) * unit_val, 1)

            ts_rep = (timeseries_reports or {}).get(m_id)
            ts_energy = ts_rep["energy"] if ts_rep else {}
            if ts_rep and ts_energy.get("energy_kwh") is not None:
                energy_kwh: float | None = round(float(ts_energy["energy_kwh"]), 2)
                idle_kwh: float | None = round(float(ts_energy.get("idle_kwh") or 0.0), 2)
                energy_cost_egp: float | None = round(energy_kwh * self.electricity_tariff_egp, 1)
                idle_waste_egp: float | None = round(idle_kwh * self.electricity_tariff_egp, 1)
                energy_reliability = str(ts_energy.get("energy_reliability") or "VERIFIED_DERIVED")
                energy_provenance = str(ts_energy.get("data_provenance") or "DERIVED")
            else:
                energy_kwh = None
                idle_kwh = None
                energy_cost_egp = None
                idle_waste_egp = None
                energy_reliability = "INSUFFICIENT_DATA"
                energy_provenance = "INSUFFICIENT_DATA"
            delta_good_win = int(ts_rep["audit_breakdown"]["delta_good_count"]) if ts_rep else 0
            sec_per_1000 = round((energy_kwh / delta_good_win) * 1000.0, 2) if (energy_kwh is not None and delta_good_win > 0) else None

            completion_pct = round(min((item.good_count / max(target_qty, 1)) * 100.0, 100.0), 1)
            remaining_qty = max(target_qty - int(item.good_count), 0)
            eff_cycle_s = (actual_ms / 1000.0) if actual_ms > 0 else (ideal_ms / 1000.0)
            eta_minutes = int(round((remaining_qty * eff_cycle_s) / 60.0))

            # Per-machine OEE from real PostgreSQL time-series (NULL if insufficient data)
            if ts_rep and ts_rep.get("oee_pct") is not None:
                m_oee = ts_rep["oee_pct"]
                m_perf = ts_rep["performance_pct"]
                m_qual = ts_rep["quality_pct"]
                m_avail = ts_rep["availability_pct"]
                m_oee_reliability = ts_rep["data_reliability"]
            else:
                m_oee = None
                m_perf = ts_rep["performance_pct"] if ts_rep else None
                m_qual = ts_rep["quality_pct"] if ts_rep else None
                m_avail = ts_rep["availability_pct"] if ts_rep else None
                m_oee_reliability = "INSUFFICIENT_DATA"

            spark_p = list(self.sparklines_power.get(m_id, [item.power_kw]))
            spark_c = list(self.sparklines_cycle.get(m_id, [item.cycle_time_ms]))

            enriched_machines.append({
                **item.model_dump(mode="json"),
                "machine_title_ar": wo["machine_title_ar"],
                "protocol_label": wo["protocol_label"],
                "order_code": wo["order_code"],
                "product_name": wo["product_name"],
                "target_qty": target_qty,
                "completion_pct": completion_pct,
                "remaining_qty": remaining_qty,
                "eta_minutes": eta_minutes,
                "ideal_cycle_ms": ideal_ms,
                "slowdown_pct": slowdown_pct,
                "lost_parts_speed": lost_parts,
                "speed_loss_egp": speed_loss_egp,
                "scrap_loss_egp": scrap_loss_egp,
                "unit_value_egp": unit_val,
                "downtime_hour_cost_egp": hr_cost,
                "energy_kwh": energy_kwh,
                "energy_cost_egp": energy_cost_egp,
                "energy_reliability": energy_reliability,
                "energy_provenance": energy_provenance,
                "idle_kwh": idle_kwh,
                "idle_waste_egp": idle_waste_egp,
                "sec_kwh_per_1000": sec_per_1000,
                "machine_oee_pct": m_oee,
                "machine_avail_pct": m_avail,
                "machine_perf_pct": m_perf,
                "machine_qual_pct": m_qual,
                "oee_reliability": m_oee_reliability,
                "data_provenance": ts_rep.get("data_provenance", "INSUFFICIENT_DATA") if ts_rep else "INSUFFICIENT_DATA",
                "oee_breakdown": ts_rep["audit_breakdown"] if ts_rep else None,
                "timeseries_energy": ts_energy,
                "sparkline_power": spark_p,
                "sparkline_cycle": spark_c,
            })

            if energy_kwh is not None:
                total_energy_kwh += energy_kwh
            if idle_kwh is not None:
                total_idle_kwh += idle_kwh
            total_scrap_loss_egp += scrap_loss_egp
            total_speed_loss_parts += lost_parts
            total_speed_loss_egp += speed_loss_egp
            total_target_qty += target_qty
            total_good_qty += int(item.good_count)

            # Live Alert Rules
            if state_upper == "FAULT":
                alert_id = f"ALT-{m_id}-FAULT"
                active_alerts.append({
                    "alert_id": alert_id,
                    "machine_id": m_id,
                    "machine_title_ar": wo["machine_title_ar"],
                    "severity": "CRITICAL",
                    "category": "UNPLANNED_FAULT",
                    "title_ar": f"توقف عطل طارئ على {m_id} ({wo['machine_title_ar']})",
                    "detail_ar": f"الماكينة متوقفة عن الإنتاج؛ تكلفة ساعة التوقف المباشرة {hr_cost:,.0f} ج.م/ساعة.",
                    "impact_egp_hr": hr_cost,
                    "acknowledged": alert_id in acked_set,
                })
            elif state_upper == "DISCONNECTED" or item.status == -1:
                alert_id = f"ALT-{m_id}-DISC"
                active_alerts.append({
                    "alert_id": alert_id,
                    "machine_id": m_id,
                    "machine_title_ar": wo["machine_title_ar"],
                    "severity": "CRITICAL",
                    "category": "PLC_DISCONNECTED",
                    "title_ar": f"انقطاع اتصال البوابة/الـ PLC للماكينة {m_id}",
                    "detail_ar": "لم تصل قراءات منذ أكثر من 15 ثانية (Watchdog / LWT). البيانات محفوظة في طابور Store-and-Forward.",
                    "impact_egp_hr": hr_cost,
                    "acknowledged": alert_id in acked_set,
                })
            elif state_upper == "IDLE" and float(item.power_kw) >= 2.5:
                alert_id = f"ALT-{m_id}-IDLE-PWR"
                idle_hr_egp = round(float(item.power_kw) * self.electricity_tariff_egp, 1)
                active_alerts.append({
                    "alert_id": alert_id,
                    "machine_id": m_id,
                    "machine_title_ar": wo["machine_title_ar"],
                    "severity": "WARNING",
                    "category": "IDLE_ENERGY_WASTE",
                    "title_ar": f"هدر طاقة خمول على {m_id} بدون إنتاج ({item.power_kw:.1f} kW)",
                    "detail_ar": f"الماكينة في وضع خمول (IDLE) ولكن السخانات/المحركات تسحب {item.power_kw:.1f} كيلوواط بتكلفة مهدرة.",
                    "impact_egp_hr": round(hr_cost * 0.5 + idle_hr_egp, 1),
                    "acknowledged": alert_id in acked_set,
                })

            if float(item.temp_c) >= 63.0:
                alert_id = f"ALT-{m_id}-TEMP"
                active_alerts.append({
                    "alert_id": alert_id,
                    "machine_id": m_id,
                    "machine_title_ar": wo["machine_title_ar"],
                    "severity": "WARNING",
                    "category": "HIGH_TEMPERATURE",
                    "title_ar": f"ارتفاع حرارة {m_id} إلى {item.temp_c:.1f}°C",
                    "detail_ar": "تجاوز حد التحذير الحراري (63.0°C)؛ يُنصح بفحص دورة تبريد القالب/الزيت لمنع تلف الخامة.",
                    "impact_egp_hr": round(hr_cost * 0.25, 1),
                    "acknowledged": alert_id in acked_set,
                })

            if slowdown_pct >= 10.0:
                alert_id = f"ALT-{m_id}-SLOW"
                active_alerts.append({
                    "alert_id": alert_id,
                    "machine_id": m_id,
                    "machine_title_ar": wo["machine_title_ar"],
                    "severity": "WARNING",
                    "category": "CYCLE_SLOWDOWN",
                    "title_ar": f"تباطؤ زمن الدورة على {m_id} بنسبة +{slowdown_pct}%",
                    "detail_ar": f"الزمن الفعلي {actual_ms:.0f}ms مقابل القياسي {ideal_ms:.0f}ms — تسبب في ضياع ~{lost_parts} قطعة بالوردية.",
                    "impact_egp_hr": round((3600.0 / (ideal_ms / 1000.0) - 3600.0 / (actual_ms / 1000.0)) * unit_val, 1),
                    "acknowledged": alert_id in acked_set,
                })

        # Downtime Pareto aggregation
        pareto_map: dict[str, dict[str, Any]] = {}
        total_downtime_min = 0.0
        total_downtime_loss_egp = 0.0
        for ev in branch_dt:
            code = ev["reason_code"]
            if code not in pareto_map:
                pareto_map[code] = {
                    "reason_code": code,
                    "reason_label_ar": ev["reason_label_ar"],
                    "occurrences": 0,
                    "total_minutes": 0.0,
                    "total_cost_egp": 0.0,
                }
            pareto_map[code]["occurrences"] += 1
            pareto_map[code]["total_minutes"] = round(pareto_map[code]["total_minutes"] + float(ev["duration_min"]), 1)
            pareto_map[code]["total_cost_egp"] = round(pareto_map[code]["total_cost_egp"] + float(ev["cost_loss_egp"]), 1)
            total_downtime_min += float(ev["duration_min"])
            total_downtime_loss_egp += float(ev["cost_loss_egp"])

        pareto_list = sorted(pareto_map.values(), key=lambda x: x["total_cost_egp"], reverse=True)
        for p in pareto_list:
            p["share_pct"] = round((p["total_cost_egp"] / max(total_downtime_loss_egp, 1.0)) * 100.0, 1)

        total_energy_cost_egp = round(total_energy_kwh * self.electricity_tariff_egp, 1)
        total_idle_waste_egp = round(total_idle_kwh * self.electricity_tariff_egp, 1)
        total_shift_loss_egp = round(total_downtime_loss_egp + total_idle_waste_egp + total_scrap_loss_egp + total_speed_loss_egp, 1)
        overall_order_completion_pct = round(min((total_good_qty / max(total_target_qty, 1)) * 100.0, 100.0), 1)
        plant_sec_kwh_per_1000 = round((total_energy_kwh / max(total_good_qty, 1)) * 1000.0, 2)

        return {
            "shift_info": {
                "shift_name_ar": self.shift_name_ar,
                "shift_hours_elapsed": self.shift_hours_elapsed,
                "electricity_tariff_egp": self.electricity_tariff_egp,
            },
            "financial_kpis": {
                "total_shift_loss_egp": total_shift_loss_egp,
                "downtime_loss_egp": round(total_downtime_loss_egp, 1),
                "downtime_minutes": round(total_downtime_min, 1),
                "idle_energy_kwh": round(total_idle_kwh, 1),
                "idle_energy_waste_egp": total_idle_waste_egp,
                "total_energy_kwh": round(total_energy_kwh, 1),
                "total_energy_cost_egp": total_energy_cost_egp,
                "plant_sec_kwh_per_1000": plant_sec_kwh_per_1000,
                "scrap_loss_egp": round(total_scrap_loss_egp, 1),
                "speed_loss_parts": total_speed_loss_parts,
                "speed_loss_egp": round(total_speed_loss_egp, 1),
                "overall_order_completion_pct": overall_order_completion_pct,
                "total_target_qty": total_target_qty,
                "total_good_qty": total_good_qty,
            },
            "oee": oee_summary,
            "machines": enriched_machines,
            "alerts": active_alerts,
            "downtime_pareto": pareto_list,
            "downtime_events": branch_dt[:15],
            "reason_catalog": [
                {"code": k, "label_ar": v} for k, v in DOWNTIME_REASON_CATALOG.items()
            ],
        }

    def generate_shift_csv(
        self,
        latest_machines: list[Any],
        oee_summary: dict[str, Any],
        *,
        branch_id: str | None = None,
    ) -> str:
        snap = self.build_commercial_snapshot(latest_machines, oee_summary, branch_id=branch_id)
        output = io.StringIO()
        # UTF-8 BOM so Microsoft Excel on Windows opens Arabic text cleanly
        output.write("\ufeff")
        writer = csv.writer(output)
        writer.writerow([
            "كود الماكينة (Machine ID)",
            "اسم الماكينة",
            "كود أمر الشغل (AX Work Order)",
            "المنتج",
            "الحالة الحالية",
            "الكمية المستهدفة",
            "الإنتاج الجيد (Good Qty)",
            "المرفوضات (Scrap Qty)",
            "نسبة إنجاز الطلبية (%)",
            "زمن الدورة الفعلي (ms)",
            "زمن الدورة القياسي (ms)",
            "القطع الضائعة لبطء الدورة",
            "استهلاك الكهرباء (kWh)",
            "كهرباء الخمول المهدرة (kWh)",
            "تكلفة الكهرباء (ج.م)",
            "خسارة المرفوضات (ج.م)",
            "OEE الماكينة (%)",
        ])
        for m in snap["machines"]:
            writer.writerow([
                m["machine_id"],
                m["machine_title_ar"],
                m["order_code"],
                m["product_name"],
                m["state_desc"],
                m["target_qty"],
                m["good_count"],
                m["reject_count"],
                m["completion_pct"],
                m["cycle_time_ms"],
                m["ideal_cycle_ms"],
                m["lost_parts_speed"],
                m["energy_kwh"],
                m["idle_kwh"],
                m["energy_cost_egp"],
                m["scrap_loss_egp"],
                m["machine_oee_pct"],
            ])
        return output.getvalue()


def calculate_factory_roi(
    *,
    machines_count: int = 10,
    unplanned_downtime_hours_month: float = 35.0,
    downtime_hour_cost_egp: float = 6500.0,
    idle_power_kw: float = 30.0,
    idle_hours_month: float = 40.0,
    electricity_tariff_egp: float = 2.65,
    engineers_count: int = 3,
    engineer_monthly_salary_egp: float = 10000.0,
) -> dict[str, Any]:
    """Calculate B2B Customer ROI and Payback Period in EGP (per Doc 11 & Doc 12)."""
    # 1. Downtime reduction savings (conservative 15% reduction)
    hours_saved_month = round(unplanned_downtime_hours_month * 0.15, 2)
    s_downtime_egp = round(hours_saved_month * downtime_hour_cost_egp, 0)

    # 2. Idle power reduction savings (50% reduction in idle heater/motor waste)
    kwh_saved_month = round(idle_power_kw * idle_hours_month * 0.50, 1)
    s_energy_egp = round(kwh_saved_month * electricity_tariff_egp, 0)

    # 3. Administrative & paper reporting savings (1.5 hr/day * 26 days per engineer)
    hourly_eng_egp = engineer_monthly_salary_egp / 200.0
    s_admin_egp = round(engineers_count * hourly_eng_egp * 1.5 * 26.0, 0)

    total_monthly_savings_egp = round(s_downtime_egp + s_energy_egp + s_admin_egp, 0)
    total_annual_savings_egp = round(total_monthly_savings_egp * 12.0, 0)

    # Tier package recommendation (per Doc 11)
    if machines_count <= 3:
        tier_name = "باقة خط الإنتاج الفردي (Starter - حتى 3 ماكينات)"
        setup_cost_egp = 45000.0
        annual_sub_egp = 36000.0
    elif machines_count <= 10:
        tier_name = "باقة المصنع الصغير والمتوسط (Standard - حتى 10 ماكينات)"
        setup_cost_egp = 95000.0
        annual_sub_egp = 78000.0
    else:
        tier_name = "باقة المصنع المتكامل (Professional - حتى 25 ماكينة)"
        setup_cost_egp = 185000.0
        annual_sub_egp = 150000.0

    first_year_investment_egp = setup_cost_egp + annual_sub_egp
    payback_months = round(first_year_investment_egp / max(total_monthly_savings_egp, 1.0), 2)
    net_first_year_profit_egp = round(total_annual_savings_egp - first_year_investment_egp, 0)
    three_year_net_benefit_egp = round(
        (total_annual_savings_egp * 3.0) - (setup_cost_egp + annual_sub_egp * 3.0), 0
    )

    return {
        "inputs": {
            "machines_count": machines_count,
            "unplanned_downtime_hours_month": unplanned_downtime_hours_month,
            "downtime_hour_cost_egp": downtime_hour_cost_egp,
            "idle_power_kw": idle_power_kw,
            "idle_hours_month": idle_hours_month,
            "electricity_tariff_egp": electricity_tariff_egp,
            "engineers_count": engineers_count,
            "engineer_monthly_salary_egp": engineer_monthly_salary_egp,
        },
        "savings_breakdown_monthly_egp": {
            "downtime_reduction_egp": s_downtime_egp,
            "downtime_hours_recovered": hours_saved_month,
            "idle_energy_savings_egp": s_energy_egp,
            "idle_kwh_saved": kwh_saved_month,
            "admin_reporting_savings_egp": s_admin_egp,
            "total_monthly_savings_egp": total_monthly_savings_egp,
            "total_annual_savings_egp": total_annual_savings_egp,
        },
        "recommended_package": {
            "tier_name": tier_name,
            "one_time_setup_egp": setup_cost_egp,
            "annual_subscription_egp": annual_sub_egp,
            "first_year_total_egp": first_year_investment_egp,
        },
        "roi_metrics": {
            "payback_period_months": payback_months,
            "net_first_year_benefit_egp": net_first_year_profit_egp,
            "three_year_net_benefit_egp": three_year_net_benefit_egp,
            "first_year_roi_pct": round((net_first_year_profit_egp / first_year_investment_egp) * 100.0, 1),
        },
    }
