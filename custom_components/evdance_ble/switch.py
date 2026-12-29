"""Switch platform for EVDANCE BLE."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import EvdanceConfigEntry
from .coordinator import EvdanceCoordinator
from .entity import EvdanceEntity
from .state import ChargerState


@dataclass(frozen=True, kw_only=True)
class EvdanceSwitchEntityDescription(SwitchEntityDescription):
    """Describe an EVDANCE switch entity."""

    is_on_fn: Callable[[ChargerState], bool]
    turn_on_fn: Callable[[EvdanceCoordinator], Awaitable[None]]
    turn_off_fn: Callable[[EvdanceCoordinator], Awaitable[None]]


SWITCHES: tuple[EvdanceSwitchEntityDescription, ...] = (
    EvdanceSwitchEntityDescription(
        key="charging_control",
        translation_key="charging_control",
        icon="mdi:ev-station",
        is_on_fn=lambda state: state.charging,
        turn_on_fn=lambda coord: coord.async_start_charging(),
        turn_off_fn=lambda coord: coord.async_stop_charging(),
    ),
    EvdanceSwitchEntityDescription(
        key="plug_and_charge",
        translation_key="plug_and_charge",
        entity_category=EntityCategory.CONFIG,
        icon="mdi:ev-plug-type1",
        is_on_fn=lambda state: state.plug_and_charge,
        turn_on_fn=lambda coord: coord.async_set_plug_and_charge(True),
        turn_off_fn=lambda coord: coord.async_set_plug_and_charge(False),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EvdanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up EVDANCE BLE switches from a config entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        EvdanceSwitch(coordinator, description) for description in SWITCHES
    )


class EvdanceSwitch(EvdanceEntity, SwitchEntity):
    """Representation of an EVDANCE BLE switch."""

    entity_description: EvdanceSwitchEntityDescription

    def __init__(
        self,
        coordinator: EvdanceCoordinator,
        description: EvdanceSwitchEntityDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        """Return True if the switch is on."""
        return self.entity_description.is_on_fn(self.coordinator.data)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        await self.entity_description.turn_on_fn(self.coordinator)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the switch off."""
        await self.entity_description.turn_off_fn(self.coordinator)
