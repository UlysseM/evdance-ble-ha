"""Sensor platform for EVDANCE BLE."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.helpers.typing import StateType

from . import EvdanceConfigEntry
from .coordinator import EvdanceCoordinator
from .entity import EvdanceEntity
from .state import STATUS_OPTIONS, ChargerState, TotalEnergyTracker


@dataclass(frozen=True, kw_only=True)
class EvdanceSensorEntityDescription(SensorEntityDescription):
    """Describe an EVDANCE sensor entity."""

    value_fn: Callable[[ChargerState], StateType]
    attrs_fn: Callable[[ChargerState], dict[str, Any]] | None = None


SENSORS: tuple[EvdanceSensorEntityDescription, ...] = (
    EvdanceSensorEntityDescription(
        key="temperature",
        translation_key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda state: state.temperature_c,
    ),
    EvdanceSensorEntityDescription(
        key="voltage",
        translation_key="voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda state: state.voltage_v,
    ),
    EvdanceSensorEntityDescription(
        key="current",
        translation_key="current",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda state: state.current_amps,
    ),
    EvdanceSensorEntityDescription(
        key="power",
        translation_key="power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
        value_fn=lambda state: state.power_kw,
    ),
    EvdanceSensorEntityDescription(
        key="energy",
        translation_key="energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=0,
        value_fn=lambda state: state.energy_wh,
    ),
    EvdanceSensorEntityDescription(
        key="charge_duration",
        translation_key="charge_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda state: state.duration_sec,
    ),
    EvdanceSensorEntityDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=STATUS_OPTIONS,
        icon="mdi:ev-station",
        value_fn=lambda state: state.status_name,
        attrs_fn=lambda state: {"status_code": state.status},
    ),
)


TOTAL_ENERGY_DESCRIPTION = SensorEntityDescription(
    key="total_energy",
    translation_key="total_energy",
    device_class=SensorDeviceClass.ENERGY,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    state_class=SensorStateClass.TOTAL_INCREASING,
    suggested_display_precision=3,
)


@dataclass(frozen=True)
class TotalEnergyExtraStoredData(ExtraStoredData):
    """Serializable ExtraStoredData wrapper for TotalEnergyTracker."""

    data: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """Return dict representation stored in Home Assistant restore state."""
        return dict(self.data)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvdanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up EVDANCE BLE sensors from a config entry."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        EvdanceSensor(coordinator, description) for description in SENSORS
    ]
    entities.append(EvdanceTotalEnergySensor(coordinator))
    async_add_entities(entities)


class EvdanceSensor(EvdanceEntity, SensorEntity):
    """Representation of an EVDANCE BLE sensor."""

    entity_description: EvdanceSensorEntityDescription

    def __init__(
        self,
        coordinator: EvdanceCoordinator,
        description: EvdanceSensorEntityDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> StateType:
        """Return the current sensor value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return optional extra state attributes."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)


class EvdanceTotalEnergySensor(EvdanceEntity, RestoreEntity, SensorEntity):
    """Monotonic lifetime energy sensor persisted across Home Assistant restarts."""

    entity_description = TOTAL_ENERGY_DESCRIPTION

    def __init__(self, coordinator: EvdanceCoordinator) -> None:
        super().__init__(coordinator, TOTAL_ENERGY_DESCRIPTION.key)
        self._tracker = TotalEnergyTracker()

    @property
    def available(self) -> bool:
        """Remain available once restored or after first telemetry arrives."""
        return self._tracker.initialized

    @property
    def native_value(self) -> float | None:
        """Return total accumulated energy in kWh."""
        if not self._tracker.initialized:
            return None
        return self._tracker.total_kwh

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        """Persist lifetime total and per-session baseline across HA restarts."""
        return TotalEnergyExtraStoredData(self._tracker.as_dict())

    async def async_added_to_hass(self) -> None:
        """Restore persisted accumulator before subscribing to live coordinator updates."""
        if (last_extra := await self.async_get_last_extra_data()) is not None:
            self._tracker = TotalEnergyTracker.from_dict(last_extra.as_dict())

        await super().async_added_to_hass()

        if self.coordinator.data is not None:
            self._tracker.update(self.coordinator.data)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Update cumulative lifetime energy from incoming charger telemetry."""
        self._tracker.update(self.coordinator.data)
        super()._handle_coordinator_update()
