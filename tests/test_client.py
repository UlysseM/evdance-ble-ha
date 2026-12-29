"""Async unit tests for EvdanceClient with a fake BleakClient."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Callable
import unittest

from tests.ha_stubs import install_stubs

install_stubs()

from bleak.backends.characteristic import BleakGATTCharacteristic  # noqa: E402
from bleak.backends.device import BLEDevice  # noqa: E402
from bleak.exc import BleakError  # noqa: E402

from custom_components.evdance_ble.client import (  # noqa: E402
    EvdanceClient,
    is_connect_abort_error,
    is_link_lost_write_error,
)
from custom_components.evdance_ble.const import (  # noqa: E402
    DEFAULT_CHAR_UUID,
    SERVICE_UUID,
    usable_device_name,
)
from custom_components.evdance_ble.protocol import (  # noqa: E402
    MSG_TYPE_AUTH_REQ,
    MSG_TYPE_AUTH_RESP,
    MSG_TYPE_CONNECT_STATUS,
    MSG_TYPE_PROPERTY_JSON1,
    ProtocolMessage,
    build_ack,
    build_set_max_current,
    build_set_plug_and_charge,
    build_start_charging,
    build_stop_charging,
    decode_frame,
    encode_frame,
)
from custom_components.evdance_ble.state import ChargerState  # noqa: E402


@dataclass
class _FakeService:
    uuid: str
    characteristics: list[BleakGATTCharacteristic] = field(default_factory=list)


class _FakeBleakClient:
    last_instance: _FakeBleakClient | None = None
    fail_start_notify: bool = False
    write_error: Exception | None = None

    def __init__(
        self,
        device: BLEDevice,
        *,
        disconnected_callback: Callable[[Any], None] | None = None,
        **kwargs: Any,
    ) -> None:
        self.device = device
        self.disconnected_callback = disconnected_callback
        self.is_connected = False
        self.services = [
            _FakeService(
                uuid="00001800-0000-1000-8000-00805f9b34fb",
                characteristics=[
                    BleakGATTCharacteristic(
                        uuid="00002a00-0000-1000-8000-00805f9b34fb",
                        properties=["read"],
                    )
                ],
            ),
            _FakeService(
                uuid=SERVICE_UUID,
                characteristics=[
                    BleakGATTCharacteristic(
                        uuid=DEFAULT_CHAR_UUID,
                        properties=["notify", "write-without-response"],
                    )
                ],
            ),
        ]
        self.notify_cb: Callable[[Any, bytearray], None] | None = None
        self.writes: list[tuple[str, bytes, bool]] = []
        self.cache_cleared = False
        self.stopped_notify = False
        _FakeBleakClient.last_instance = self

    async def connect(self) -> None:
        self.is_connected = True

    async def start_notify(
        self, char: BleakGATTCharacteristic, cb: Callable[[Any, bytearray], None]
    ) -> None:
        if self.fail_start_notify:
            raise BleakError("characteristic not found")
        self.notify_cb = cb

    async def stop_notify(self, char: BleakGATTCharacteristic) -> None:
        self.stopped_notify = True
        self.notify_cb = None

    async def write_gatt_char(
        self, char: BleakGATTCharacteristic, data: bytes, response: bool = False
    ) -> None:
        if self.write_error is not None:
            raise self.write_error
        self.writes.append((char.uuid, bytes(data), response))

    async def disconnect(self) -> None:
        self.is_connected = False

    async def clear_cache(self) -> None:
        self.cache_cleared = True

    def emit_notify(self, data: bytes) -> None:
        assert self.notify_cb is not None
        self.notify_cb(self.services[1].characteristics[0], bytearray(data))

    def trigger_disconnect(self) -> None:
        self.is_connected = False
        if self.disconnected_callback is not None:
            self.disconnected_callback(self)


class TestEvdanceClient(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        _FakeBleakClient.last_instance = None
        _FakeBleakClient.fail_start_notify = False
        _FakeBleakClient.write_error = None

    def test_helper_predicates(self) -> None:
        self.assertIsNone(usable_device_name("AA-BB-CC-DD-EE-FF", "AA:BB:CC:DD:EE:FF"))
        self.assertIsNone(usable_device_name("", "AA:BB:CC:DD:EE:FF"))
        self.assertEqual(
            usable_device_name("EVDANCE0000000000000", "AA:BB:CC:DD:EE:FF"),
            "EVDANCE0000000000000",
        )
        self.assertTrue(
            is_connect_abort_error(BleakError("le-connection-abort-by-local"))
        )
        self.assertFalse(is_connect_abort_error(BleakError("timed out")))
        self.assertTrue(
            is_link_lost_write_error(BleakError("org.bluez.Error.NotConnected"))
        )
        self.assertFalse(
            is_link_lost_write_error(BleakError("org.bluez.Error.InProgress"))
        )

    async def test_handshake_telemetry_and_commands(self) -> None:
        observed: list[ChargerState] = []
        client = EvdanceClient(
            address="AA:BB:CC:DD:EE:FF",
            device_name="EVDANCE0000000000000",
            on_state_change=observed.append,
            client_class=_FakeBleakClient,  # type: ignore[arg-type]
        )

        # Simulate BlueZ omitting LocalName by giving MAC-formatted name.
        await client.async_connect(
            BLEDevice(address="AA:BB:CC:DD:EE:FF", name="AA-BB-CC-DD-EE-FF")
        )
        fake = _FakeBleakClient.last_instance
        assert fake is not None
        self.assertEqual(client.connected_name, "EVDANCE0000000000000")
        self.assertEqual(len(observed), 1)
        self.assertTrue(observed[0].connected)
        self.assertFalse(observed[0].has_telemetry)

        # Charger sends fragmented 0x0E AuthReq -> client replies with 0x0D AuthResp.
        auth_req = encode_frame(ProtocolMessage(MSG_TYPE_AUTH_REQ, 0x00, b""))
        fake.emit_notify(auth_req[:3])
        fake.emit_notify(auth_req[3:])
        await asyncio.sleep(0)

        self.assertEqual(len(fake.writes), 1)
        char_uuid, frame, with_resp = fake.writes[0]
        self.assertEqual(char_uuid, DEFAULT_CHAR_UUID)
        self.assertFalse(with_resp)
        auth_resp = decode_frame(frame)
        self.assertEqual(auth_resp.msg_type, MSG_TYPE_AUTH_RESP)
        self.assertIn(b"EVDANCE0000000000000", auth_resp.payload)

        # Charger sends 0x02 ConnectStatus -> client replies with 0xFA ACK.
        fake.emit_notify(
            encode_frame(ProtocolMessage(MSG_TYPE_CONNECT_STATUS, 0x00, b"\x01"))
        )
        await asyncio.sleep(0)
        self.assertEqual(fake.writes[1][1], build_ack(MSG_TYPE_CONNECT_STATUS))

        # Charger sends 0xFC PropertyJSON telemetry -> state emitted once.
        prop = encode_frame(
            ProtocolMessage(
                MSG_TYPE_PROPERTY_JSON1,
                0x6C,
                b'{"voltage":240,"current":12,"status":3,"temper":31,"kw":2880,"kwh":43,"mtp":1,"hour":0,"minute":5,"setcurrent":16}',
            )
        )
        fake.emit_notify(prop)
        self.assertEqual(len(observed), 2)
        self.assertTrue(observed[1].has_telemetry)
        self.assertTrue(observed[1].charging)
        self.assertEqual(observed[1].power_kw, 2.88)
        self.assertEqual(observed[1].energy_wh, 43.0)

        # Duplicate telemetry should not emit redundant updates.
        fake.emit_notify(prop)
        self.assertEqual(len(observed), 2)

        # Control commands.
        await client.async_start_charging()
        await client.async_stop_charging()
        await client.async_set_max_current(10)
        await client.async_set_plug_and_charge(False)

        self.assertEqual(fake.writes[2][1], build_start_charging())
        self.assertEqual(fake.writes[3][1], build_stop_charging())
        self.assertEqual(fake.writes[4][1], build_set_max_current(10))
        self.assertEqual(fake.writes[5][1], build_set_plug_and_charge(False))

        # Out-of-range amps rejected.
        for bad_amps in (0, 5, 17):
            with self.assertRaises(ValueError):
                await client.async_set_max_current(bad_amps)

        # Unexpected disconnect signals disconnect_event.
        self.assertFalse(client.disconnect_event.is_set())
        fake.trigger_disconnect()
        self.assertTrue(client.disconnect_event.is_set())
        self.assertEqual(client.disconnect_reason, "bleak_disconnected_callback")

        await client.async_disconnect()
        self.assertFalse(client.state.connected)
        self.assertFalse(client.state.has_telemetry)

    async def test_clears_cache_when_start_notify_fails(self) -> None:
        _FakeBleakClient.fail_start_notify = True
        client = EvdanceClient(
            address="AA:BB:CC:DD:EE:FF",
            device_name="EVDANCE0000000000000",
            client_class=_FakeBleakClient,  # type: ignore[arg-type]
        )
        with self.assertRaises(BleakError):
            await client.async_connect(
                BLEDevice(address="AA:BB:CC:DD:EE:FF", name="EVDANCE0000000000000")
            )
        fake = _FakeBleakClient.last_instance
        assert fake is not None
        self.assertTrue(fake.cache_cleared)
        self.assertFalse(client.is_connected)

    async def test_link_lost_write_triggers_disconnect_event(self) -> None:
        client = EvdanceClient(
            address="AA:BB:CC:DD:EE:FF",
            device_name="EVDANCE0000000000000",
            client_class=_FakeBleakClient,  # type: ignore[arg-type]
        )
        await client.async_connect(
            BLEDevice(address="AA:BB:CC:DD:EE:FF", name="EVDANCE0000000000000")
        )
        _FakeBleakClient.write_error = BleakError("org.bluez.Error.NotConnected")
        with self.assertRaises(BleakError):
            await client.async_stop_charging()
        self.assertTrue(client.disconnect_event.is_set())
        self.assertIn("write_error", client.disconnect_reason)
        await client.async_disconnect()


if __name__ == "__main__":
    unittest.main()
