"""Unit tests for EVDANCE BLE wire protocol and state parsing."""

from __future__ import annotations

import struct
import unittest

from tests.ha_stubs import install_stubs

install_stubs()

from custom_components.evdance_ble.protocol import (  # noqa: E402
    DP_CHARGING_SWITCH,
    DP_MAX_CURRENT,
    DP_THREE_PHASE,
    DP_WORKING_MODE,
    FRAME_DELIMITER,
    MAX_FRAME_BUFFER_SIZE,
    MSG_TYPE_AUTH_REQ,
    MSG_TYPE_AUTH_RESP,
    MSG_TYPE_AUTH_RESULT,
    MSG_TYPE_DP_COMMAND,
    MSG_TYPE_PROPERTY_JSON1,
    WORKING_MODE_ANTI_THEFT,
    WORKING_MODE_PLUG_AND_CHARGE,
    DPMessage,
    FrameAccumulator,
    ProtocolError,
    ProtocolMessage,
    build_ack,
    build_auth_response,
    build_set_max_current,
    build_set_plug_and_charge,
    build_start_charging,
    build_stop_charging,
    crc8_itu,
    decode_dp,
    decode_frame,
    encode_dp,
    encode_frame,
    escape,
)
from custom_components.evdance_ble.state import (  # noqa: E402
    STATUS_OPTIONS,
    UNKNOWN_FAULT_STATUS,
    ChargerState,
    TotalEnergyTracker,
)


class TestProtocol(unittest.TestCase):
    def test_crc8_itu_standard_vector(self) -> None:
        self.assertEqual(crc8_itu(b"123456789"), 0xA1)

    def test_frame_round_trip_with_escaping_and_chunking(self) -> None:
        dp = encode_dp(DP_MAX_CURRENT, bytes([0x7E, 0x7D, 0x10]))
        msg = ProtocolMessage(msg_type=MSG_TYPE_DP_COMMAND, sub_type=dp[0], payload=dp[1:])
        raw = encode_frame(msg)
        self.assertEqual(raw[0], FRAME_DELIMITER)
        self.assertEqual(raw[-1], FRAME_DELIMITER)

        acc = FrameAccumulator()
        mid = len(raw) // 2
        self.assertEqual(acc.push(raw[:mid]), [])
        frames = acc.push(raw[mid:])
        self.assertEqual(len(frames), 1)

        decoded = decode_frame(frames[0])
        self.assertEqual(decoded, msg)
        self.assertEqual(encode_frame(decoded), raw)

        parsed_dp = decode_dp(bytes([decoded.sub_type]) + decoded.payload)
        self.assertEqual(parsed_dp.key, DP_MAX_CURRENT)
        self.assertEqual(parsed_dp.value, bytes([0x7E, 0x7D, 0x10]))

    def test_decode_nonstandard_header_length_matching_firmware(self) -> None:
        # Must accept CRC-valid frames whose body[1:3] differs from len(body)-3.
        alt_inner = bytes([MSG_TYPE_PROPERTY_JSON1, 0x00, 0x02, 0x6C]) + b"{}"
        alt_raw = (
            bytes([FRAME_DELIMITER])
            + escape(alt_inner + bytes([crc8_itu(alt_inner)]))
            + bytes([FRAME_DELIMITER])
        )
        decoded = decode_frame(alt_raw)
        self.assertEqual(decoded.msg_type, MSG_TYPE_PROPERTY_JSON1)
        self.assertEqual(decoded.sub_type, 0x6C)
        self.assertEqual(decoded.payload, b"{}")

    def test_live_incoming_frames(self) -> None:
        auth_res_inner = bytes([0x10, 0x00, 0x02, 0x02, 0x01])
        auth_res_raw = (
            bytes([FRAME_DELIMITER])
            + escape(auth_res_inner + bytes([crc8_itu(auth_res_inner)]))
            + bytes([FRAME_DELIMITER])
        )
        auth_res = decode_frame(auth_res_raw)
        self.assertEqual(auth_res.msg_type, MSG_TYPE_AUTH_RESULT)
        self.assertEqual(auth_res.sub_type, 0x02)
        self.assertEqual(auth_res.payload, b"\x01")

        json_body = (
            b'{"voltage":242,"current":0,"status":2,"temper":32,'
            b'"kw":0,"kwh":20,"mtp":1,"hour":0,"minute":0,"setcurrent":16,"setKwh":0}'
        )
        prop_inner = (
            bytes([MSG_TYPE_PROPERTY_JSON1, 0x00, len(json_body) + 1, 0x6C]) + json_body
        )
        prop_raw = (
            bytes([FRAME_DELIMITER])
            + escape(prop_inner + bytes([crc8_itu(prop_inner)]))
            + bytes([FRAME_DELIMITER])
        )
        prop_msg = decode_frame(prop_raw)
        self.assertEqual(prop_msg.msg_type, MSG_TYPE_PROPERTY_JSON1)
        self.assertEqual(prop_msg.sub_type, 0x6C)
        self.assertEqual(prop_msg.payload, json_body)

    def test_command_builders_and_hardware_wire_vectors(self) -> None:
        auth_raw = build_auth_response("EVDANCE0000000000000", "")
        auth_msg = decode_frame(auth_raw)
        self.assertEqual(auth_msg.msg_type, MSG_TYPE_AUTH_RESP)
        self.assertEqual(
            bytes([auth_msg.sub_type]) + auth_msg.payload,
            b"\x0eYCC" + bytes([20]) + b"EVDANCE0000000000000\x00",
        )

        start_msg = decode_frame(build_start_charging())
        start_dp = decode_dp(bytes([start_msg.sub_type]) + start_msg.payload)
        self.assertEqual(start_dp, DPMessage(DP_CHARGING_SWITCH, b"\x02"))

        stop_msg = decode_frame(build_stop_charging())
        stop_dp = decode_dp(bytes([stop_msg.sub_type]) + stop_msg.payload)
        self.assertEqual(stop_dp, DPMessage(DP_CHARGING_SWITCH, b"\x01"))

        amp_msg = decode_frame(build_set_max_current(16))
        amp_dp = decode_dp(bytes([amp_msg.sub_type]) + amp_msg.payload)
        self.assertEqual(amp_dp.key, DP_MAX_CURRENT)
        self.assertEqual(struct.unpack(">H", amp_dp.value)[0], 16)

        pnc_on = decode_frame(build_set_plug_and_charge(True))
        pnc_on_dp = decode_dp(bytes([pnc_on.sub_type]) + pnc_on.payload)
        self.assertEqual(
            pnc_on_dp, DPMessage(DP_WORKING_MODE, bytes([WORKING_MODE_PLUG_AND_CHARGE]))
        )

        pnc_off = decode_frame(build_set_plug_and_charge(False))
        pnc_off_dp = decode_dp(bytes([pnc_off.sub_type]) + pnc_off.payload)
        self.assertEqual(
            pnc_off_dp, DPMessage(DP_WORKING_MODE, bytes([WORKING_MODE_ANTI_THEFT]))
        )

        # Known-good hardware wire captures from live charger traffic.
        self.assertEqual(build_ack(MSG_TYPE_AUTH_REQ).hex(), "7efa0003000e009b7e")
        self.assertEqual(build_stop_charging().hex(), "7e0600050012000101eb7e")
        self.assertEqual(build_set_max_current(3).hex(), "7e060006000400020003d87e")

    def test_decode_errors(self) -> None:
        with self.assertRaises(ProtocolError):
            decode_frame(b"\x00\x01\x02")
        with self.assertRaises(ProtocolError):
            decode_frame(b"\x7e\x01\x02\x7e")
        # Bad CRC.
        bad = bytearray(build_stop_charging())
        bad[-2] ^= 0xFF
        with self.assertRaises(ProtocolError):
            decode_frame(bytes(bad))

    def test_accumulator_buffer_cap_and_noise(self) -> None:
        acc = FrameAccumulator()
        oversized = bytes([FRAME_DELIMITER]) + b"\x01" * (MAX_FRAME_BUFFER_SIZE + 16)
        self.assertEqual(acc.push(oversized), [])
        self.assertEqual(len(acc._buf), 0)

        # Leading noise and empty 0x7E 0x7E syncs are skipped cleanly.
        valid = build_stop_charging()
        frames = acc.push(b"\x00\xff\x7e\x7e" + valid)
        self.assertEqual(frames, [valid])


class TestState(unittest.TestCase):
    def test_apply_property_json_transitions(self) -> None:
        st = ChargerState(connected=True)
        self.assertFalse(st.has_telemetry)

        wait_payload = (
            b'{"voltage":242,"current":0,"status":2,"temper":32,'
            b'"kw":0,"kwh":20,"mtp":1,"hour":0,"minute":0,"setcurrent":16,"setKwh":0}'
        )
        self.assertTrue(st.apply_property_json(wait_payload))
        self.assertTrue(st.has_telemetry)
        self.assertEqual(st.voltage_v, 242.0)
        self.assertEqual(st.temperature_c, 32.0)
        self.assertEqual(st.status, 2)
        self.assertEqual(st.status_name, "wait_charge")
        self.assertTrue(st.plugged)
        self.assertFalse(st.charging)
        self.assertFalse(st.charge_complete)
        self.assertTrue(st.plug_and_charge)
        self.assertEqual(st.max_current_amps, 16)
        self.assertEqual(st.energy_wh, 20.0)

        # Duplicate packet does not report change.
        self.assertFalse(st.apply_property_json(wait_payload))

        # Reconnect resets has_telemetry, so identical payload reports changed=True.
        st.has_telemetry = False
        self.assertTrue(st.apply_property_json(wait_payload))
        self.assertTrue(st.has_telemetry)

        # Unplugged (status=1).
        unplugged = (
            b'{"voltage":242,"current":0,"status":1,"temper":32,'
            b'"kw":0,"kwh":20,"hour":0,"minute":0,"setcurrent":16}'
        )
        self.assertTrue(st.apply_property_json(unplugged))
        self.assertFalse(st.plugged)
        self.assertFalse(st.charging)

        # Active charging (status=3, kw in W, kwh in Wh).
        charging = (
            b'{"voltage":239,"current":15,"status":3,"temper":32,'
            b'"kw":3585,"kwh":43,"mtp":1,"hour":0,"minute":10,"setcurrent":16}'
        )
        self.assertTrue(st.apply_property_json(charging))
        self.assertTrue(st.plugged)
        self.assertTrue(st.charging)
        self.assertFalse(st.charge_complete)
        self.assertEqual(st.power_kw, 3.585)
        self.assertEqual(st.energy_wh, 43.0)
        self.assertEqual(st.duration_sec, 600)

        # Charge complete + anti-theft (status=4, mtp=2).
        complete = (
            b'{"voltage":240,"current":0,"status":4,"temper":31,'
            b'"kw":0,"kwh":43,"mtp":2,"hour":0,"minute":10,"setcurrent":16}'
        )
        self.assertTrue(st.apply_property_json(complete))
        self.assertTrue(st.plugged)
        self.assertFalse(st.charging)
        self.assertTrue(st.charge_complete)
        self.assertFalse(st.plug_and_charge)
        self.assertEqual(st.working_mode, 2)

        # Status=20 (EV finished charging) also maps to charging_complete.
        finished = ChargerState(connected=True)
        self.assertTrue(
            finished.apply_property_json(
                b'{"voltage":240,"current":0,"status":20,"temper":28,"kw":0,"kwh":43,"mtp":1}'
            )
        )
        self.assertTrue(finished.plugged)
        self.assertFalse(finished.charging)
        self.assertTrue(finished.charge_complete)
        self.assertEqual(finished.status_name, "charging_complete")

        # Unknown fault preserves plugged state and maps to a valid ENUM option.
        self.assertTrue(
            finished.apply_property_json(b'{"status":99,"current":0,"kw":0}')
        )
        self.assertTrue(finished.plugged)
        self.assertFalse(finished.charging)
        self.assertFalse(finished.charge_complete)
        self.assertEqual(finished.status_name, UNKNOWN_FAULT_STATUS)
        self.assertIn(finished.status_name, STATUS_OPTIONS)

    def test_apply_dp(self) -> None:
        st = ChargerState()
        self.assertTrue(st.apply_dp(DPMessage(DP_MAX_CURRENT, b"\x00\x10")))
        self.assertEqual(st.max_current_amps, 16)

        self.assertTrue(st.apply_dp(DPMessage(DP_CHARGING_SWITCH, b"\x02")))
        self.assertTrue(st.charging)
        self.assertFalse(st.apply_dp(DPMessage(DP_CHARGING_SWITCH, b"\x02")))

        self.assertTrue(st.apply_dp(DPMessage(DP_CHARGING_SWITCH, b"\x01")))
        self.assertFalse(st.charging)

        self.assertTrue(
            st.apply_dp(
                DPMessage(DP_WORKING_MODE, bytes([WORKING_MODE_PLUG_AND_CHARGE]))
            )
        )
        self.assertTrue(st.plug_and_charge)

        self.assertTrue(
            st.apply_dp(DPMessage(DP_WORKING_MODE, bytes([WORKING_MODE_ANTI_THEFT])))
        )
        self.assertFalse(st.plug_and_charge)

        self.assertTrue(
            st.apply_dp(DPMessage(DP_THREE_PHASE, struct.pack(">HHH", 240, 10, 2400)))
        )
        self.assertEqual(st.voltage_v, 240.0)
        self.assertEqual(st.current_amps, 10.0)
        self.assertEqual(st.power_kw, 2.4)
        self.assertTrue(st.plugged)
        self.assertTrue(st.charging)


def _telemetry(
    *,
    energy_wh: float,
    duration_sec: int,
    plugged: bool,
    charging: bool,
    status: int = 3,
) -> ChargerState:
    return ChargerState(
        connected=True,
        has_telemetry=True,
        plugged=plugged,
        charging=charging,
        energy_wh=energy_wh,
        duration_sec=duration_sec,
        status=status,
    )


class TestTotalEnergyTracker(unittest.TestCase):
    def test_continuous_session_does_not_reset(self) -> None:
        """Charging 10 kWh for 10000s then 11 kWh for 11000s stays 11 kWh."""
        tracker = TotalEnergyTracker()
        # Start of session at 0 Wh / 0 s.
        tracker.update(_telemetry(energy_wh=0, duration_sec=0, plugged=True, charging=True))
        self.assertEqual(tracker.total_kwh, 0.0)

        # 10 kWh delivered over 10000s.
        self.assertTrue(
            tracker.update(
                _telemetry(energy_wh=10000, duration_sec=10000, plugged=True, charging=True)
            )
        )
        self.assertEqual(tracker.total_kwh, 10.0)

        # Later 11 kWh over 11000s (same session, still plugged) -> +1 kWh, no reset.
        self.assertTrue(
            tracker.update(
                _telemetry(energy_wh=11000, duration_sec=11000, plugged=True, charging=True)
            )
        )
        self.assertEqual(tracker.total_kwh, 11.0)

    def test_unplug_between_sessions_accumulates_full_new_session(self) -> None:
        """Charging 10 kWh (10000s), unplugging, then 11 kWh (11000s) totals 21 kWh."""
        tracker = TotalEnergyTracker()
        tracker.update(_telemetry(energy_wh=0, duration_sec=0, plugged=True, charging=True))
        tracker.update(
            _telemetry(energy_wh=10000, duration_sec=10000, plugged=True, charging=True)
        )
        self.assertEqual(tracker.total_kwh, 10.0)

        # Unplugged: charger still broadcasts frozen 10000 Wh / 10000s.
        self.assertFalse(
            tracker.update(
                _telemetry(
                    energy_wh=10000,
                    duration_sec=10000,
                    plugged=False,
                    charging=False,
                    status=1,
                )
            )
        )
        self.assertEqual(tracker.total_kwh, 10.0)
        self.assertTrue(tracker.was_unplugged)

        # Plugged back in waiting to charge (status=2) still holding frozen 10000 Wh -> no double-count.
        self.assertFalse(
            tracker.update(
                _telemetry(
                    energy_wh=10000,
                    duration_sec=10000,
                    plugged=True,
                    charging=False,
                    status=2,
                )
            )
        )
        self.assertEqual(tracker.total_kwh, 10.0)

        # Next session observed at 11 kWh / 11000s (even if BLE missed 0) -> full +11 kWh = 21 kWh.
        self.assertTrue(
            tracker.update(
                _telemetry(energy_wh=11000, duration_sec=11000, plugged=True, charging=True)
            )
        )
        self.assertEqual(tracker.total_kwh, 21.0)
        self.assertFalse(tracker.was_unplugged)

        # Continuing the second session adds only the delta (+1 kWh -> 22 kWh).
        self.assertTrue(
            tracker.update(
                _telemetry(energy_wh=12000, duration_sec=12000, plugged=True, charging=True)
            )
        )
        self.assertEqual(tracker.total_kwh, 22.0)

    def test_duration_drop_without_unplug_resets_session(self) -> None:
        """If charge duration drops while charging (even if energy is higher), start new session."""
        tracker = TotalEnergyTracker()
        tracker.update(_telemetry(energy_wh=0, duration_sec=0, plugged=True, charging=True))
        tracker.update(
            _telemetry(energy_wh=10000, duration_sec=10000, plugged=True, charging=True)
        )
        self.assertEqual(tracker.total_kwh, 10.0)

        # Stopped and restarted without unplugging; reconnects at 11000 Wh with lower duration 5000s.
        self.assertTrue(
            tracker.update(
                _telemetry(energy_wh=11000, duration_sec=5000, plugged=True, charging=True)
            )
        )
        self.assertEqual(tracker.total_kwh, 21.0)

    def test_energy_drop_without_unplug_resets_session(self) -> None:
        """If energy delivered drops below previous session watermark, start new session."""
        tracker = TotalEnergyTracker()
        tracker.update(_telemetry(energy_wh=0, duration_sec=0, plugged=True, charging=True))
        tracker.update(
            _telemetry(energy_wh=10000, duration_sec=10000, plugged=True, charging=True)
        )

        # Normal restart: charger emits 0 Wh / 0 s when new session starts, then ticks up live.
        self.assertFalse(
            tracker.update(
                _telemetry(energy_wh=0, duration_sec=0, plugged=True, charging=True)
            )
        )
        self.assertEqual(tracker.total_kwh, 10.0)

        self.assertTrue(
            tracker.update(
                _telemetry(energy_wh=5000, duration_sec=6000, plugged=True, charging=True)
            )
        )
        self.assertEqual(tracker.total_kwh, 15.0)

        # Missed zero on next session: energy drops directly below 5000 Wh even with higher duration.
        self.assertTrue(
            tracker.update(
                _telemetry(energy_wh=2000, duration_sec=12000, plugged=True, charging=True)
            )
        )
        self.assertEqual(tracker.total_kwh, 17.0)

    def test_idle_glitches_and_initial_baseline_never_double_count(self) -> None:
        """Fresh install while idle, idle 0 Wh glitch, and idle duration countdown do not add energy."""
        tracker = TotalEnergyTracker()
        # First packet ever: idle charger still showing 3146 Wh from an old session.
        tracker.update(
            _telemetry(
                energy_wh=3146,
                duration_sec=8100,
                plugged=False,
                charging=False,
                status=1,
            )
        )
        self.assertTrue(tracker.initialized)
        self.assertEqual(tracker.total_kwh, 0.0)

        # Transient 0 Wh glitch while not charging must not reset baseline.
        self.assertFalse(
            tracker.update(
                _telemetry(
                    energy_wh=0,
                    duration_sec=0,
                    plugged=False,
                    charging=False,
                    status=1,
                )
            )
        )
        self.assertFalse(
            tracker.update(
                _telemetry(
                    energy_wh=3146,
                    duration_sec=8100,
                    plugged=False,
                    charging=False,
                    status=1,
                )
            )
        )
        self.assertEqual(tracker.total_kwh, 0.0)

        # Idle timer countdown (duration drops while waiting, energy frozen at 3146) must not add.
        self.assertFalse(
            tracker.update(
                _telemetry(
                    energy_wh=3146,
                    duration_sec=3600,
                    plugged=True,
                    charging=False,
                    status=2,
                )
            )
        )
        self.assertEqual(tracker.total_kwh, 0.0)

    def test_round_trip_serialization(self) -> None:
        tracker = TotalEnergyTracker(
            total_wh=21000.0,
            last_session_wh=11000.0,
            last_duration_sec=11000,
            was_unplugged=True,
        )
        restored = TotalEnergyTracker.from_dict(tracker.as_dict())
        self.assertEqual(restored, tracker)
        self.assertEqual(TotalEnergyTracker.from_dict(None), TotalEnergyTracker())


if __name__ == "__main__":
    unittest.main()
