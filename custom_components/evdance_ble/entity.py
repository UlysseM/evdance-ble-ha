"""Base entity class for EVDANCE BLE entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import EvdanceCoordinator


class EvdanceEntity(CoordinatorEntity[EvdanceCoordinator]):
    """Common base entity for all EVDANCE BLE platform entities."""

    _attr_has_entity_name = True
    _always_available = False

    def __init__(self, coordinator: EvdanceCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.formatted_mac}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.formatted_mac)},
            connections={(CONNECTION_BLUETOOTH, coordinator.formatted_mac)},
            name=coordinator.device_name or f"EVDANCE {coordinator.address}",
            manufacturer=MANUFACTURER,
        )

    @property
    def available(self) -> bool:
        """Return True once BLE is connected and charger telemetry has arrived.

        Diagnostic connectivity entities opt in to `_always_available = True` so they
        report Connected/Disconnected instead of Unavailable when BLE drops.
        """
        if self._always_available:
            return True
        state = self.coordinator.data
        return bool(state and state.connected and state.has_telemetry)
