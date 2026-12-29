"""Unit tests for Home Assistant integration wiring, config flow, entities, and metadata."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import struct
import tomllib
import unittest
from unittest.mock import AsyncMock, patch

from tests.ha_stubs import install_stubs

install_stubs()

from bleak.backends.device import BLEDevice  # noqa: E402
from bleak.exc import BleakError  # noqa: E402
from homeassistant.components import bluetooth  # noqa: E402
from homeassistant.components.bluetooth import (  # noqa: E402
    BluetoothChange,
    BluetoothServiceInfoBleak,
)
from homeassistant.config_entries import AbortFlow, ConfigEntry  # noqa: E402
from homeassistant.const import CONF_ADDRESS  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402

from custom_components.evdance_ble import (  # noqa: E402
    PLATFORMS,
    async_setup_entry,
    async_unload_entry,
)
from custom_components.evdance_ble.binary_sensor import (  # noqa: E402
    BINARY_SENSORS,
    EvdanceBinarySensor,
)
from custom_components.evdance_ble.config_flow import (  # noqa: E402
    _MANUAL_OPTION,
    EvdanceConfigFlow,
)
from custom_components.evdance_ble.const import (  # noqa: E402
    CONF_DEVICE_NAME,
    DOMAIN,
    SERVICE_UUID,
)
from custom_components.evdance_ble.coordinator import (  # noqa: E402
    EvdanceCoordinator,
    next_backoff,
)
from custom_components.evdance_ble.diagnostics import (  # noqa: E402
    async_get_config_entry_diagnostics,
)
from custom_components.evdance_ble.number import (  # noqa: E402
    MAX_CURRENT_DESCRIPTION,
    EvdanceMaxCurrentNumber,
)
from custom_components.evdance_ble.sensor import (  # noqa: E402
    SENSORS,
    TOTAL_ENERGY_DESCRIPTION,
    EvdanceSensor,
    EvdanceTotalEnergySensor,
    async_setup_entry as async_setup_sensor_entry,
)
from custom_components.evdance_ble.state import STATUS_OPTIONS, ChargerState  # noqa: E402
from custom_components.evdance_ble.switch import SWITCHES, EvdanceSwitch  # noqa: E402

COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent / "custom_components" / "evdance_ble"
)


class TestMetadataAndTranslations(unittest.TestCase):
    def test_manifest_hassfest_ordering_and_fields(self) -> None:
        manifest = json.loads((COMPONENT_DIR / "manifest.json").read_text())
        keys = list(manifest.keys())
        self.assertEqual(keys[:2], ["domain", "name"])
        self.assertEqual(keys[2:], sorted(keys[2:]))
        self.assertEqual(manifest["domain"], DOMAIN)
        self.assertTrue(manifest["config_flow"])
        self.assertIn("bluetooth_adapters", manifest["dependencies"])
        self.assertEqual(manifest["iot_class"], "local_push")
        self.assertTrue(manifest["bluetooth"])

    def test_hacs_json(self) -> None:
        hacs = json.loads((COMPONENT_DIR.parent.parent / "hacs.json").read_text())
        self.assertIn("name", hacs)

    def test_pyproject_version_matches_manifest(self) -> None:
        manifest = json.loads((COMPONENT_DIR / "manifest.json").read_text())
        pyproject = tomllib.loads(
            (COMPONENT_DIR.parent.parent / "pyproject.toml").read_text()
        )
        self.assertEqual(pyproject["project"]["version"], manifest["version"])

    def test_strings_and_translations_cover_all_entities_and_statuses(self) -> None:
        strings = json.loads((COMPONENT_DIR / "strings.json").read_text())
        en = json.loads((COMPONENT_DIR / "translations" / "en.json").read_text())
        self.assertEqual(strings, en)

        entity_strings = strings["entity"]
        for desc in BINARY_SENSORS:
            self.assertIn(desc.translation_key, entity_strings["binary_sensor"])
        for desc in SENSORS:
            self.assertIn(desc.translation_key, entity_strings["sensor"])
        self.assertIn(
            TOTAL_ENERGY_DESCRIPTION.translation_key, entity_strings["sensor"]
        )
        for desc in SWITCHES:
            self.assertIn(desc.translation_key, entity_strings["switch"])
        self.assertIn(
            MAX_CURRENT_DESCRIPTION.translation_key, entity_strings["number"]
        )

        status_states = entity_strings["sensor"]["status"]["state"]
        for option in STATUS_OPTIONS:
            self.assertIn(option, status_states)

    def test_brand_assets_exist_and_match_ha_dimensions(self) -> None:
        brand_dir = COMPONENT_DIR / "brand"
        expected_icons = {
            "icon.png": (256, 256),
            "icon@2x.png": (512, 512),
            "dark_icon.png": (256, 256),
            "dark_icon@2x.png": (512, 512),
        }
        for filename, expected_size in expected_icons.items():
            data = (brand_dir / filename).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            width, height = struct.unpack(">II", data[16:24])
            self.assertEqual((width, height), expected_size, filename)

        for filename, (min_short, max_short) in (
            ("logo.png", (128, 256)),
            ("dark_logo.png", (128, 256)),
            ("logo@2x.png", (256, 512)),
            ("dark_logo@2x.png", (256, 512)),
        ):
            data = (brand_dir / filename).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            width, height = struct.unpack(">II", data[16:24])
            shortest = min(width, height)
            self.assertGreaterEqual(shortest, min_short, filename)
            self.assertLessEqual(shortest, max_short, filename)


class TestConfigFlow(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        bluetooth._discovered_infos.clear()

    async def test_bluetooth_discovery_and_confirm(self) -> None:
        flow = EvdanceConfigFlow()
        flow.hass = HomeAssistant()
        info = BluetoothServiceInfoBleak(
            name="EVDANCE0000000000000",
            address="AA:BB:CC:DD:EE:FF",
            rssi=-62,
            service_uuids=[SERVICE_UUID],
            connectable=True,
        )

        res = await flow.async_step_bluetooth(info)
        self.assertEqual(res["type"], "form")
        self.assertEqual(res["step_id"], "bluetooth_confirm")

        created = await flow.async_step_bluetooth_confirm(user_input={})
        self.assertEqual(created["type"], "create_entry")
        self.assertEqual(created["title"], "EVDANCE0000000000000")
        self.assertEqual(
            created["data"],
            {
                CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
                CONF_DEVICE_NAME: "EVDANCE0000000000000",
            },
        )

    async def test_user_flow_orders_likely_evdance_first(self) -> None:
        bluetooth._discovered_infos.extend(
            [
                BluetoothServiceInfoBleak(
                    name="OtherSensor", address="11:22:33:44:55:66", rssi=-40
                ),
                BluetoothServiceInfoBleak(
                    name="ACS1605UTEST00000001", address="AA:BB:CC:DD:EE:FF", rssi=-75
                ),
            ]
        )
        flow = EvdanceConfigFlow()
        flow.hass = HomeAssistant()

        form = await flow.async_step_user()
        self.assertEqual(form["step_id"], "user")
        schema = form["data_schema"]
        options = next(iter(schema.values()))
        keys = list(options.keys())
        self.assertEqual(keys[0], "AA:BB:CC:DD:EE:FF")
        self.assertEqual(keys[1], "11:22:33:44:55:66")
        self.assertEqual(keys[-1], _MANUAL_OPTION)

        created = await flow.async_step_user({CONF_ADDRESS: "AA:BB:CC:DD:EE:FF"})
        self.assertEqual(created["type"], "create_entry")
        self.assertEqual(created["data"][CONF_DEVICE_NAME], "ACS1605UTEST00000001")

    async def test_manual_flow_validation_and_dedup(self) -> None:
        flow = EvdanceConfigFlow()
        flow.hass = HomeAssistant()

        # No discovered devices -> redirects to manual step.
        form = await flow.async_step_user()
        self.assertEqual(form["step_id"], "manual")

        bad = await flow.async_step_manual({CONF_ADDRESS: "not-a-mac"})
        self.assertEqual(bad["errors"], {CONF_ADDRESS: "invalid_address"})

        good = await flow.async_step_manual(
            {
                CONF_ADDRESS: "aa-bb-cc-dd-ee-ff",
                CONF_DEVICE_NAME: "EVDANCE0000000000000",
            }
        )
        self.assertEqual(good["type"], "create_entry")
        self.assertEqual(good["data"][CONF_ADDRESS], "AA:BB:CC:DD:EE:FF")

        # Duplicate MAC aborts cleanly.
        flow._configured_ids.add("aa:bb:cc:dd:ee:ff")
        with self.assertRaises(AbortFlow) as ctx:
            await flow.async_step_manual({CONF_ADDRESS: "AA:BB:CC:DD:EE:FF"})
        self.assertEqual(ctx.exception.reason, "already_configured")


class TestEntitiesAndCoordinator(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        bluetooth._ble_devices.clear()
        bluetooth._callbacks.clear()

    def test_backoff_progression(self) -> None:
        b = next_backoff(5.0, 5.0, 30.0)
        self.assertEqual(b, 10.0)
        b = next_backoff(b, 5.0, 30.0)
        self.assertEqual(b, 20.0)
        b = next_backoff(b, 5.0, 30.0)
        self.assertEqual(b, 30.0)
        self.assertEqual(next_backoff(b, 5.0, 30.0), 30.0)

    async def test_entities_availability_and_controls(self) -> None:
        hass = HomeAssistant()
        entry = ConfigEntry(
            title="EVDANCE0000000000000",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
                CONF_DEVICE_NAME: "EVDANCE0000000000000",
            },
        )
        coord = EvdanceCoordinator(hass, entry)
        entry.runtime_data = coord

        bin_sensors = {
            d.key: EvdanceBinarySensor(coord, d) for d in BINARY_SENSORS
        }
        sensors = {d.key: EvdanceSensor(coord, d) for d in SENSORS}
        switches = {d.key: EvdanceSwitch(coord, d) for d in SWITCHES}
        max_cur = EvdanceMaxCurrentNumber(coord)

        # Before BLE connects: only ble_connected is available (reporting False).
        self.assertTrue(bin_sensors["ble_connected"].available)
        self.assertFalse(bin_sensors["ble_connected"].is_on)
        self.assertFalse(bin_sensors["plugged_in"].available)
        self.assertFalse(sensors["energy"].available)
        self.assertFalse(switches["charging_control"].available)
        self.assertFalse(max_cur.available)

        # Connected but before first telemetry: still unavailable (prevents 0 Wh drops).
        coord.async_set_updated_data(ChargerState(connected=True, has_telemetry=False))
        self.assertTrue(bin_sensors["ble_connected"].is_on)
        self.assertFalse(sensors["energy"].available)

        # Telemetry arrives -> all 14 entities available with live values.
        coord.async_set_updated_data(
            ChargerState(
                connected=True,
                has_telemetry=True,
                plugged=True,
                charging=True,
                charge_complete=False,
                plug_and_charge=True,
                current_amps=15.0,
                max_current_amps=16,
                energy_wh=43.0,
                voltage_v=239.0,
                power_kw=3.585,
                temperature_c=32.0,
                duration_sec=600,
                status=3,
                working_mode=1,
            )
        )
        self.assertTrue(sensors["energy"].available)
        self.assertEqual(sensors["energy"].native_value, 43.0)
        self.assertEqual(sensors["power"].native_value, 3.585)
        self.assertEqual(sensors["status"].native_value, "charging")
        self.assertEqual(sensors["status"].extra_state_attributes, {"status_code": 3})
        self.assertTrue(bin_sensors["plugged_in"].is_on)
        self.assertTrue(bin_sensors["charging"].is_on)
        self.assertFalse(bin_sensors["charge_complete"].is_on)
        self.assertTrue(switches["charging_control"].is_on)
        self.assertTrue(switches["plug_and_charge"].is_on)
        self.assertEqual(max_cur.native_value, 16.0)

        # Verify switch and number delegate to coordinator/client.
        with (
            patch.object(coord.client, "async_start_charging", new=AsyncMock()) as m_start,
            patch.object(coord.client, "async_stop_charging", new=AsyncMock()) as m_stop,
            patch.object(coord.client, "async_set_plug_and_charge", new=AsyncMock()) as m_pnc,
            patch.object(coord.client, "async_set_max_current", new=AsyncMock()) as m_amp,
        ):
            await switches["charging_control"].async_turn_on()
            await switches["charging_control"].async_turn_off()
            await switches["plug_and_charge"].async_turn_off()
            await max_cur.async_set_native_value(12.0)

            m_start.assert_awaited_once()
            m_stop.assert_awaited_once()
            m_pnc.assert_awaited_once_with(False)
            m_amp.assert_awaited_once_with(12)

        # BleakError wraps into HomeAssistantError for UI feedback.
        with patch.object(
            coord.client,
            "async_start_charging",
            new=AsyncMock(side_effect=BleakError("not connected")),
        ):
            with self.assertRaises(HomeAssistantError):
                await switches["charging_control"].async_turn_on()

        # Diagnostics redact sensitive address/device name.
        diag = await async_get_config_entry_diagnostics(hass, entry)
        self.assertEqual(diag["entry"][CONF_ADDRESS], "**REDACTED**")
        self.assertEqual(diag["entry"][CONF_DEVICE_NAME], "**REDACTED**")
        self.assertEqual(diag["state"]["status_name"], "charging")

    async def test_setup_unload_and_advertisement_wakeup(self) -> None:
        hass = HomeAssistant()
        entry = ConfigEntry(
            title="EVDANCE0000000000000",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
                CONF_DEVICE_NAME: "EVDANCE0000000000000",
            },
        )
        connected_event = asyncio.Event()

        async def _fake_connect(dev: BLEDevice) -> None:
            connected_event.set()

        with patch(
            "custom_components.evdance_ble.client.EvdanceClient.async_connect",
            new=AsyncMock(side_effect=_fake_connect),
        ):
            ok = await async_setup_entry(hass, entry)
            self.assertTrue(ok)
            self.assertEqual(hass.config_entries.forwarded[0][1], PLATFORMS)
            self.assertEqual(len(bluetooth._callbacks), 1)

            # Device appears via HA Bluetooth advertisement callback.
            dev = BLEDevice(address="AA:BB:CC:DD:EE:FF", name="EVDANCE0000000000000")
            bluetooth._ble_devices["AA:BB:CC:DD:EE:FF"] = dev
            cb, _matcher = bluetooth._callbacks[0]
            cb(
                BluetoothServiceInfoBleak(
                    name="EVDANCE0000000000000", address="AA:BB:CC:DD:EE:FF", device=dev
                ),
                BluetoothChange.ADVERTISEMENT,
            )
            await asyncio.wait_for(connected_event.wait(), timeout=2.0)

            unloaded = await async_unload_entry(hass, entry)
            self.assertTrue(unloaded)
            self.assertEqual(len(bluetooth._callbacks), 0)

    async def test_watchdog_triggers_reconnect_on_stalled_telemetry(self) -> None:
        hass = HomeAssistant()
        entry = ConfigEntry(
            title="EVDANCE0000000000000",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
                CONF_DEVICE_NAME: "EVDANCE0000000000000",
            },
        )
        coord = EvdanceCoordinator(
            hass,
            entry,
            watchdog_timeout=0.05,
            watchdog_interval=0.02,
            reconnect_delay=0.02,
            max_reconnect_delay=0.05,
        )
        dev = BLEDevice(address="AA:BB:CC:DD:EE:FF", name="EVDANCE0000000000000")
        bluetooth._ble_devices["AA:BB:CC:DD:EE:FF"] = dev

        connect_calls = 0
        reconnected = asyncio.Event()

        async def _fake_connect(_dev: BLEDevice) -> None:
            nonlocal connect_calls
            connect_calls += 1
            if connect_calls >= 2:
                reconnected.set()

        with (
            patch.object(
                coord.client, "async_connect", new=AsyncMock(side_effect=_fake_connect)
            ),
            patch.object(coord.client, "async_disconnect", new=AsyncMock()),
        ):
            coord.async_start()
            await asyncio.wait_for(reconnected.wait(), timeout=2.0)
            await coord.async_stop()

        self.assertGreaterEqual(connect_calls, 2)

    async def test_total_energy_sensor_live_updates_and_ha_restart_restore(self) -> None:
        hass = HomeAssistant()
        entry = ConfigEntry(
            title="EVDANCE0000000000000",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
                CONF_DEVICE_NAME: "EVDANCE0000000000000",
            },
        )
        coord = EvdanceCoordinator(hass, entry)
        entry.runtime_data = coord
        added: list[object] = []
        await async_setup_sensor_entry(hass, entry, added.extend)
        self.assertEqual(len(added), len(SENSORS) + 1)
        sensor = next(e for e in added if isinstance(e, EvdanceTotalEnergySensor))
        await sensor.async_added_to_hass()

        # Unavailable until first telemetry arrives on a fresh install.
        self.assertFalse(sensor.available)
        self.assertIsNone(sensor.native_value)

        # Session 1: 0 -> 10 kWh (10000s) -> 11 kWh (11000s), no unplug -> stays 11.0 kWh.
        coord.async_set_updated_data(
            ChargerState(
                connected=True,
                has_telemetry=True,
                plugged=True,
                charging=True,
                energy_wh=0.0,
                duration_sec=0,
                status=3,
            )
        )
        self.assertTrue(sensor.available)
        self.assertEqual(sensor.native_value, 0.0)

        coord.async_set_updated_data(
            ChargerState(
                connected=True,
                has_telemetry=True,
                plugged=True,
                charging=True,
                energy_wh=10000.0,
                duration_sec=10000,
                status=3,
            )
        )
        self.assertEqual(sensor.native_value, 10.0)

        coord.async_set_updated_data(
            ChargerState(
                connected=True,
                has_telemetry=True,
                plugged=True,
                charging=True,
                energy_wh=11000.0,
                duration_sec=11000,
                status=3,
            )
        )
        self.assertEqual(sensor.native_value, 11.0)

        # Unplug before simulated HA restart.
        coord.async_set_updated_data(
            ChargerState(
                connected=True,
                has_telemetry=True,
                plugged=False,
                charging=False,
                energy_wh=11000.0,
                duration_sec=11000,
                status=1,
            )
        )
        saved_extra = sensor.extra_restore_state_data

        # Simulate HA restart with a fresh coordinator and restored sensor entity.
        coord2 = EvdanceCoordinator(hass, entry)
        restored_sensor = EvdanceTotalEnergySensor(coord2)
        restored_sensor._restored_extra_data = saved_extra
        await restored_sensor.async_added_to_hass()

        # Restored total is immediately available even before BLE reconnects.
        self.assertTrue(restored_sensor.available)
        self.assertEqual(restored_sensor.native_value, 11.0)

        # Charger reconnects still showing frozen 11000 Wh while unplugged -> no double-count.
        coord2.async_set_updated_data(
            ChargerState(
                connected=True,
                has_telemetry=True,
                plugged=False,
                charging=False,
                energy_wh=11000.0,
                duration_sec=11000,
                status=1,
            )
        )
        self.assertEqual(restored_sensor.native_value, 11.0)

        # Next session delivers 10 kWh after unplug -> total becomes 21.0 kWh.
        coord2.async_set_updated_data(
            ChargerState(
                connected=True,
                has_telemetry=True,
                plugged=True,
                charging=True,
                energy_wh=10000.0,
                duration_sec=10000,
                status=3,
            )
        )
        self.assertEqual(restored_sensor.native_value, 21.0)


if __name__ == "__main__":
    unittest.main()
