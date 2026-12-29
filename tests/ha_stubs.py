"""Minimal Home Assistant, Bleak, and Voluptuous stubs for running unit tests offline."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
import importlib
import sys
import types
from typing import Any, Callable, Generic, TypeVar

_T = TypeVar("_T")


def _ensure_pkg(name: str) -> types.ModuleType:
    mod = sys.modules.get(name)
    if mod is None:
        mod = types.ModuleType(name)
        mod.__path__ = []  # type: ignore[attr-defined]
        sys.modules[name] = mod
    if "." in name:
        parent_name, attr = name.rsplit(".", 1)
        parent = _ensure_pkg(parent_name)
        setattr(parent, attr, mod)
    return mod


def _ensure_mod(name: str) -> types.ModuleType:
    mod = sys.modules.get(name)
    if mod is None:
        mod = types.ModuleType(name)
        sys.modules[name] = mod
    if "." in name:
        parent_name, attr = name.rsplit(".", 1)
        parent = _ensure_pkg(parent_name)
        setattr(parent, attr, mod)
    return mod


def install_stubs() -> None:
    """Install lightweight stubs for bleak, bleak_retry_connector, voluptuous, and homeassistant."""
    if "homeassistant" in sys.modules:
        return

    # --- voluptuous ---
    vol = _ensure_mod("voluptuous")

    class _Marker:
        def __init__(self, key: Any, default: Any = None) -> None:
            self.schema = key
            self.default = default

    vol.Required = _Marker  # type: ignore[attr-defined]
    vol.Optional = _Marker  # type: ignore[attr-defined]
    vol.In = lambda container: container  # type: ignore[attr-defined]
    vol.Schema = lambda schema: schema  # type: ignore[attr-defined]

    # --- bleak ---
    bleak_exc = _ensure_mod("bleak.exc")

    class BleakError(Exception):
        pass

    bleak_exc.BleakError = BleakError  # type: ignore[attr-defined]

    bleak_char = _ensure_mod("bleak.backends.characteristic")

    @dataclass
    class BleakGATTCharacteristic:
        uuid: str
        properties: list[str] = field(default_factory=list)

    bleak_char.BleakGATTCharacteristic = BleakGATTCharacteristic  # type: ignore[attr-defined]

    bleak_dev = _ensure_mod("bleak.backends.device")

    @dataclass
    class BLEDevice:
        address: str
        name: str | None = None

    bleak_dev.BLEDevice = BLEDevice  # type: ignore[attr-defined]

    # --- bleak_retry_connector ---
    brc = _ensure_mod("bleak_retry_connector")

    class BleakClientWithServiceCache:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.is_connected = False
            self.services: list[Any] = []

        async def start_notify(self, char: Any, callback: Any) -> None:
            raise NotImplementedError

        async def stop_notify(self, char: Any) -> None:
            raise NotImplementedError

        async def write_gatt_char(
            self, char: Any, data: bytes, response: bool = False
        ) -> None:
            raise NotImplementedError

        async def disconnect(self) -> None:
            self.is_connected = False

        async def clear_cache(self) -> None:
            pass

    async def establish_connection(
        client_class: type[Any],
        device: Any,
        name: str,
        disconnected_callback: Callable[[Any], None] | None = None,
        use_services_cache: bool = True,
        max_attempts: int = 3,
        **kwargs: Any,
    ) -> Any:
        client = client_class(
            device, disconnected_callback=disconnected_callback, **kwargs
        )
        await client.connect()
        return client

    async def close_stale_connections_by_address(address: str) -> None:
        return None

    brc.BleakClientWithServiceCache = BleakClientWithServiceCache  # type: ignore[attr-defined]
    brc.establish_connection = establish_connection  # type: ignore[attr-defined]
    brc.close_stale_connections_by_address = close_stale_connections_by_address  # type: ignore[attr-defined]

    # --- homeassistant.const ---
    ha_const = _ensure_mod("homeassistant.const")
    ha_const.CONF_ADDRESS = "address"  # type: ignore[attr-defined]
    ha_const.EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"  # type: ignore[attr-defined]

    class Platform(StrEnum):
        BINARY_SENSOR = "binary_sensor"
        SENSOR = "sensor"
        SWITCH = "switch"
        NUMBER = "number"

    class EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    class UnitOfTemperature(StrEnum):
        CELSIUS = "°C"

    class UnitOfElectricPotential(StrEnum):
        VOLT = "V"

    class UnitOfElectricCurrent(StrEnum):
        AMPERE = "A"

    class UnitOfPower(StrEnum):
        KILO_WATT = "kW"

    class UnitOfEnergy(StrEnum):
        WATT_HOUR = "Wh"
        KILO_WATT_HOUR = "kWh"

    class UnitOfTime(StrEnum):
        SECONDS = "s"

    ha_const.Platform = Platform  # type: ignore[attr-defined]
    ha_const.EntityCategory = EntityCategory  # type: ignore[attr-defined]
    ha_const.UnitOfTemperature = UnitOfTemperature  # type: ignore[attr-defined]
    ha_const.UnitOfElectricPotential = UnitOfElectricPotential  # type: ignore[attr-defined]
    ha_const.UnitOfElectricCurrent = UnitOfElectricCurrent  # type: ignore[attr-defined]
    ha_const.UnitOfPower = UnitOfPower  # type: ignore[attr-defined]
    ha_const.UnitOfEnergy = UnitOfEnergy  # type: ignore[attr-defined]
    ha_const.UnitOfTime = UnitOfTime  # type: ignore[attr-defined]

    # --- homeassistant.exceptions ---
    ha_exc = _ensure_mod("homeassistant.exceptions")

    class HomeAssistantError(Exception):
        pass

    ha_exc.HomeAssistantError = HomeAssistantError  # type: ignore[attr-defined]

    # --- homeassistant.core ---
    ha_core = _ensure_mod("homeassistant.core")

    class Event:
        pass

    class _Bus:
        def __init__(self) -> None:
            self.listeners: dict[str, list[Callable[..., Any]]] = {}

        def async_listen_once(
            self, event_type: str, listener: Callable[..., Any]
        ) -> Callable[[], None]:
            self.listeners.setdefault(event_type, []).append(listener)

            def _unsub() -> None:
                if listener in self.listeners.get(event_type, []):
                    self.listeners[event_type].remove(listener)

            return _unsub

    class _ConfigEntries:
        def __init__(self) -> None:
            self.forwarded: list[tuple[Any, list[Any]]] = []
            self.unloaded: list[tuple[Any, list[Any]]] = []

        async def async_forward_entry_setups(
            self, entry: Any, platforms: list[Any]
        ) -> None:
            self.forwarded.append((entry, list(platforms)))

        async def async_unload_platforms(
            self, entry: Any, platforms: list[Any]
        ) -> bool:
            self.unloaded.append((entry, list(platforms)))
            return True

    class HomeAssistant:
        def __init__(self) -> None:
            self.bus = _Bus()
            self.config_entries = _ConfigEntries()

    ha_core.Event = Event  # type: ignore[attr-defined]
    ha_core.HomeAssistant = HomeAssistant  # type: ignore[attr-defined]
    ha_core.callback = lambda fn: fn  # type: ignore[attr-defined]

    # --- homeassistant.config_entries ---
    ha_ce = _ensure_mod("homeassistant.config_entries")

    class ConfigEntry(Generic[_T]):
        def __init__(
            self,
            *,
            entry_id: str = "entry_1",
            title: str = "EVDANCE Charger",
            data: dict[str, Any] | None = None,
            unique_id: str | None = None,
        ) -> None:
            self.entry_id = entry_id
            self.title = title
            self.data: dict[str, Any] = data or {}
            self.unique_id = unique_id
            self.runtime_data: Any = None
            self._on_unload: list[Callable[[], Any]] = []
            self.background_tasks: list[asyncio.Task[Any]] = []

        def async_on_unload(self, func: Callable[[], Any]) -> None:
            self._on_unload.append(func)

        def async_create_background_task(
            self, hass: Any, target: Any, name: str | None = None
        ) -> asyncio.Task[Any]:
            task = asyncio.create_task(target, name=name)
            self.background_tasks.append(task)
            return task

    class AbortFlow(Exception):
        def __init__(self, reason: str) -> None:
            super().__init__(reason)
            self.reason = reason

    class ConfigFlow:
        def __init_subclass__(cls, domain: str | None = None, **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)
            cls.domain = domain

        def __init__(self) -> None:
            self.hass: Any = None
            self.context: dict[str, Any] = {}
            self._unique_id: str | None = None
            self._configured_ids: set[str] = set()
            self._confirm_only = False

        async def async_set_unique_id(
            self, unique_id: str | None, *, raise_on_progress: bool = True
        ) -> None:
            self._unique_id = unique_id

        def _abort_if_unique_id_configured(self) -> None:
            if self._unique_id in self._configured_ids:
                raise AbortFlow("already_configured")

        def _async_current_ids(self) -> set[str]:
            return set(self._configured_ids)

        def _set_confirm_only(self) -> None:
            self._confirm_only = True

        def async_create_entry(
            self, *, title: str, data: dict[str, Any]
        ) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data}

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
            description_placeholders: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
                "description_placeholders": description_placeholders or {},
            }

        def async_abort(self, *, reason: str) -> dict[str, Any]:
            return {"type": "abort", "reason": reason}

    ha_ce.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    ha_ce.ConfigFlow = ConfigFlow  # type: ignore[attr-defined]
    ha_ce.ConfigFlowResult = dict[str, Any]  # type: ignore[attr-defined]
    ha_ce.AbortFlow = AbortFlow  # type: ignore[attr-defined]

    # --- homeassistant.components.bluetooth ---
    ha_bt = _ensure_mod("homeassistant.components.bluetooth")

    class BluetoothScanningMode(StrEnum):
        PASSIVE = "passive"
        ACTIVE = "active"

    class BluetoothChange(StrEnum):
        ADVERTISEMENT = "advertisement"

    @dataclass
    class BluetoothServiceInfoBleak:
        name: str
        address: str
        rssi: int | None = -60
        service_uuids: list[str] = field(default_factory=list)
        connectable: bool = True
        device: BLEDevice | None = None

        def __post_init__(self) -> None:
            if self.device is None:
                self.device = BLEDevice(address=self.address, name=self.name)

    ha_bt._discovered_infos: list[BluetoothServiceInfoBleak] = []  # type: ignore[attr-defined]
    ha_bt._ble_devices: dict[str, BLEDevice] = {}  # type: ignore[attr-defined]
    ha_bt._callbacks: list[tuple[Callable[..., Any], dict[str, Any]]] = []  # type: ignore[attr-defined]

    def async_discovered_service_info(
        hass: Any, connectable: bool = True
    ) -> list[BluetoothServiceInfoBleak]:
        return [
            i for i in ha_bt._discovered_infos if (not connectable or i.connectable)
        ]

    def async_ble_device_from_address(
        hass: Any, address: str, connectable: bool = True
    ) -> BLEDevice | None:
        return ha_bt._ble_devices.get(address)

    def async_register_callback(
        hass: Any,
        cb: Callable[..., Any],
        matcher: dict[str, Any],
        mode: BluetoothScanningMode,
    ) -> Callable[[], None]:
        entry = (cb, matcher)
        ha_bt._callbacks.append(entry)

        def _unsub() -> None:
            if entry in ha_bt._callbacks:
                ha_bt._callbacks.remove(entry)

        return _unsub

    ha_bt.BluetoothScanningMode = BluetoothScanningMode  # type: ignore[attr-defined]
    ha_bt.BluetoothChange = BluetoothChange  # type: ignore[attr-defined]
    ha_bt.BluetoothServiceInfoBleak = BluetoothServiceInfoBleak  # type: ignore[attr-defined]
    ha_bt.async_discovered_service_info = async_discovered_service_info  # type: ignore[attr-defined]
    ha_bt.async_ble_device_from_address = async_ble_device_from_address  # type: ignore[attr-defined]
    ha_bt.async_register_callback = async_register_callback  # type: ignore[attr-defined]

    # --- homeassistant.components.diagnostics ---
    ha_diag = _ensure_mod("homeassistant.components.diagnostics")

    def async_redact_data(data: dict[str, Any], to_redact: set[str]) -> dict[str, Any]:
        return {
            k: "**REDACTED**" if k in to_redact else v for k, v in data.items()
        }

    ha_diag.async_redact_data = async_redact_data  # type: ignore[attr-defined]

    # --- homeassistant.helpers.* ---
    ha_dr = _ensure_mod("homeassistant.helpers.device_registry")
    ha_dr.CONNECTION_BLUETOOTH = "bluetooth"  # type: ignore[attr-defined]

    def format_mac(mac: str) -> str:
        return mac.strip().lower().replace("-", ":")

    @dataclass
    class DeviceInfo:
        identifiers: set[tuple[str, str]] = field(default_factory=set)
        connections: set[tuple[str, str]] = field(default_factory=set)
        name: str | None = None
        manufacturer: str | None = None

    ha_dr.format_mac = format_mac  # type: ignore[attr-defined]
    ha_dr.DeviceInfo = DeviceInfo  # type: ignore[attr-defined]

    ha_ep = _ensure_mod("homeassistant.helpers.entity_platform")
    ha_ep.AddConfigEntryEntitiesCallback = Callable[[Any], None]  # type: ignore[attr-defined]

    ha_typing = _ensure_mod("homeassistant.helpers.typing")
    ha_typing.StateType = Any  # type: ignore[attr-defined]

    ha_uc = _ensure_mod("homeassistant.helpers.update_coordinator")

    class DataUpdateCoordinator(Generic[_T]):
        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            config_entry: Any = None,
            name: str = "",
            update_interval: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.config_entry = config_entry
            self.name = name
            self.update_interval = update_interval
            self.data: Any = None
            self._listeners: list[Callable[[], None]] = []

        def async_add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
            self._listeners.append(cb)
            return lambda: self._listeners.remove(cb) if cb in self._listeners else None

        def async_set_updated_data(self, data: _T) -> None:
            self.data = data
            for cb in list(self._listeners):
                cb()

    class CoordinatorEntity(Generic[_T]):
        def __init__(self, coordinator: _T) -> None:
            self.coordinator = coordinator
            self._unsub_coord: Callable[[], None] | None = None
            self.ha_state_writes = 0

        async def async_added_to_hass(self) -> None:
            self._unsub_coord = self.coordinator.async_add_listener(  # type: ignore[attr-defined]
                self._handle_coordinator_update
            )
            await super().async_added_to_hass() if hasattr(
                super(), "async_added_to_hass"
            ) else None

        def _handle_coordinator_update(self) -> None:
            self.async_write_ha_state()

        def async_write_ha_state(self) -> None:
            self.ha_state_writes += 1

    ha_uc.DataUpdateCoordinator = DataUpdateCoordinator  # type: ignore[attr-defined]
    ha_uc.CoordinatorEntity = CoordinatorEntity  # type: ignore[attr-defined]

    # --- homeassistant.helpers.restore_state ---
    ha_rs = _ensure_mod("homeassistant.helpers.restore_state")

    class ExtraStoredData:
        def as_dict(self) -> dict[str, Any]:
            raise NotImplementedError

    class RestoreEntity:
        _restored_extra_data: ExtraStoredData | None = None

        async def async_added_to_hass(self) -> None:
            return None

        async def async_get_last_extra_data(self) -> ExtraStoredData | None:
            return self._restored_extra_data

        @property
        def extra_restore_state_data(self) -> ExtraStoredData | None:
            return None

    ha_rs.ExtraStoredData = ExtraStoredData  # type: ignore[attr-defined]
    ha_rs.RestoreEntity = RestoreEntity  # type: ignore[attr-defined]

    # --- Platform entity bases & descriptions ---
    ha_bs = _ensure_mod("homeassistant.components.binary_sensor")

    class BinarySensorDeviceClass(StrEnum):
        CONNECTIVITY = "connectivity"
        PLUG = "plug"
        BATTERY_CHARGING = "battery_charging"

    @dataclass(frozen=True, kw_only=True)
    class BinarySensorEntityDescription:
        key: str
        translation_key: str | None = None
        device_class: BinarySensorDeviceClass | None = None
        entity_category: EntityCategory | None = None
        icon: str | None = None

    class BinarySensorEntity:
        pass

    ha_bs.BinarySensorDeviceClass = BinarySensorDeviceClass  # type: ignore[attr-defined]
    ha_bs.BinarySensorEntityDescription = BinarySensorEntityDescription  # type: ignore[attr-defined]
    ha_bs.BinarySensorEntity = BinarySensorEntity  # type: ignore[attr-defined]

    ha_s = _ensure_mod("homeassistant.components.sensor")

    class SensorDeviceClass(StrEnum):
        TEMPERATURE = "temperature"
        VOLTAGE = "voltage"
        CURRENT = "current"
        POWER = "power"
        ENERGY = "energy"
        DURATION = "duration"
        ENUM = "enum"

    class SensorStateClass(StrEnum):
        MEASUREMENT = "measurement"
        TOTAL_INCREASING = "total_increasing"

    @dataclass(frozen=True, kw_only=True)
    class SensorEntityDescription:
        key: str
        translation_key: str | None = None
        device_class: SensorDeviceClass | None = None
        native_unit_of_measurement: str | None = None
        state_class: SensorStateClass | None = None
        suggested_display_precision: int | None = None
        options: list[str] | None = None
        icon: str | None = None

    class SensorEntity:
        pass

    ha_s.SensorDeviceClass = SensorDeviceClass  # type: ignore[attr-defined]
    ha_s.SensorStateClass = SensorStateClass  # type: ignore[attr-defined]
    ha_s.SensorEntityDescription = SensorEntityDescription  # type: ignore[attr-defined]
    ha_s.SensorEntity = SensorEntity  # type: ignore[attr-defined]

    ha_sw = _ensure_mod("homeassistant.components.switch")

    @dataclass(frozen=True, kw_only=True)
    class SwitchEntityDescription:
        key: str
        translation_key: str | None = None
        entity_category: EntityCategory | None = None
        icon: str | None = None

    class SwitchEntity:
        pass

    ha_sw.SwitchEntityDescription = SwitchEntityDescription  # type: ignore[attr-defined]
    ha_sw.SwitchEntity = SwitchEntity  # type: ignore[attr-defined]

    ha_num = _ensure_mod("homeassistant.components.number")

    class NumberDeviceClass(StrEnum):
        CURRENT = "current"

    class NumberMode(StrEnum):
        SLIDER = "slider"
        BOX = "box"

    @dataclass(frozen=True, kw_only=True)
    class NumberEntityDescription:
        key: str
        translation_key: str | None = None
        device_class: NumberDeviceClass | None = None
        native_unit_of_measurement: str | None = None
        native_min_value: float | None = None
        native_max_value: float | None = None
        native_step: float | None = None
        mode: NumberMode = NumberMode.SLIDER
        entity_category: EntityCategory | None = None
        icon: str | None = None

    class NumberEntity:
        pass

    ha_num.NumberDeviceClass = NumberDeviceClass  # type: ignore[attr-defined]
    ha_num.NumberMode = NumberMode  # type: ignore[attr-defined]
    ha_num.NumberEntityDescription = NumberEntityDescription  # type: ignore[attr-defined]
    ha_num.NumberEntity = NumberEntity  # type: ignore[attr-defined]

    # Ensure `importlib` sees `homeassistant.components.bluetooth` cleanly.
    importlib.invalidate_caches()
