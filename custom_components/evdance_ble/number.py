"""Number platform for EVDANCE BLE."""

from __future__ import annotations

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import UnitOfElectricCurrent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import EvdanceConfigEntry
from .const import MAX_CHARGING_AMPS, MIN_CHARGING_AMPS
from .coordinator import EvdanceCoordinator
from .entity import EvdanceEntity

MAX_CURRENT_DESCRIPTION = NumberEntityDescription(
    key="max_current",
    translation_key="max_current",
    device_class=NumberDeviceClass.CURRENT,
    native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
    native_min_value=float(MIN_CHARGING_AMPS),
    native_max_value=float(MAX_CHARGING_AMPS),
    native_step=1.0,
    mode=NumberMode.SLIDER,
    icon="mdi:current-ac",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvdanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up EVDANCE BLE number entities from a config entry."""
    async_add_entities([EvdanceMaxCurrentNumber(entry.runtime_data)])


class EvdanceMaxCurrentNumber(EvdanceEntity, NumberEntity):
    """Slider controlling the charger's maximum charging current (6-16 A)."""

    entity_description = MAX_CURRENT_DESCRIPTION

    def __init__(self, coordinator: EvdanceCoordinator) -> None:
        super().__init__(coordinator, MAX_CURRENT_DESCRIPTION.key)

    @property
    def native_value(self) -> float | None:
        """Return the configured charging current limit in Amps."""
        amps = self.coordinator.data.max_current_amps
        return float(amps) if amps > 0 else None

    async def async_set_native_value(self, value: float) -> None:
        """Update the charger's maximum charging current limit."""
        await self.coordinator.async_set_max_current(round(value))
