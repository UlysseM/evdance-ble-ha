# Changelog

All notable changes to this project will be documented in this file.

## [1.0.1] - 2026-12-30

- Bumped integration version to `1.0.1` (includes `energy.ev_charging` category, `device` integration type, and HACS/Hassfest CI validation).

## [0.1.0] - 2026-12-28

- Initial release of the native Home Assistant **EVDANCE BLE** integration (`evdance_ble`).
- Added automatic Home Assistant Bluetooth discovery (`ACS*` / `EVDANCE*`) and manual MAC address setup via UI config flow.
- Implemented persistent BLE GATT connection using Home Assistant's `bluetooth_adapters` and `bleak-retry-connector` (compatible with local Bluetooth dongles and ESPHome Bluetooth Proxies), with automatic reconnect backoff, advertisement wake-up, and 30 s telemetry stall watchdog.
- Exposed 15 entities across `binary_sensor`, `sensor`, `switch`, and `number`, including a restart-persistent `Total energy delivered` (`kWh`) counter with session-reset detection.
- Added light and dark Home Assistant brand icons/logos and self-contained BLE protocol documentation with SVG diagrams.
