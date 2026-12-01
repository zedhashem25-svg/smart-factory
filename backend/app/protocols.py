"""Read-only Modbus TCP and Siemens S7 protocol register simulator and mapper.

Safety Guarantee:
- STRICT READ-ONLY: Only Modbus FC03 (Read Holding Registers) / FC04 (Read Input Registers)
  and Siemens S7 DB Area Read (0x84) are permitted.
- Any attempt to invoke write function codes (FC05, FC06, FC15, FC16, S7 Write) raises
  ReadOnlyProtocolViolationError.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


class ReadOnlyProtocolViolationError(PermissionError):
    """Raised when any write/actuation command is attempted against a PLC/meter."""


MODBUS_ALLOWED_READ_FCS = {3, 4}
MODBUS_FORBIDDEN_WRITE_FCS = {5, 6, 15, 16, 22, 23}
S7_ALLOWED_OPERATIONS = {"READ_DB"}


def enforce_modbus_read_only(function_code: int) -> None:
    if function_code in MODBUS_FORBIDDEN_WRITE_FCS or function_code not in MODBUS_ALLOWED_READ_FCS:
        raise ReadOnlyProtocolViolationError(
            f"Safety violation: Modbus function code {function_code:#04x} is blocked. "
            "System operates in strict READ-ONLY mode (FC03/FC04 only)."
        )


def enforce_s7_read_only(operation: str, area: str = "DB") -> None:
    op = operation.upper().strip()
    if op not in S7_ALLOWED_OPERATIONS or area.upper().strip() != "DB":
        raise ReadOnlyProtocolViolationError(
            f"Safety violation: S7 operation '{operation}' on area '{area}' is blocked. "
            "Only standard read-only Data Block (READ_DB) polling is permitted."
        )


def decode_modbus_holding_registers(
    registers: list[int],
    *,
    machine_id: str,
    factory_id: str = "f1",
    line_id: str = "l1",
    function_code: int = 3,
    ts: datetime | None = None,
) -> dict[str, Any]:
    """Decode 12 16-bit Modbus Holding/Input registers into canonical MINJ telemetry.

    Register map (40001..40012 / offset 0..11):
      0: status code (0=FAULT, 1=RUNNING, 2=IDLE)
      1..2: total_count (uint32 high word, low word)
      3..4: good_count (uint32 high word, low word)
      5..6: reject_count (uint32 high word, low word)
      7: cycle_time_ms (uint16 ms)
      8: power_kw_x100 (uint16, scale /100)
      9: current_a_x100 (uint16, scale /100)
      10: voltage_v_x10 (uint16, scale /10)
      11: pf_x1000_and_temp (high byte = pf*100, low byte = temp_c*2)
    """
    enforce_modbus_read_only(function_code)
    if len(registers) < 12:
        raise ValueError("Expected at least 12 Modbus 16-bit registers")

    raw_state = int(registers[0])
    if raw_state == 1:
        status, state_desc = 1, "RUNNING"
    elif raw_state == 2:
        status, state_desc = 0, "IDLE"
    else:
        status, state_desc = 0, "FAULT"

    total_count = ((registers[1] & 0xFFFF) << 16) | (registers[2] & 0xFFFF)
    good_count = ((registers[3] & 0xFFFF) << 16) | (registers[4] & 0xFFFF)
    reject_count = ((registers[5] & 0xFFFF) << 16) | (registers[6] & 0xFFFF)
    cycle_time_ms = float(registers[7])
    power_kw = round(registers[8] / 100.0, 2)
    current_a = round(registers[9] / 100.0, 2)
    voltage_v = round(registers[10] / 10.0, 1)
    pf = round(((registers[11] >> 8) & 0xFF) / 100.0, 2)
    temp_c = round((registers[11] & 0xFF) / 2.0, 1)

    return {
        "ts": (ts or datetime.now(timezone.utc)).isoformat(),
        "factory_id": factory_id,
        "line_id": line_id,
        "machine_id": machine_id,
        "status": status,
        "state_desc": state_desc,
        "total_count": total_count,
        "good_count": good_count,
        "reject_count": reject_count,
        "cycle_time_ms": cycle_time_ms,
        "power_kw": power_kw,
        "current_a": current_a,
        "voltage_v": voltage_v,
        "pf": min(max(pf, 0.0), 1.0),
        "temp_c": temp_c,
    }


def decode_s7_db_payload(
    db_fields: dict[str, Any],
    *,
    machine_id: str,
    factory_id: str = "f1",
    line_id: str = "l1",
    operation: str = "READ_DB",
    area: str = "DB",
    ts: datetime | None = None,
) -> dict[str, Any]:
    """Decode a Siemens S7-1200/1500 non-optimized Telemetry Data Block (DB100) snapshot.

    Expected S7 DB tags:
      DBW0_Status (INT): 1=RUNNING, 2=IDLE, 0=FAULT
      DBD2_TotalCount (DINT)
      DBD6_GoodCount (DINT)
      DBD10_RejectCount (DINT)
      DBD14_CycleTimeMs (REAL)
      DBD18_PowerKw (REAL)
      DBD22_CurrentA (REAL)
      DBD26_VoltageV (REAL)
      DBD30_PowerFactor (REAL)
      DBD34_TempC (REAL)
    """
    enforce_s7_read_only(operation, area)
    raw_state = int(db_fields.get("DBW0_Status", 1))
    if raw_state == 1:
        status, state_desc = 1, "RUNNING"
    elif raw_state == 2:
        status, state_desc = 0, "IDLE"
    else:
        status, state_desc = 0, "FAULT"

    return {
        "ts": (ts or datetime.now(timezone.utc)).isoformat(),
        "factory_id": factory_id,
        "line_id": line_id,
        "machine_id": machine_id,
        "status": status,
        "state_desc": state_desc,
        "total_count": int(db_fields.get("DBD2_TotalCount", 0)),
        "good_count": int(db_fields.get("DBD6_GoodCount", 0)),
        "reject_count": int(db_fields.get("DBD10_RejectCount", 0)),
        "cycle_time_ms": float(db_fields.get("DBD14_CycleTimeMs", 4200.0)),
        "power_kw": round(float(db_fields.get("DBD18_PowerKw", 0.0)), 2),
        "current_a": round(float(db_fields.get("DBD22_CurrentA", 0.0)), 2),
        "voltage_v": round(float(db_fields.get("DBD26_VoltageV", 385.0)), 1),
        "pf": min(max(round(float(db_fields.get("DBD30_PowerFactor", 0.88)), 2), 0.0), 1.0),
        "temp_c": round(float(db_fields.get("DBD34_TempC", 60.0)), 1),
    }
