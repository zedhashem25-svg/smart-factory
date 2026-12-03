"""Real Time-Series Industrial OEE, Energy & Shift Engine (Phase 3B Closure).

Design Guarantees:
1. Exact Half-Open Interval Algebra over [window_start, window_end]:
   - Every second of the report window is partitioned into mutually exclusive buckets:
     run_time_sec + unplanned_stop_time_sec + planned_downtime_sec + missing_data_sec + edge_margin_sec == window_span_sec.
   - Overlapping planned or unplanned downtime events are union-merged before intersection,
     so NO second is ever double-counted.
   - Downtime events partially overlapping [window_start, window_end] are clipped strictly
     to the report window.
   - Planned downtime NEVER subtracts from observed RUNNING time and NEVER inflates Availability.
   - Telemetry gaps (> max_gap_sec or DISCONNECTED) NEVER become RUNNING or confirmed downtime
     without an explicit recorded downtime event; unannotated gaps remain `missing_data_sec`.
2. Safe Energy Accounting (Direct Cumulative Meter + Trapezoidal Power Integration):
   - Validates finiteness and non-negativity of all meter and power readings.
   - Distinguishes plausible meter resets to ~0 (adds post-reset consumption) from illogical
     backward jumps (flags meter anomaly and refuses to emit misleading kWh).
   - Never subtracts readings across different `data_source` labels or telemetry gaps.
   - Returns `None` + `INSUFFICIENT_DATA` whenever coverage or valid intervals are insufficient.
3. Timezone-Aware Shift Windows:
   - Resolves per-branch local shift schedules (including overnight shifts crossing midnight)
     accurately into UTC via IANA `ZoneInfo`.
   - Applies shift planned breaks proportionally when a custom window partially overlaps a shift,
     without double-counting explicit planned downtime events.
4. Honest Data Provenance:
   - Explicitly classifies results into MEASURED, DERIVED, SIMULATOR, STALE, INSUFFICIENT_DATA,
     and NOT_METERED (for absent 3-phase L1/L2/L3 meters).
"""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

Interval = tuple[float, float]

SIMULATOR_SOURCES = {"simulator", "nodered-sim", "sim", "demo", "mock", "lab-sim"}
MEASURED_SOURCES = {"plc", "opcua", "modbus", "s7", "meter", "direct_meter", "mqtt_plc"}


def _to_utc(dt: datetime | str) -> datetime:
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_local_time(val: str | time) -> time:
    if isinstance(val, time):
        return val
    parts = [int(p) for p in str(val).strip().split(":")]
    if len(parts) == 2:
        return time(parts[0], parts[1], 0)
    return time(parts[0], parts[1], parts[2])


def resolve_shift_window(
    shift: dict[str, Any],
    shift_date: date,
    timezone_name: str = "UTC",
) -> dict[str, Any]:
    """Resolve a branch-local shift definition on `shift_date` into an exact UTC [start, end] window.

    Handles:
    - Normal daytime shifts (e.g. 08:00 -> 16:00)
    - Shifts ending at midnight (e.g. 16:00 -> 00:00)
    - Overnight shifts crossing midnight (e.g. 22:00 -> 06:00 next local day)
    - Local branch IANA timezone & DST conversions to UTC
    """
    try:
        tz = ZoneInfo(timezone_name or "UTC")
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("UTC")
        timezone_name = "UTC"

    start_t = _parse_local_time(shift["start_time_local"])
    end_t = _parse_local_time(shift["end_time_local"])

    start_local = datetime.combine(shift_date, start_t, tzinfo=tz)
    crosses_midnight = end_t <= start_t
    end_date = shift_date + timedelta(days=1) if crosses_midnight else shift_date
    end_local = datetime.combine(end_date, end_t, tzinfo=tz)

    start_utc = start_local.astimezone(timezone.utc)
    end_utc = end_local.astimezone(timezone.utc)
    shift_span_sec = max((end_utc - start_utc).total_seconds(), 0.0)
    planned_break_sec = max(float(shift.get("planned_break_min") or 0.0) * 60.0, 0.0)
    planned_break_sec = min(planned_break_sec, shift_span_sec)

    return {
        "shift_code": str(shift.get("shift_code", "")),
        "name_ar": str(shift.get("name_ar", "")),
        "name_en": str(shift.get("name_en", "")),
        "timezone_name": timezone_name,
        "shift_date": shift_date.isoformat(),
        "crosses_midnight": crosses_midnight,
        "window_start_local": start_local.isoformat(),
        "window_end_local": end_local.isoformat(),
        "window_start_utc": start_utc,
        "window_end_utc": end_utc,
        "shift_span_sec": round(shift_span_sec, 1),
        "planned_break_sec": round(planned_break_sec, 1),
    }


def compute_shift_break_overlap_sec(
    shift_window: dict[str, Any],
    window_start: datetime,
    window_end: datetime,
) -> float:
    """Compute effective planned break seconds for a report window that may partially overlap a shift."""
    ws = _to_utc(window_start)
    we = _to_utc(window_end)
    s_start = _to_utc(shift_window["window_start_utc"])
    s_end = _to_utc(shift_window["window_end_utc"])
    shift_span = (s_end - s_start).total_seconds()
    if shift_span <= 0:
        return 0.0
    ov_start = max(ws, s_start)
    ov_end = min(we, s_end)
    overlap_sec = max((ov_end - ov_start).total_seconds(), 0.0)
    if overlap_sec <= 0:
        return 0.0
    planned_break = max(float(shift_window.get("planned_break_sec") or 0.0), 0.0)
    return min(planned_break * (overlap_sec / shift_span), overlap_sec)


# ---------------- HALF-OPEN INTERVAL ALGEBRA ----------------
def _merge_intervals(intervals: list[Interval]) -> list[Interval]:
    valid = [(s, e) for s, e in intervals if e > s]
    if not valid:
        return []
    valid.sort(key=lambda x: (x[0], x[1]))
    merged: list[Interval] = [valid[0]]
    for s, e in valid[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _clip_intervals(intervals: list[Interval], lo: float, hi: float) -> list[Interval]:
    clipped = [(max(s, lo), min(e, hi)) for s, e in intervals if e > lo and s < hi]
    return _merge_intervals(clipped)


def _intersect_intervals(a: list[Interval], b: list[Interval]) -> list[Interval]:
    a_m = _merge_intervals(a)
    b_m = _merge_intervals(b)
    out: list[Interval] = []
    i = j = 0
    while i < len(a_m) and j < len(b_m):
        s = max(a_m[i][0], b_m[j][0])
        e = min(a_m[i][1], b_m[j][1])
        if e > s:
            out.append((s, e))
        if a_m[i][1] < b_m[j][1]:
            i += 1
        else:
            j += 1
    return out


def _subtract_intervals(base: list[Interval], cut: list[Interval]) -> list[Interval]:
    base_m = _merge_intervals(base)
    cut_m = _merge_intervals(cut)
    if not base_m or not cut_m:
        return base_m
    out: list[Interval] = []
    j = 0
    for bs, be in base_m:
        cur = bs
        while j < len(cut_m) and cut_m[j][1] <= bs:
            j += 1
        k = j
        while k < len(cut_m) and cut_m[k][0] < be:
            cs, ce = cut_m[k]
            if cs > cur:
                out.append((cur, min(cs, be)))
            cur = max(cur, ce)
            if cur >= be:
                break
            k += 1
        if cur < be:
            out.append((cur, be))
    return out


def _intervals_duration(intervals: list[Interval]) -> float:
    return sum(max(e - s, 0.0) for s, e in _merge_intervals(intervals))


def _step_delta(prev_val: int, curr_val: int) -> int:
    """Compute positive production counter delta, handling PLC counter resets safely."""
    if curr_val >= prev_val:
        return curr_val - prev_val
    return max(curr_val, 0)


def _is_valid_non_negative(val: Any) -> bool:
    if val is None:
        return False
    try:
        f = float(val)
    except (TypeError, ValueError):
        return False
    return math.isfinite(f) and f >= 0.0


def _classify_provenance(
    sources: set[str],
    *,
    is_insufficient: bool,
    is_stale: bool,
    is_derived: bool = False,
) -> str:
    if is_insufficient:
        return "INSUFFICIENT_DATA"
    norm = {s.strip().lower() for s in sources if s}
    if norm and norm.issubset(SIMULATOR_SOURCES):
        return "SIMULATOR"
    if is_stale:
        return "STALE"
    if norm and any(s in SIMULATOR_SOURCES for s in norm):
        return "SIMULATOR"
    if is_derived:
        return "DERIVED"
    if norm and norm.issubset(MEASURED_SOURCES):
        return "MEASURED"
    return "DERIVED"


def _normalize_downtime_events(
    events: list[dict[str, Any]] | None,
    ws_ts: float,
    we_ts: float,
) -> tuple[list[Interval], list[Interval]]:
    """Convert raw downtime event dicts (with started_at/ended_at or ts+duration_min) into merged clipped intervals."""
    planned: list[Interval] = []
    unplanned: list[Interval] = []
    if not events:
        return planned, unplanned

    for ev in events:
        if ev.get("started_at") is not None and ev.get("ended_at") is not None:
            s_dt = _to_utc(ev["started_at"])
            e_dt = _to_utc(ev["ended_at"])
        else:
            ts_val = ev.get("ts")
            if ts_val is None:
                continue
            e_dt = _to_utc(ts_val)
            dur_min = max(float(ev.get("duration_min") or 0.0), 0.0)
            s_dt = e_dt - timedelta(minutes=dur_min)
        s_f = s_dt.timestamp()
        e_f = e_dt.timestamp()
        if e_f <= s_f:
            continue
        dt_type = str(ev.get("downtime_type", "UNPLANNED")).upper()
        if dt_type == "PLANNED":
            planned.append((s_f, e_f))
        else:
            unplanned.append((s_f, e_f))

    return _clip_intervals(planned, ws_ts, we_ts), _clip_intervals(unplanned, ws_ts, we_ts)


def _compute_safe_energy(
    in_window: list[dict[str, Any]],
    *,
    max_gap_sec: float,
    coverage_pct: float,
    min_energy_coverage_pct: float = 20.0,
    max_plausible_kw: float = 2000.0,
) -> dict[str, Any]:
    """Compute honest energy consumption (kWh) from cumulative meter or trapezoidal power integration.

    Safely handles:
    - Meter resets to 0 (adds post-reset delta instead of dropping or going negative)
    - Illogical backward meter jumps (rejects corrupted meter series)
    - Negative / NaN / Inf readings
    - Communication gaps (> max_gap_sec) and DISCONNECTED samples
    - Data source mismatches mid-window
    - Insufficient samples or coverage (returns None + INSUFFICIENT_DATA)
    """
    trapezoid_kwh = 0.0
    idle_kwh = 0.0
    valid_power_intervals = 0
    invalid_power_samples = 0
    power_gap_intervals = 0
    source_mismatch_intervals = 0

    for i in range(len(in_window) - 1):
        curr = in_window[i]
        nxt = in_window[i + 1]
        dt = (nxt["_ts"] - curr["_ts"]).total_seconds()
        if dt <= 0:
            continue
        state = str(curr.get("state_desc", "")).upper()
        status = int(curr.get("status", 0))
        if dt > max_gap_sec or state == "DISCONNECTED" or status == -1:
            power_gap_intervals += 1
            continue
        src0 = str(curr.get("data_source") or "stream").strip().lower()
        src1 = str(nxt.get("data_source") or "stream").strip().lower()
        if src0 != src1:
            source_mismatch_intervals += 1
            continue
        raw_p0 = curr.get("power_kw")
        raw_p1 = nxt.get("power_kw")
        if not (_is_valid_non_negative(raw_p0) and _is_valid_non_negative(raw_p1)):
            invalid_power_samples += 1
            continue
        p0 = float(raw_p0)
        p1 = float(raw_p1)
        step_kwh = ((p0 + p1) / 2.0) * (dt / 3600.0)
        trapezoid_kwh += step_kwh
        valid_power_intervals += 1
        if state != "RUNNING" and p0 > 0.5:
            idle_kwh += step_kwh

    # Evaluate direct cumulative energy meter (`energy_kwh_total`) step-by-step
    metered_rows = [r for r in in_window if r.get("energy_kwh_total") is not None]
    meter_kwh = 0.0
    meter_valid_steps = 0
    meter_resets_detected = 0
    meter_anomalies = 0
    meter_invalid_samples = 0
    meter_gap_skips = 0
    meter_source_mismatches = 0
    meter_usable = False

    if len(metered_rows) >= 2:
        clean_metered: list[dict[str, Any]] = []
        for r in metered_rows:
            if _is_valid_non_negative(r["energy_kwh_total"]):
                clean_metered.append(r)
            else:
                meter_invalid_samples += 1

        if len(clean_metered) >= 2:
            for i in range(len(clean_metered) - 1):
                c0 = clean_metered[i]
                c1 = clean_metered[i + 1]
                dt = (c1["_ts"] - c0["_ts"]).total_seconds()
                if dt <= 0:
                    continue
                s0 = str(c0.get("state_desc", "")).upper()
                if dt > max_gap_sec or s0 == "DISCONNECTED" or int(c0.get("status", 0)) == -1:
                    meter_gap_skips += 1
                    continue
                src0 = str(c0.get("data_source") or "stream").strip().lower()
                src1 = str(c1.get("data_source") or "stream").strip().lower()
                if src0 != src1:
                    meter_source_mismatches += 1
                    continue

                e0 = float(c0["energy_kwh_total"])
                e1 = float(c1["energy_kwh_total"])
                max_step_kwh = max_plausible_kw * (dt / 3600.0) + 1.0

                if e1 >= e0:
                    delta = e1 - e0
                    if delta > max_step_kwh:
                        meter_anomalies += 1
                    else:
                        meter_kwh += delta
                        meter_valid_steps += 1
                else:
                    # Decreased reading: distinguish genuine reset-to-zero vs corrupt backward jump.
                    # A genuine reset starts near 0 (<= max_step_kwh AND significantly below e0, e.g. <= 20% of e0 or <= 2.0 kWh)
                    is_plausible_reset = (e1 <= max_step_kwh) and (e1 <= max(2.0, e0 * 0.20))
                    if is_plausible_reset:
                        meter_resets_detected += 1
                        meter_kwh += e1
                        meter_valid_steps += 1
                    else:
                        meter_anomalies += 1

            # Meter series is only trustworthy if zero backward anomalies and zero invalid negative readings
            if meter_valid_steps >= 1 and meter_anomalies == 0 and meter_invalid_samples == 0:
                meter_usable = True

    # Decide final energy value & reliability honestly
    sources = {str(r.get("data_source") or "stream").strip().lower() for r in in_window}
    if meter_usable and coverage_pct >= min_energy_coverage_pct:
        final_kwh: float | None = round(meter_kwh, 3)
        final_idle_kwh: float | None = round(idle_kwh, 3) if valid_power_intervals > 0 else None
        energy_source = "DIRECT_ENERGY_METER_DELTA"
        energy_reliability = "VERIFIED_METER" if (meter_gap_skips == 0 and coverage_pct >= 80.0) else "PARTIAL_DATA"
        energy_provenance = _classify_provenance(sources, is_insufficient=False, is_stale=False, is_derived=False)
    elif len(metered_rows) >= 2 and (meter_anomalies > 0 or meter_invalid_samples > 0):
        # Meter was present but emitted corrupted/illogical decreasing or negative readings -> DO NOT emit a misleading number!
        final_kwh = None
        final_idle_kwh = None
        energy_source = "METER_ANOMALY_REJECTED"
        energy_reliability = "INSUFFICIENT_DATA"
        energy_provenance = "INSUFFICIENT_DATA"
    elif valid_power_intervals >= 1 and invalid_power_samples == 0 and coverage_pct >= min_energy_coverage_pct:
        final_kwh = round(trapezoid_kwh, 3)
        final_idle_kwh = round(idle_kwh, 3)
        energy_source = "TRAPEZOIDAL_POWER_INTEGRATION"
        energy_reliability = "VERIFIED_DERIVED" if (power_gap_intervals == 0 and coverage_pct >= 80.0) else "PARTIAL_DATA"
        energy_provenance = _classify_provenance(sources, is_insufficient=False, is_stale=False, is_derived=True)
    else:
        final_kwh = None
        final_idle_kwh = None
        energy_source = "INSUFFICIENT_DATA"
        energy_reliability = "INSUFFICIENT_DATA"
        energy_provenance = "INSUFFICIENT_DATA"

    # Honest 3-phase metering check from latest sample (NEVER fabricate L2/L3!)
    latest_row = in_window[-1]
    v1, v2, v3 = latest_row.get("voltage_l1_v"), latest_row.get("voltage_l2_v"), latest_row.get("voltage_l3_v")
    i1, i2, i3 = latest_row.get("current_l1_a"), latest_row.get("current_l2_a"), latest_row.get("current_l3_a")
    has_3ph = all(_is_valid_non_negative(x) for x in (v1, v2, v3, i1, i2, i3))

    v_imbalance: float | None = None
    i_imbalance: float | None = None
    if has_3ph:
        v_avg = (float(v1) + float(v2) + float(v3)) / 3.0
        i_avg = (float(i1) + float(i2) + float(i3)) / 3.0
        v_imbalance = round((max(abs(float(v) - v_avg) for v in (v1, v2, v3)) / v_avg) * 100.0, 2) if v_avg > 0 else 0.0
        i_imbalance = round((max(abs(float(a) - i_avg) for a in (i1, i2, i3)) / i_avg) * 100.0, 2) if i_avg > 0 else 0.0

    p_kw_latest = float(latest_row["power_kw"]) if _is_valid_non_negative(latest_row.get("power_kw")) else None
    pf_raw = latest_row.get("pf")
    pf_latest = float(pf_raw) if (_is_valid_non_negative(pf_raw) and float(pf_raw) <= 1.0) else None
    s_kva = round(p_kw_latest / pf_latest, 2) if (p_kw_latest is not None and p_kw_latest > 0 and pf_latest is not None and pf_latest > 0.05) else None
    q_kvar = round(math.sqrt(max(s_kva * s_kva - p_kw_latest * p_kw_latest, 0.0)), 2) if (s_kva is not None and p_kw_latest is not None) else None

    return {
        "energy_kwh": final_kwh,
        "idle_kwh": final_idle_kwh,
        "energy_source": energy_source,
        "energy_reliability": energy_reliability,
        "data_provenance": energy_provenance,
        "active_power_kw": round(p_kw_latest, 2) if p_kw_latest is not None else None,
        "apparent_power_kva": s_kva,
        "reactive_power_kvar": q_kvar,
        "power_factor": round(pf_latest, 2) if (pf_latest is not None and pf_latest > 0) else None,
        "three_phase_metered": has_3ph,
        "three_phase_status": "MEASURED" if has_3ph else "NOT_METERED",
        "voltage_l1_v": round(float(v1), 1) if has_3ph else None,
        "voltage_l2_v": round(float(v2), 1) if has_3ph else None,
        "voltage_l3_v": round(float(v3), 1) if has_3ph else None,
        "current_l1_a": round(float(i1), 1) if has_3ph else None,
        "current_l2_a": round(float(i2), 1) if has_3ph else None,
        "current_l3_a": round(float(i3), 1) if has_3ph else None,
        "voltage_imbalance_pct": v_imbalance,
        "current_imbalance_pct": i_imbalance,
        "data_reliability": "THREE_PHASE_METERED" if has_3ph else "SINGLE_CHANNEL_ONLY",
        "energy_audit": {
            "valid_power_intervals": valid_power_intervals,
            "invalid_power_samples": invalid_power_samples,
            "power_gap_intervals": power_gap_intervals,
            "source_mismatch_intervals": source_mismatch_intervals,
            "meter_valid_steps": meter_valid_steps,
            "meter_resets_detected": meter_resets_detected,
            "meter_anomalies": meter_anomalies,
            "meter_invalid_samples": meter_invalid_samples,
            "meter_gap_skips": meter_gap_skips,
            "meter_source_mismatches": meter_source_mismatches,
        },
    }


def compute_machine_timeseries_oee_and_energy(
    samples: list[dict[str, Any]],
    *,
    window_start: datetime,
    window_end: datetime,
    ideal_cycle_time_ms: float,
    downtime_events: list[dict[str, Any]] | None = None,
    planned_downtime_sec: float = 0.0,
    unplanned_annotated_sec: float = 0.0,
    shift_planned_break_sec: float = 0.0,
    max_gap_sec: float = 60.0,
    stale_after_sec: float = 120.0,
    reference_now: datetime | None = None,
) -> dict[str, Any]:
    """Compute auditable, interval-exact OEE and energy metrics for one machine."""
    ws = _to_utc(window_start)
    we = _to_utc(window_end)
    ws_ts = ws.timestamp()
    we_ts = we.timestamp()
    window_span_sec = max(we_ts - ws_ts, 0.0)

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

    # Normalize explicit downtime event intervals (clamped & union-merged -> zero double counting)
    planned_iv, unplanned_iv = _normalize_downtime_events(downtime_events, ws_ts, we_ts)

    if len(in_window) < 2:
        # Even with < 2 telemetry samples, still account for explicit downtime intervals accurately
        gap_all: list[Interval] = [(ws_ts, we_ts)] if window_span_sec > 0 else []
        gap_planned_sec = _intervals_duration(_intersect_intervals(gap_all, planned_iv))
        gap_unplanned_sec = _intervals_duration(
            _intersect_intervals(_subtract_intervals(gap_all, planned_iv), unplanned_iv)
        )
        missing_sec = max(window_span_sec - gap_planned_sec - gap_unplanned_sec, 0.0)
        return {
            "availability_pct": None,
            "performance_pct": None,
            "raw_performance_pct": None,
            "quality_pct": None,
            "oee_pct": None,
            "data_reliability": "INSUFFICIENT_DATA",
            "data_provenance": "INSUFFICIENT_DATA",
            "energy": {
                "energy_kwh": None,
                "idle_kwh": None,
                "energy_source": "INSUFFICIENT_DATA",
                "energy_reliability": "INSUFFICIENT_DATA",
                "data_provenance": "INSUFFICIENT_DATA",
                "three_phase_metered": False,
                "three_phase_status": "NOT_METERED",
                "voltage_l1_v": None,
                "voltage_l2_v": None,
                "voltage_l3_v": None,
                "current_l1_a": None,
                "current_l2_a": None,
                "current_l3_a": None,
                "voltage_imbalance_pct": None,
                "current_imbalance_pct": None,
                "data_reliability": "NOT_METERED",
            },
            "audit_breakdown": {
                "window_start": ws.isoformat(),
                "window_end": we.isoformat(),
                "window_span_sec": round(window_span_sec, 1),
                "sample_count": len(in_window),
                "observed_time_sec": 0.0,
                "run_time_sec": 0.0,
                "stop_time_sec": 0.0,
                "planned_downtime_sec": round(gap_planned_sec, 1),
                "unplanned_stop_time_sec": round(gap_unplanned_sec, 1),
                "annotated_unplanned_during_gap_sec": round(gap_unplanned_sec, 1),
                "planned_production_time_sec": round(gap_unplanned_sec, 1),
                "missing_data_sec": round(missing_sec, 1),
                "edge_margin_sec": 0.0,
                "shift_planned_break_deducted_sec": 0.0,
                "data_coverage_pct": 0.0,
                "ideal_cycle_time_ms": ideal_cycle_time_ms,
                "delta_total_count": 0,
                "delta_good_count": 0,
                "delta_reject_count": 0,
                "time_conservation_error_sec": round(abs(window_span_sec - (gap_planned_sec + gap_unplanned_sec + missing_sec)), 2),
                "formula": "OEE = Availability (Run / PlannedProduction) x Performance ((IdealCycle * DeltaTotal) / Run) x Quality (DeltaGood / (DeltaGood + DeltaReject))",
            },
        }

    # Build mutually exclusive telemetry interval partitions covering [ws_ts, we_ts]
    run_iv: list[Interval] = []
    stop_iv: list[Interval] = []
    gap_iv: list[Interval] = []
    edge_margin_sec = 0.0

    delta_total = 0
    delta_good = 0
    delta_reject = 0

    first_ts = in_window[0]["_ts"].timestamp()
    last_ts = in_window[-1]["_ts"].timestamp()
    lead_gap = first_ts - ws_ts
    trail_gap = we_ts - last_ts
    if lead_gap > max_gap_sec:
        gap_iv.append((ws_ts, first_ts))
    elif lead_gap > 0:
        edge_margin_sec += lead_gap

    if trail_gap > max_gap_sec:
        gap_iv.append((last_ts, we_ts))
    elif trail_gap > 0:
        edge_margin_sec += trail_gap

    for i in range(len(in_window) - 1):
        curr = in_window[i]
        nxt = in_window[i + 1]
        t0_f = curr["_ts"].timestamp()
        t1_f = nxt["_ts"].timestamp()
        dt = t1_f - t0_f
        if dt <= 0:
            continue

        state = str(curr.get("state_desc", "")).upper()
        status = int(curr.get("status", 0))
        if dt > max_gap_sec or state == "DISCONNECTED" or status == -1:
            gap_iv.append((t0_f, t1_f))
            continue

        if state == "RUNNING":
            run_iv.append((t0_f, t1_f))
        else:
            stop_iv.append((t0_f, t1_f))

        # Production counter deltas (only across valid observed intervals)
        delta_total += _step_delta(int(curr.get("total_count", 0)), int(nxt.get("total_count", 0)))
        delta_good += _step_delta(int(curr.get("good_count", 0)), int(nxt.get("good_count", 0)))
        delta_reject += _step_delta(int(curr.get("reject_count", 0)), int(nxt.get("reject_count", 0)))

    run_iv = _merge_intervals(run_iv)
    stop_iv = _merge_intervals(stop_iv)
    gap_iv = _merge_intervals(gap_iv)

    run_time_sec = _intervals_duration(run_iv)
    raw_stop_sec = _intervals_duration(stop_iv)

    # Exact non-overlapping resolution of downtime intervals against telemetry buckets:
    if downtime_events is not None:
        # 1. Observed STOP intervals: split cleanly into planned vs unplanned
        stop_planned_iv = _intersect_intervals(stop_iv, planned_iv)
        stop_unplanned_iv = _subtract_intervals(stop_iv, planned_iv)
        annotated_unplanned_on_stop_sec = _intervals_duration(_intersect_intervals(stop_unplanned_iv, unplanned_iv))

        # 2. Telemetry GAP intervals: only turn into confirmed downtime where explicit evidence exists!
        gap_planned_iv = _intersect_intervals(gap_iv, planned_iv)
        gap_after_planned = _subtract_intervals(gap_iv, planned_iv)
        gap_unplanned_iv = _intersect_intervals(gap_after_planned, unplanned_iv)
        unexplained_gap_iv = _subtract_intervals(gap_after_planned, unplanned_iv)

        planned_dt_sec = _intervals_duration(stop_planned_iv) + _intervals_duration(gap_planned_iv)
        annotated_unplanned_during_gap_sec = _intervals_duration(gap_unplanned_iv)
        unplanned_stop_sec = _intervals_duration(stop_unplanned_iv) + annotated_unplanned_during_gap_sec
        missing_data_sec = _intervals_duration(unexplained_gap_iv)
    else:
        # Legacy scalar compatibility path (still obeys strict conservation of time & never subtracts from RUNNING)
        raw_gap_sec = _intervals_duration(gap_iv)
        planned_on_stop = min(max(planned_downtime_sec, 0.0), raw_stop_sec)
        rem_planned = max(max(planned_downtime_sec, 0.0) - planned_on_stop, 0.0)
        planned_on_gap = min(rem_planned, raw_gap_sec)
        planned_dt_sec = planned_on_stop + planned_on_gap

        rem_gap = max(raw_gap_sec - planned_on_gap, 0.0)
        annotated_unplanned_during_gap_sec = min(max(unplanned_annotated_sec, 0.0), rem_gap)
        unplanned_stop_sec = max(raw_stop_sec - planned_on_stop, 0.0) + annotated_unplanned_during_gap_sec
        annotated_unplanned_on_stop_sec = min(max(unplanned_annotated_sec, 0.0), max(raw_stop_sec - planned_on_stop, 0.0))
        missing_data_sec = max(rem_gap - annotated_unplanned_during_gap_sec, 0.0)

    # Apply shift planned break deduction (if configured and not already covered by explicit planned downtime).
    # Deducts only from non-running time (first from unannotated stop, then from unexplained gap) — never from RUNNING!
    shift_break_deducted_sec = 0.0
    if shift_planned_break_sec > 0:
        needed_break = max(shift_planned_break_sec - planned_dt_sec, 0.0)
        if needed_break > 0:
            # First reclassify unannotated observed stop time as shift planned break
            unannotated_stop = max(unplanned_stop_sec - annotated_unplanned_on_stop_sec - annotated_unplanned_during_gap_sec, 0.0)
            from_stop = min(needed_break, unannotated_stop)
            unplanned_stop_sec -= from_stop
            planned_dt_sec += from_stop
            shift_break_deducted_sec += from_stop
            rem_break = needed_break - from_stop
            if rem_break > 0 and missing_data_sec > 0:
                from_gap = min(rem_break, missing_data_sec)
                missing_data_sec -= from_gap
                planned_dt_sec += from_gap
                shift_break_deducted_sec += from_gap

    observed_time_sec = run_time_sec + raw_stop_sec
    planned_production_time_sec = run_time_sec + unplanned_stop_sec

    # Coverage ratio relative to total scheduled/report window
    denom_span = max(window_span_sec, observed_time_sec + missing_data_sec, 1.0)
    accounted_non_missing = run_time_sec + unplanned_stop_sec + planned_dt_sec
    coverage_pct = round(min((observed_time_sec / denom_span) * 100.0, 100.0), 1)
    conservation_err = abs(window_span_sec - (accounted_non_missing + missing_data_sec + edge_margin_sec))

    availability: float | None = None
    if planned_production_time_sec > 0 and observed_time_sec > 0:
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

    # Check staleness if window_end is near current time
    now_ref = _to_utc(reference_now) if reference_now is not None else None
    is_stale = False
    if now_ref is not None and abs((now_ref - we).total_seconds()) <= max_gap_sec * 2:
        if (now_ref - in_window[-1]["_ts"]).total_seconds() > stale_after_sec:
            is_stale = True

    if observed_time_sec <= 0 or oee is None or coverage_pct < 20.0:
        reliability = "INSUFFICIENT_DATA"
        # Do NOT emit a misleading OEE if coverage is critically insufficient (< 20%)
        if coverage_pct < 20.0:
            oee = None
    elif is_stale:
        reliability = "STALE"
    elif coverage_pct >= 80.0:
        reliability = "VERIFIED_TIMESERIES"
    else:
        reliability = "PARTIAL_DATA"

    sources = {str(r.get("data_source") or "stream").strip().lower() for r in in_window}
    oee_provenance = _classify_provenance(
        sources,
        is_insufficient=(reliability == "INSUFFICIENT_DATA"),
        is_stale=is_stale,
        is_derived=False,
    )

    energy = _compute_safe_energy(
        in_window,
        max_gap_sec=max_gap_sec,
        coverage_pct=coverage_pct,
    )

    return {
        "availability_pct": round(availability * 100.0, 1) if (availability is not None and reliability != "INSUFFICIENT_DATA") else None,
        "performance_pct": round(performance * 100.0, 1) if (performance is not None and reliability != "INSUFFICIENT_DATA") else None,
        "raw_performance_pct": round(raw_performance * 100.0, 1) if (raw_performance is not None and reliability != "INSUFFICIENT_DATA") else None,
        "quality_pct": round(quality * 100.0, 1) if (quality is not None and reliability != "INSUFFICIENT_DATA") else None,
        "oee_pct": round(oee * 100.0, 1) if oee is not None else None,
        "data_reliability": reliability,
        "data_provenance": oee_provenance,
        "energy": energy,
        "audit_breakdown": {
            "window_start": ws.isoformat(),
            "window_end": we.isoformat(),
            "window_span_sec": round(window_span_sec, 1),
            "sample_count": len(in_window),
            "observed_time_sec": round(observed_time_sec, 1),
            "run_time_sec": round(run_time_sec, 1),
            "stop_time_sec": round(raw_stop_sec, 1),
            "planned_downtime_sec": round(planned_dt_sec, 1),
            "unplanned_stop_time_sec": round(unplanned_stop_sec, 1),
            "annotated_unplanned_during_gap_sec": round(annotated_unplanned_during_gap_sec, 1),
            "planned_production_time_sec": round(planned_production_time_sec, 1),
            "missing_data_sec": round(missing_data_sec, 1),
            "edge_margin_sec": round(edge_margin_sec, 1),
            "shift_planned_break_deducted_sec": round(shift_break_deducted_sec, 1),
            "data_coverage_pct": coverage_pct,
            "ideal_cycle_time_ms": ideal_cycle_time_ms,
            "delta_total_count": delta_total,
            "delta_good_count": delta_good,
            "delta_reject_count": delta_reject,
            "time_conservation_error_sec": round(conservation_err, 2),
            "formula": "OEE = Availability (Run / (Run + UnplannedStop)) x Performance ((IdealCycle * DeltaTotal) / Run) x Quality (DeltaGood / (DeltaGood + DeltaReject))",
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
    energy_valid_machines = 0
    total_samples = 0
    valid_machines = 0
    provenances: set[str] = set()

    for rep in machine_reports:
        bd = rep["audit_breakdown"]
        nrg = rep["energy"]
        total_samples += int(bd["sample_count"])
        total_missing += float(bd["missing_data_sec"])
        if nrg.get("energy_kwh") is not None:
            total_energy_kwh += float(nrg["energy_kwh"])
            energy_valid_machines += 1
        if nrg.get("idle_kwh") is not None:
            total_idle_kwh += float(nrg["idle_kwh"])
        if rep.get("data_reliability") == "INSUFFICIENT_DATA" or float(bd["observed_time_sec"]) <= 0:
            continue
        valid_machines += 1
        if rep.get("data_provenance"):
            provenances.add(str(rep["data_provenance"]))
        total_planned_prod += float(bd["planned_production_time_sec"])
        total_run += float(bd["run_time_sec"])
        total_stop += float(bd["stop_time_sec"])
        total_planned_dt += float(bd["planned_downtime_sec"])
        total_unplanned_dt += float(bd["unplanned_stop_time_sec"])
        total_delta_parts += int(bd["delta_total_count"])
        total_delta_good += int(bd["delta_good_count"])
        total_delta_reject += int(bd["delta_reject_count"])
        total_ideal_prod_time += (float(bd["ideal_cycle_time_ms"]) / 1000.0) * int(bd["delta_total_count"])

    avail = min(max(total_run / total_planned_prod, 0.0), 1.0) if total_planned_prod > 0 else None
    perf = min(max(total_ideal_prod_time / total_run, 0.0), 1.0) if total_run > 0 else None
    q_den = total_delta_good + total_delta_reject
    qual = min(max(total_delta_good / q_den, 0.0), 1.0) if q_den > 0 else None
    oee = (avail * perf * qual) if (avail is not None and perf is not None and qual is not None) else None

    active_rels = [
        r["data_reliability"]
        for r in machine_reports
        if r.get("data_reliability") != "INSUFFICIENT_DATA" and float(r["audit_breakdown"]["observed_time_sec"]) > 0
    ]
    if valid_machines == 0 or oee is None:
        reliability = "INSUFFICIENT_DATA"
    elif all(r == "VERIFIED_TIMESERIES" for r in active_rels):
        reliability = "VERIFIED_TIMESERIES"
    elif any(r == "STALE" for r in active_rels):
        reliability = "STALE"
    else:
        reliability = "PARTIAL_DATA"

    if reliability == "INSUFFICIENT_DATA":
        plant_provenance = "INSUFFICIENT_DATA"
    elif "SIMULATOR" in provenances:
        plant_provenance = "SIMULATOR"
    elif "STALE" in provenances:
        plant_provenance = "STALE"
    elif provenances == {"MEASURED"}:
        plant_provenance = "MEASURED"
    else:
        plant_provenance = "DERIVED"

    return {
        "availability_pct": round(avail * 100.0, 1) if avail is not None else None,
        "performance_pct": round(perf * 100.0, 1) if perf is not None else None,
        "quality_pct": round(qual * 100.0, 1) if qual is not None else None,
        "oee_pct": round(oee * 100.0, 1) if oee is not None else None,
        "data_reliability": reliability,
        "data_provenance": plant_provenance,
        "machines_with_data": valid_machines,
        "total_energy_kwh": round(total_energy_kwh, 3) if energy_valid_machines > 0 else None,
        "total_idle_kwh": round(total_idle_kwh, 3) if energy_valid_machines > 0 else None,
        "energy_reliability": "VERIFIED" if energy_valid_machines > 0 else "INSUFFICIENT_DATA",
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
