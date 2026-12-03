"""Real Time-Series Industrial OEE & Energy Engine (Phase 3B).

Design Guarantees:
1. Strict time-window filtering [window_start, window_end]: late or out-of-window samples
   never corrupt another shift or period.
2. Exact interval integration with gap detection: gaps > max_gap_sec or DISCONNECTED samples
   are classified as `missing_data_sec`, NEVER treated as RUNNING, production, or quality.
3. Planned vs Unplanned Downtime separation:
   - Planned Production Time = max(Observed Time - Planned Downtime, 0)
   - Availability = Run Time / Planned Production Time
   - Performance = (Ideal Cycle Time * Delta Total Count) / Run Time
   - Quality = Delta Good Count / (Delta Good Count + Delta Reject Count)
   - OEE = Availability * Performance * Quality
4. Counter-reset safe production deltas (handles PLC counter rollovers / shift resets).
5. Real trapezoidal energy integration (kWh) from actual power_kw & dt, with zero fabricated
   3-phase L1/L2/L3 estimates when per-phase meters are not present.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any


def _to_utc(dt: datetime | str) -> datetime:
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _step_delta(prev_val: int, curr_val: int) -> int:
    """Compute positive production counter delta, handling PLC counter resets safely."""
    if curr_val >= prev_val:
        return curr_val - prev_val
    # Counter reset (e.g., shift reset or rollover): count new pulses from 0
    return max(curr_val, 0)


def compute_machine_timeseries_oee_and_energy(
    samples: list[dict[str, Any]],
    *,
    window_start: datetime,
    window_end: datetime,
    ideal_cycle_time_ms: float,
    planned_downtime_sec: float = 0.0,
    unplanned_annotated_sec: float = 0.0,
    max_gap_sec: float = 60.0,
) -> dict[str, Any]:
    """Compute auditable OEE and energy metrics for one machine from ordered PostgreSQL telemetry rows."""
    ws = _to_utc(window_start)
    we = _to_utc(window_end)
    window_span_sec = max((we - ws).total_seconds(), 0.0)

    # Filter strictly to [window_start, window_end] and deduplicate exact timestamps
    seen_ts: set[datetime] = set()
    in_window: list[dict[str, Any]] = []
    for row in samples:
        ts = _to_utc(row["ts"])
        if ts < ws or ts > we:
            continue
        if ts in seen_ts:
            continue
        seen_ts.add(ts)
        in_window.append({**row, "_ts": ts})
    in_window.sort(key=lambda r: r["_ts"])

    if len(in_window) < 2:
        return {
            "availability_pct": None,
            "performance_pct": None,
            "raw_performance_pct": None,
            "quality_pct": None,
            "oee_pct": None,
            "data_reliability": "INSUFFICIENT_DATA",
            "energy": {
                "energy_kwh": None,
                "idle_kwh": None,
                "three_phase_metered": False,
                "voltage_l1_v": None,
                "voltage_l2_v": None,
                "voltage_l3_v": None,
                "current_l1_a": None,
                "current_l2_a": None,
                "current_l3_a": None,
                "voltage_imbalance_pct": None,
                "current_imbalance_pct": None,
                "data_reliability": "INSUFFICIENT_DATA",
            },
            "audit_breakdown": {
                "window_start": ws.isoformat(),
                "window_end": we.isoformat(),
                "window_span_sec": round(window_span_sec, 1),
                "sample_count": len(in_window),
                "observed_time_sec": 0.0,
                "run_time_sec": 0.0,
                "stop_time_sec": 0.0,
                "planned_downtime_sec": round(max(planned_downtime_sec, 0.0), 1),
                "unplanned_stop_time_sec": round(max(unplanned_annotated_sec, 0.0), 1),
                "planned_production_time_sec": 0.0,
                "missing_data_sec": round(window_span_sec, 1),
                "data_coverage_pct": 0.0,
                "ideal_cycle_time_ms": ideal_cycle_time_ms,
                "delta_total_count": 0,
                "delta_good_count": 0,
                "delta_reject_count": 0,
                "formula": "OEE = Availability (Run / PlannedProduction) x Performance ((IdealCycle * DeltaTotal) / Run) x Quality (DeltaGood / (DeltaGood + DeltaReject))",
            },
        }

    run_time_sec = 0.0
    stop_time_sec = 0.0
    missing_data_sec = 0.0
    delta_total = 0
    delta_good = 0
    delta_reject = 0
    energy_kwh = 0.0
    idle_kwh = 0.0

    # Leading/trailing unobserved gaps relative to window boundaries
    lead_gap = (in_window[0]["_ts"] - ws).total_seconds()
    trail_gap = (we - in_window[-1]["_ts"]).total_seconds()
    if lead_gap > max_gap_sec:
        missing_data_sec += lead_gap
    if trail_gap > max_gap_sec:
        missing_data_sec += trail_gap

    for i in range(len(in_window) - 1):
        curr = in_window[i]
        nxt = in_window[i + 1]
        dt = (nxt["_ts"] - curr["_ts"]).total_seconds()
        if dt <= 0:
            continue

        state = str(curr.get("state_desc", "")).upper()
        status = int(curr.get("status", 0))
        if dt > max_gap_sec or state == "DISCONNECTED" or status == -1:
            missing_data_sec += dt
            continue

        if state == "RUNNING":
            run_time_sec += dt
        else:
            stop_time_sec += dt

        # Production counter deltas (only across valid observed intervals)
        delta_total += _step_delta(int(curr.get("total_count", 0)), int(nxt.get("total_count", 0)))
        delta_good += _step_delta(int(curr.get("good_count", 0)), int(nxt.get("good_count", 0)))
        delta_reject += _step_delta(int(curr.get("reject_count", 0)), int(nxt.get("reject_count", 0)))

        # Real trapezoidal energy integration: kW * hours
        p0 = max(float(curr.get("power_kw") or 0.0), 0.0)
        p1 = max(float(nxt.get("power_kw") or 0.0), 0.0)
        step_kwh = ((p0 + p1) / 2.0) * (dt / 3600.0)
        energy_kwh += step_kwh
        if state != "RUNNING" and p0 > 0.5:
            idle_kwh += step_kwh

    # If a direct cumulative energy meter column (`energy_kwh_total`) is populated, prefer real meter delta
    metered_vals = [float(r["energy_kwh_total"]) for r in in_window if r.get("energy_kwh_total") is not None]
    energy_source = "TRAPEZOIDAL_POWER_INTEGRATION"
    if len(metered_vals) >= 2 and metered_vals[-1] >= metered_vals[0]:
        energy_kwh = metered_vals[-1] - metered_vals[0]
        energy_source = "DIRECT_ENERGY_METER_DELTA"

    observed_time_sec = run_time_sec + stop_time_sec
    effective_planned_dt = min(max(planned_downtime_sec, 0.0), observed_time_sec)
    planned_production_time_sec = max(observed_time_sec - effective_planned_dt, 0.0)
    unplanned_stop_sec = max(stop_time_sec - effective_planned_dt, 0.0)

    # Coverage ratio relative to total window span (or observed + missing)
    denom_span = max(window_span_sec, observed_time_sec + missing_data_sec, 1.0)
    coverage_pct = round(min((observed_time_sec / denom_span) * 100.0, 100.0), 1)

    availability: float | None = None
    if planned_production_time_sec > 0:
        availability = min(max(run_time_sec / planned_production_time_sec, 0.0), 1.0)

    performance: float | None = None
    raw_performance: float | None = None
    ideal_cycle_sec = max(ideal_cycle_time_ms / 1000.0, 0.001)
    if run_time_sec > 0:
        if delta_total > 0:
            raw_performance = (ideal_cycle_sec * delta_total) / run_time_sec
            performance = min(max(raw_performance, 0.0), 1.0)
        else:
            raw_performance = 0.0
            performance = 0.0

    quality: float | None = None
    quality_denom = delta_good + delta_reject
    if quality_denom > 0:
        quality = min(max(delta_good / quality_denom, 0.0), 1.0)

    oee: float | None = None
    if availability is not None and performance is not None and quality is not None:
        oee = availability * performance * quality

    if observed_time_sec <= 0 or oee is None:
        reliability = "INSUFFICIENT_DATA"
    elif coverage_pct >= 80.0:
        reliability = "VERIFIED_TIMESERIES"
    else:
        reliability = "PARTIAL_DATA"

    # Honest 3-phase metering check from latest sample (NEVER fabricate L2/L3!)
    latest_row = in_window[-1]
    v1 = latest_row.get("voltage_l1_v")
    v2 = latest_row.get("voltage_l2_v")
    v3 = latest_row.get("voltage_l3_v")
    i1 = latest_row.get("current_l1_a")
    i2 = latest_row.get("current_l2_a")
    i3 = latest_row.get("current_l3_a")
    has_3ph = all(x is not None for x in (v1, v2, v3, i1, i2, i3))

    v_imbalance: float | None = None
    i_imbalance: float | None = None
    if has_3ph:
        v_avg = (float(v1) + float(v2) + float(v3)) / 3.0
        i_avg = (float(i1) + float(i2) + float(i3)) / 3.0
        v_imbalance = round((max(abs(float(v) - v_avg) for v in (v1, v2, v3)) / v_avg) * 100.0, 2) if v_avg > 0 else 0.0
        i_imbalance = round((max(abs(float(a) - i_avg) for a in (i1, i2, i3)) / i_avg) * 100.0, 2) if i_avg > 0 else 0.0

    p_kw_latest = float(latest_row.get("power_kw") or 0.0)
    pf_latest = float(latest_row.get("pf") or 0.0)
    s_kva = round(p_kw_latest / pf_latest, 2) if (p_kw_latest > 0 and pf_latest > 0.05) else None
    q_kvar = round(math.sqrt(max(s_kva * s_kva - p_kw_latest * p_kw_latest, 0.0)), 2) if s_kva is not None else None

    return {
        "availability_pct": round(availability * 100.0, 1) if availability is not None else None,
        "performance_pct": round(performance * 100.0, 1) if performance is not None else None,
        "raw_performance_pct": round(raw_performance * 100.0, 1) if raw_performance is not None else None,
        "quality_pct": round(quality * 100.0, 1) if quality is not None else None,
        "oee_pct": round(oee * 100.0, 1) if oee is not None else None,
        "data_reliability": reliability,
        "energy": {
            "energy_kwh": round(energy_kwh, 3),
            "idle_kwh": round(idle_kwh, 3),
            "energy_source": energy_source,
            "active_power_kw": round(p_kw_latest, 2),
            "apparent_power_kva": s_kva,
            "reactive_power_kvar": q_kvar,
            "power_factor": round(pf_latest, 2) if pf_latest > 0 else None,
            "three_phase_metered": has_3ph,
            "voltage_l1_v": round(float(v1), 1) if has_3ph else None,
            "voltage_l2_v": round(float(v2), 1) if has_3ph else None,
            "voltage_l3_v": round(float(v3), 1) if has_3ph else None,
            "current_l1_a": round(float(i1), 1) if has_3ph else None,
            "current_l2_a": round(float(i2), 1) if has_3ph else None,
            "current_l3_a": round(float(i3), 1) if has_3ph else None,
            "voltage_imbalance_pct": v_imbalance,
            "current_imbalance_pct": i_imbalance,
            "data_reliability": "THREE_PHASE_METERED" if has_3ph else "SINGLE_CHANNEL_ONLY",
        },
        "audit_breakdown": {
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_span_sec": round(window_span_sec, 1),
            "sample_count": len(in_window),
            "observed_time_sec": round(observed_time_sec, 1),
            "run_time_sec": round(run_time_sec, 1),
            "stop_time_sec": round(stop_time_sec, 1),
            "planned_downtime_sec": round(effective_planned_dt, 1),
            "unplanned_stop_time_sec": round(unplanned_stop_sec, 1),
            "planned_production_time_sec": round(planned_production_time_sec, 1),
            "missing_data_sec": round(missing_data_sec, 1),
            "data_coverage_pct": coverage_pct,
            "ideal_cycle_time_ms": ideal_cycle_time_ms,
            "delta_total_count": delta_total,
            "delta_good_count": delta_good,
            "delta_reject_count": delta_reject,
            "formula": "OEE = Availability (Run / PlannedProduction) x Performance ((IdealCycle * DeltaTotal) / Run) x Quality (DeltaGood / (DeltaGood + DeltaReject))",
        },
    }


def aggregate_plant_oee(machine_reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate time-weighted plant OEE across machines with valid observed time."""
    total_planned_prod = 0.0
    total_run = 0.0
    total_stop = 0.0
    total_planned_dt = 0.0
    total_unplanned_dt = 0.0
    total_missing = 0.0
    total_delta_parts = 0
    total_delta_good = 0
    total_delta_reject = 0
    total_ideal_prod_time = 0.0
    total_energy_kwh = 0.0
    total_idle_kwh = 0.0
    total_samples = 0
    valid_machines = 0

    for rep in machine_reports:
        bd = rep["audit_breakdown"]
        nrg = rep["energy"]
        total_samples += int(bd["sample_count"])
        total_missing += float(bd["missing_data_sec"])
        if float(bd["observed_time_sec"]) <= 0:
            continue
        valid_machines += 1
        total_planned_prod += float(bd["planned_production_time_sec"])
        total_run += float(bd["run_time_sec"])
        total_stop += float(bd["stop_time_sec"])
        total_planned_dt += float(bd["planned_downtime_sec"])
        total_unplanned_dt += float(bd["unplanned_stop_time_sec"])
        total_delta_parts += int(bd["delta_total_count"])
        total_delta_good += int(bd["delta_good_count"])
        total_delta_reject += int(bd["delta_reject_count"])
        total_ideal_prod_time += (float(bd["ideal_cycle_time_ms"]) / 1000.0) * int(bd["delta_total_count"])
        if nrg.get("energy_kwh") is not None:
            total_energy_kwh += float(nrg["energy_kwh"])
        if nrg.get("idle_kwh") is not None:
            total_idle_kwh += float(nrg["idle_kwh"])

    avail = min(max(total_run / total_planned_prod, 0.0), 1.0) if total_planned_prod > 0 else None
    perf = min(max(total_ideal_prod_time / total_run, 0.0), 1.0) if total_run > 0 else None
    q_den = total_delta_good + total_delta_reject
    qual = min(max(total_delta_good / q_den, 0.0), 1.0) if q_den > 0 else None
    oee = (avail * perf * qual) if (avail is not None and perf is not None and qual is not None) else None

    if valid_machines == 0 or oee is None:
        reliability = "INSUFFICIENT_DATA"
    elif all(r["data_reliability"] == "VERIFIED_TIMESERIES" for r in machine_reports if float(r["audit_breakdown"]["observed_time_sec"]) > 0):
        reliability = "VERIFIED_TIMESERIES"
    else:
        reliability = "PARTIAL_DATA"

    return {
        "availability_pct": round(avail * 100.0, 1) if avail is not None else None,
        "performance_pct": round(perf * 100.0, 1) if perf is not None else None,
        "quality_pct": round(qual * 100.0, 1) if qual is not None else None,
        "oee_pct": round(oee * 100.0, 1) if oee is not None else None,
        "data_reliability": reliability,
        "machines_with_data": valid_machines,
        "total_energy_kwh": round(total_energy_kwh, 3),
        "total_idle_kwh": round(total_idle_kwh, 3),
        "audit_breakdown": {
            "sample_count": total_samples,
            "planned_production_time_sec": round(total_planned_prod, 1),
            "run_time_sec": round(total_run, 1),
            "stop_time_sec": round(total_stop, 1),
            "planned_downtime_sec": round(total_planned_dt, 1),
            "unplanned_stop_time_sec": round(total_unplanned_dt, 1),
            "missing_data_sec": round(total_missing, 1),
            "delta_total_count": total_delta_parts,
            "delta_good_count": total_delta_good,
            "delta_reject_count": total_delta_reject,
        },
    }
