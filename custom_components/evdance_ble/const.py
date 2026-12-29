"""Constants for the EVDANCE BLE integration."""

from __future__ import annotations

DOMAIN = "evdance_ble"
MANUFACTURER = "EVDANCE"

# Primary vendor-specific GATT service and read/write/notify characteristic.
SERVICE_UUID = "000000ff-0000-1000-8000-00805f9b34fb"
DEFAULT_CHAR_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"

# Supported charging current limit bounds (Amps, 1 A step).
MIN_CHARGING_AMPS = 6
MAX_CHARGING_AMPS = 16

# Connection lifecycle and watchdog defaults (seconds).
DEFAULT_WATCHDOG_TIMEOUT = 30.0
DEFAULT_WATCHDOG_INTERVAL = 5.0
DEFAULT_RECONNECT_DELAY = 5.0
DEFAULT_MAX_RECONNECT_DELAY = 30.0
DEFAULT_STABLE_CONNECTION_SEC = 15.0

# Config entry keys.
CONF_DEVICE_NAME = "device_name"
CONF_USER_ID = "user_id"

# Known local name prefixes advertised by EVDANCE chargers.
LOCAL_NAME_PREFIXES = ("ACS", "EVDANCE")


def usable_device_name(name: str | None, address: str) -> str | None:
    """Return name if it is non-empty and not merely a formatted MAC address."""
    if not name:
        return None
    cleaned = name.strip()
    if not cleaned:
        return None
    if cleaned.replace("-", ":").lower() == address.replace("-", ":").lower():
        return None
    return cleaned
