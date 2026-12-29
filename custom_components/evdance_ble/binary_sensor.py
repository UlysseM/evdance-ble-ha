"""Binary sensor platform for EVDANCE BLE."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import EvdanceConfigEntry
from .coordinator import EvdanceCoordinator
from .entity import EvdanceEntity
from .state import ChargerState


@dataclass(frozen=True, kw_only=True)
class EvdanceBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Describe an EVDANCE binary sensor entity."""

    value_fn: Callable[[ChargerState], bool]
    always_available: bool = False


BINARY_SENSORS: tuple[EvdanceBinarySensorEntityDescription, ...] = (
    EvdanceBinarySensorEntityDescription(
        key="ble_connected",
        translation_key="ble_connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:bluetooth-connect",
        value_fn=lambda state: state.connected,
        always_available=True,
    ),
    EvdanceBinarySensorEntityDescription(
        key="plugged_in",
        translation_key="plugged_in",
        device_class=BinarySensorDeviceClass.PLUG,
        value_fn=lambda state: state.plugged,
    ),
    EvdanceBinarySensorEntityDescription(
        key="charging",
        translation_key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        value_fn=lambda state: state.charging,
    ),
    EvdanceBinarySensorEntityDescription(
        key="charge_complete",
        translation_key="charge_complete",
        icon="mdi:battery-check",
        value_fn=lambda state: state.charge_complete,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvdanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up EVDANCE BLE binary sensors from a config entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        EvdanceBinarySensor(coordinator, description)
        for description in BINARY_SENSORS
    )


class EvdanceBinarySensor(EvdanceEntity, BinarySensorEntity):
    """Representation of an EVDANCE BLE binary sensor."""

    entity_description: EvdanceBinarySensorEntityDescription

    def __init__(
        self,
        coordinator: EvdanceCoordinator,
        description: EvdanceBinarySensorEntityDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._always_available = description.always_available

    @property
    def is_on(self) -> bool:
        """Return True if the binary sensor is on."""
        return self.entity_description.value_fn(self.coordinator.data)
