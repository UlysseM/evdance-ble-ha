"""Diagnostics support for EVDANCE BLE."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from . import EvdanceConfigEntry
from .const import CONF_DEVICE_NAME, CONF_USER_ID

TO_REDACT = {CONF_ADDRESS, CONF_DEVICE_NAME, CONF_USER_ID}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: EvdanceConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for an EVDANCE BLE config entry."""
    coordinator = entry.runtime_data
    state_dict = asdict(coordinator.data)
    state_dict["status_name"] = coordinator.data.status_name

    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "connection": coordinator.diagnostics_summary,
        "state": state_dict,
    }
