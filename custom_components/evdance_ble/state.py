"""Tracked EVDANCE charger state and JSON/DP telemetry parsers."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import math
import struct
from typing import Any

from .protocol import (
    DP_CHARGING_SWITCH,
    DP_MAX_CURRENT,
    DP_THREE_PHASE,
    DP_WORKING_MODE,
    WORKING_MODE_PLUG_AND_CHARGE,
    DPMessage,
    ProtocolError,
)

STATUS_NAMES: dict[int, str] = {
    0: "waiting_connect_ev",
    1: "waiting_connect_ev",
    2: "wait_charge",
    3: "charging",
    4: "charging_complete",
    5: "failed_over_temperature",
    6: "failed_over_voltage_under_voltage",
    7: "failed_overcurrent",
    8: "failed_leakage",
    9: "failed_communication_exception",
    10: "failed_not_earthed",
    11: "failed_contactor_sticking",
    12: "failed_leakage_check_fail",
    13: "failed_phase_loss",
    14: "undervolt",
    15: "overvolt",
    16: "permanentover",
    17: "abnormalpower",
    18: "connectorover",
    19: "plugover",
    20: "charging_complete",
    21: "emergencystop_fault",
    22: "groundingrelay_fault",
    23: "vehicleenddiode_fault",
}

UNKNOWN_FAULT_STATUS = "unknown_fault"

# Unique enum values exposed to Home Assistant's ENUM status sensor.
STATUS_OPTIONS: list[str] = list(dict.fromkeys([*STATUS_NAMES.values(), UNKNOWN_FAULT_STATUS]))


@dataclass(slots=True)
class ChargerState:
    """Tracked state of an EVDANCE charger."""

    connected: bool = False
    has_telemetry: bool = False
    plugged: bool = False
    charging: bool = False
    charge_complete: bool = False
    plug_and_charge: bool = False
    current_amps: float = 0.0
    max_current_amps: int = 0
    energy_wh: float = 0.0
    voltage_v: float = 0.0
    power_kw: float = 0.0
    temperature_c: float = 0.0
    duration_sec: int = 0
    status: int = 0
    working_mode: int = 0

    @property
    def status_name(self) -> str:
        """Return a stable enum key for the charger's numeric status code."""
        return STATUS_NAMES.get(self.status, UNKNOWN_FAULT_STATUS)

    def snapshot(self) -> ChargerState:
        """Return a shallow copy snapshot of this state."""
        return replace(self)

    def apply_property_json(self, raw: bytes | bytearray | str) -> bool:
        """Update state from a 0xFC or 0xFE JSON payload; return True if any field changed."""
        if isinstance(raw, (bytes, bytearray)):
            text = raw.decode("utf-8", errors="strict")
        else:
            text = raw
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ProtocolError("property JSON payload is not a JSON object")

        prev = self.snapshot()
        self.has_telemetry = True

        if (v := _get_float(data, "voltage")) is not None:
            self.voltage_v = v
        if (v := _get_float(data, "kw")) is not None:
            # Firmware reports live power in Watts under the "kw" key.
            self.power_kw = v / 1000.0
        if (v := _get_float(data, "kwh")) is not None:
            # Firmware reports session energy in Wh under the "kwh" key.
            self.energy_wh = v
        if (v := _get_float(data, "temper")) is not None:
            self.temperature_c = v
        if (v := _get_int(data, "setcurrent")) is not None and v >= 0:
            self.max_current_amps = v

        status = _get_int(data, "status")
        has_status = status is not None
        if status is not None:
            self.status = status

        for key in ("mtp", "workingMode"):
            if (v := _get_int(data, key)) is not None:
                self.working_mode = v
                self.plug_and_charge = v == WORKING_MODE_PLUG_AND_CHARGE

        if (
            data.get("hour") is not None
            or data.get("minute") is not None
            or data.get("second") is not None
        ):
            h = _get_int(data, "hour") or 0
            minute = _get_int(data, "minute") or 0
            sec = _get_int(data, "second") or 0
            self.duration_sec = h * 3600 + minute * 60 + sec

        if (cur := _get_float(data, "current")) is not None:
            self.current_amps = cur
        elif self.voltage_v > 0:
            self.current_amps = (self.power_kw * 1000.0) / self.voltage_v

        # Plug/charge state is derived from "status" only.
        # Fault codes preserve the last known plug state.
        if has_status:
            if status in (0, 1):
                self.plugged = False
                self.charging = False
                self.charge_complete = False
            elif status == 2:
                self.plugged = True
                self.charging = False
                self.charge_complete = False
            elif status == 3:
                self.plugged = True
                self.charging = True
                self.charge_complete = False
            elif status in (4, 20):
                self.plugged = True
                self.charging = False
                self.charge_complete = True
            else:
                self.charging = False
                self.charge_complete = False

        if self.power_kw > 0.01 or self.current_amps > 0.1:
            self.plugged = True
            self.charging = True
            self.charge_complete = False
        elif not has_status:
            self.charging = False

        return not states_equal(prev, self)

    def apply_dp(self, dp: DPMessage) -> bool:
        """Update state from a decoded MessageDataDP payload; return True if any field changed."""
        prev = self.snapshot()

        if dp.key == DP_MAX_CURRENT:
            v = _decode_uint(dp.value)
            if v is None:
                raise ProtocolError(f"unexpected DP 0x04 length: {len(dp.value)}")
            self.max_current_amps = v
        elif dp.key == DP_THREE_PHASE:
            if len(dp.value) < 6:
                raise ProtocolError(f"unexpected DP 0x06 length: {len(dp.value)}")
            raw_v, raw_a, raw_p = struct.unpack(">HHH", dp.value[:6])
            self.voltage_v = float(raw_v)
            self.current_amps = float(raw_a)
            self.power_kw = float(raw_p) / 1000.0
            if raw_a > 0 or raw_p > 0:
                self.plugged = True
                self.charging = True
            else:
                self.charging = False
        elif dp.key == DP_WORKING_MODE:
            v = _decode_uint(dp.value)
            if v is None:
                raise ProtocolError(f"unexpected DP 0x0E length: {len(dp.value)}")
            self.working_mode = v
            self.plug_and_charge = v == WORKING_MODE_PLUG_AND_CHARGE
        elif dp.key == DP_CHARGING_SWITCH:
            v = _decode_uint(dp.value)
            if v is None:
                raise ProtocolError(f"unexpected DP 0x12 length: {len(dp.value)}")
            if v == 2:
                self.charging = True
            elif v in (0, 1):
                self.charging = False

        return not states_equal(prev, self)


def states_equal(a: ChargerState, b: ChargerState) -> bool:
    """Compare two ChargerState instances with float jitter tolerances."""
    return (
        a.connected == b.connected
        and a.has_telemetry == b.has_telemetry
        and a.plugged == b.plugged
        and a.charging == b.charging
        and a.charge_complete == b.charge_complete
        and a.plug_and_charge == b.plug_and_charge
        and abs(a.current_amps - b.current_amps) < 0.005
        and a.max_current_amps == b.max_current_amps
        and abs(a.energy_wh - b.energy_wh) < 0.05
        and abs(a.voltage_v - b.voltage_v) < 0.05
        and abs(a.power_kw - b.power_kw) < 0.0005
        and abs(a.temperature_c - b.temperature_c) < 0.05
        and a.duration_sec == b.duration_sec
        and a.status == b.status
        and a.working_mode == b.working_mode
    )


def _decode_uint(data: bytes) -> int | None:
    if len(data) == 1:
        return data[0]
    if len(data) == 2:
        return struct.unpack(">H", data)[0]
    if len(data) == 4:
        return struct.unpack(">I", data)[0]
    return None


def _get_float(data: dict[str, Any], key: str) -> float | None:
    raw = data.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool):
        return 1.0 if raw else 0.0
    if isinstance(raw, (int, float)):
        val = float(raw)
        if math.isnan(val) or math.isinf(val):
            return None
        return val
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            val = float(text)
        except ValueError:
            return None
        if math.isnan(val) or math.isinf(val):
            return None
        return val
    return None


def _get_int(data: dict[str, Any], key: str) -> int | None:
    val = _get_float(data, key)
    if val is None:
        return None
    return round(val)


@dataclass(slots=True)
class TotalEnergyTracker:
    """Monotonic lifetime energy accumulator built on top of resetting session Wh telemetry.

    EVDANCE chargers only report the current/last session's Wh (`kwh`), which stays frozen
    while idle/unplugged and resets to 0 when the next charge begins. This tracker persists
    its lifetime total and per-session baseline across Home Assistant restarts and detects
    new sessions when:
      1. Session energy drops below the previous session watermark,
      2. Charge duration drops below the previous session duration (while charging or when
         energy also changed), or
      3. The vehicle was unplugged since the previous session and a new reading differs
         from the previous session's frozen energy/duration.
    """

    total_wh: float = 0.0
    last_session_wh: float | None = None
    last_duration_sec: int | None = None
    was_unplugged: bool = False

    @property
    def initialized(self) -> bool:
        """Return True once restored from HA state or initialized from live telemetry."""
        return self.last_session_wh is not None

    @property
    def total_kwh(self) -> float:
        """Return the lifetime accumulated energy in kWh."""
        return round(self.total_wh / 1000.0, 6)

    def as_dict(self) -> dict[str, Any]:
        """Serialize tracker state for Home Assistant RestoreEntity storage."""
        return {
            "total_wh": self.total_wh,
            "last_session_wh": self.last_session_wh,
            "last_duration_sec": self.last_duration_sec,
            "was_unplugged": self.was_unplugged,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> TotalEnergyTracker:
        """Restore tracker state from persisted RestoreEntity data."""
        if not isinstance(data, dict):
            return cls()
        total_wh = _get_float(data, "total_wh")
        last_wh = _get_float(data, "last_session_wh")
        last_dur = _get_int(data, "last_duration_sec")
        was_unplugged = bool(data.get("was_unplugged", False))
        return cls(
            total_wh=max(0.0, total_wh) if total_wh is not None else 0.0,
            last_session_wh=max(0.0, last_wh) if last_wh is not None else None,
            last_duration_sec=max(0, last_dur) if last_dur is not None else None,
            was_unplugged=was_unplugged,
        )

    def update(self, state: ChargerState) -> bool:
        """Ingest a live ChargerState update; return True if total or init state changed."""
        if not state.connected or not state.has_telemetry:
            return False

        energy = max(0.0, float(state.energy_wh))
        duration = max(0, int(state.duration_sec))
        plugged = state.plugged
        charging = state.charging

        # First-ever observation with no restored state: record baseline without
        # retroactively counting stale idle energy from before installation.
        if self.last_session_wh is None:
            self.last_session_wh = energy
            self.last_duration_sec = duration
            self.was_unplugged = not plugged
            return True

        prev_wh = self.last_session_wh
        prev_dur = (
            self.last_duration_sec if self.last_duration_sec is not None else duration
        )
        prev_total = self.total_wh

        # Ignore spurious 0 Wh readings when not actively charging so an idle
        # N -> 0 -> N glitch cannot reset the baseline and double-count N.
        if energy == 0.0 and not charging:
            if not plugged:
                self.was_unplugged = True
            return False

        energy_dropped = energy < prev_wh
        duration_dropped = (charging or energy != prev_wh) and duration < prev_dur
        new_after_unplug = self.was_unplugged and (
            (energy > 0.0 and energy != prev_wh)
            or (charging and (energy == 0.0 or duration != prev_dur))
        )

        if energy_dropped or duration_dropped or new_after_unplug:
            # New session detected: reset session watermark and add full new session energy.
            self.total_wh += energy
            self.last_session_wh = energy
            self.last_duration_sec = duration
            self.was_unplugged = not plugged
        elif energy > prev_wh:
            # Continuing the same charging session: add incremental Wh delta.
            self.total_wh += energy - prev_wh
            self.last_session_wh = energy
            self.last_duration_sec = duration
            if not plugged:
                self.was_unplugged = True
        else:
            # Session energy unchanged (idle, waiting, or flat-energy tick).
            if charging and duration > prev_dur:
                self.last_duration_sec = duration
            if not plugged:
                self.was_unplugged = True

        return self.total_wh != prev_total
