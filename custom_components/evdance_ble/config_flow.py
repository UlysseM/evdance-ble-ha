"""Config flow for the EVDANCE BLE integration."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers.device_registry import format_mac

from .const import (
    CONF_DEVICE_NAME,
    CONF_USER_ID,
    DOMAIN,
    LOCAL_NAME_PREFIXES,
    SERVICE_UUID,
    usable_device_name,
)

_MANUAL_OPTION = "__manual__"
_MAC_RE = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")


def _normalize_mac(raw: str) -> str | None:
    cleaned = raw.strip().upper().replace("-", ":")
    if not _MAC_RE.match(cleaned):
        return None
    return cleaned


def _is_likely_evdance(info: BluetoothServiceInfoBleak) -> bool:
    name = (info.name or "").upper()
    if any(name.startswith(prefix) for prefix in LOCAL_NAME_PREFIXES):
        return True
    return SERVICE_UUID in {u.lower() for u in (info.service_uuids or ())}


class EvdanceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for EVDANCE BLE."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        super().__init__()
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered_devices: dict[str, BluetoothServiceInfoBleak] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle Bluetooth discovery."""
        await self.async_set_unique_id(format_mac(discovery_info.address))
        self._abort_if_unique_id_configured()

        self._discovery_info = discovery_info
        name = (
            usable_device_name(discovery_info.name, discovery_info.address)
            or discovery_info.address
        )
        self.context["title_placeholders"] = {"name": name}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm Bluetooth discovery."""
        assert self._discovery_info is not None
        info = self._discovery_info
        device_name = usable_device_name(info.name, info.address) or ""
        title = device_name or f"EVDANCE {info.address}"

        if user_input is not None:
            return self.async_create_entry(
                title=title,
                data={
                    CONF_ADDRESS: info.address,
                    CONF_DEVICE_NAME: device_name,
                },
            )

        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={
                "name": title,
                "address": info.address,
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the user-initiated setup flow."""
        if user_input is not None:
            selected = user_input[CONF_ADDRESS]
            if selected == _MANUAL_OPTION:
                return await self.async_step_manual()

            info = self._discovered_devices.get(selected)
            if info is None:
                return await self.async_step_manual()

            await self.async_set_unique_id(
                format_mac(info.address), raise_on_progress=False
            )
            self._abort_if_unique_id_configured()

            device_name = usable_device_name(info.name, info.address) or ""
            title = device_name or f"EVDANCE {info.address}"
            return self.async_create_entry(
                title=title,
                data={
                    CONF_ADDRESS: info.address,
                    CONF_DEVICE_NAME: device_name,
                },
            )

        configured_ids = self._async_current_ids()
        discovered: list[BluetoothServiceInfoBleak] = []
        seen_macs: set[str] = set()
        for info in async_discovered_service_info(self.hass, connectable=True):
            mac = format_mac(info.address)
            if mac in configured_ids or mac in seen_macs:
                continue
            seen_macs.add(mac)
            discovered.append(info)

        if not discovered:
            return await self.async_step_manual()

        # Put likely EVDANCE chargers first, then sort by strongest RSSI.
        discovered.sort(
            key=lambda i: (not _is_likely_evdance(i), -(i.rssi if i.rssi is not None else -127))
        )
        self._discovered_devices = {info.address: info for info in discovered}

        options: dict[str, str] = {}
        for info in discovered:
            label_name = usable_device_name(info.name, info.address) or "Unknown BLE Device"
            rssi_suffix = f" ({info.rssi} dBm)" if info.rssi is not None else ""
            options[info.address] = f"{label_name} [{info.address}]{rssi_suffix}"
        options[_MANUAL_OPTION] = "Enter address manually..."

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_ADDRESS): vol.In(options)}
            ),
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle manual entry of charger MAC address and optional device name."""
        errors: dict[str, str] = {}

        if user_input is not None:
            normalized = _normalize_mac(user_input[CONF_ADDRESS])
            if normalized is None:
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                await self.async_set_unique_id(
                    format_mac(normalized), raise_on_progress=False
                )
                self._abort_if_unique_id_configured()

                device_name = user_input.get(CONF_DEVICE_NAME, "").strip()
                user_id = user_input.get(CONF_USER_ID, "").strip()
                title = device_name or f"EVDANCE {normalized}"
                data: dict[str, Any] = {
                    CONF_ADDRESS: normalized,
                    CONF_DEVICE_NAME: device_name,
                }
                if user_id:
                    data[CONF_USER_ID] = user_id
                return self.async_create_entry(title=title, data=data)

        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): str,
                    vol.Optional(CONF_DEVICE_NAME, default=""): str,
                    vol.Optional(CONF_USER_ID, default=""): str,
                }
            ),
            errors=errors,
        )
