# EVDANCE BLE for Home Assistant

[![Validate](https://github.com/UlysseM/evdance-ble-ha/actions/workflows/validate.yml/badge.svg)](https://github.com/UlysseM/evdance-ble-ha/actions/workflows/validate.yml)
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=UlysseM&repository=evdance-ble-ha&category=integration)

A native Home Assistant Bluetooth custom integration for EVDANCE EV chargers (`com.yccteam.evdance`), built directly on Home Assistant's built-in Bluetooth stack (`bluetooth_adapters` + `bleak-retry-connector`) with no MQTT broker or cloud account required.

## What is this project, and why does it exist?

I purchased a smart car charger (EV-ACS1605U), and while the charger works well, I was quite annoyed that I had to provide PII to a foreign website before being able to connect to it via Bluetooth. Setting up the Wi-Fi connection is also not great from a privacy perspective, so I started looking for a solution to control my charger without having to create an account.

Enter this project: the Bluetooth protocol was reverse-engineered (using the Android APK and Gemini Neon), allowing Home Assistant to read sensors and control the charger locally through its built-in Bluetooth dongle or an ESPHome Bluetooth Proxy.

For details on the reverse-engineered BLE framing, message types, and Data Point (DP) keys, see [`docs/protocol.md`](docs/protocol.md).

## Disclaimer & Security Note

> **Unofficial project**: This project is independent and not affiliated with or endorsed by EVDANCE / YCCTeam. It interacts with high-current EV charging hardware via a reverse-engineered protocol and is provided as-is under the [MIT License](LICENSE)—use at your own risk.

- **No BLE authentication / PIN is not needed**: The charger's PIN is only used by the official app to bind the device to EVDANCE's cloud API—it is never sent or verified over Bluetooth. Because the charger advertises its device ID in plaintext and accepts unauthenticated BLE connections with no pairing, **anyone within Bluetooth range who knows this protocol can read sensors and modify the charger's state or settings** (including starting/stopping charging, changing current limits, or toggling anti-theft mode).
- **Single-connection behavior**: The charger only accepts one active BLE peripheral connection at a time and stops advertising while connected. If the official mobile app or another BLE client is currently connected, disconnect it before adding this integration so Home Assistant can discover and connect to the charger.

## Prerequisites

- Home Assistant `2025.1.0` or newer
- Home Assistant's built-in **Bluetooth** integration enabled with at least one connectable adapter:
  - A local USB/built-in Bluetooth dongle managed by Home Assistant, **or**
  - An **ESPHome Bluetooth Proxy** (`active: true`) within BLE range of the charger

## Installation

### Manual Installation

1. Copy `custom_components/evdance_ble` into your Home Assistant configuration directory at `<config>/custom_components/evdance_ble`.
2. Restart Home Assistant.

### HACS (Custom Repository)

Click the **Add to Home Assistant** badge above, or add it manually:

1. In Home Assistant, open **HACS** → **Integrations** → menu (`⋮`) → **Custom repositories**.
2. Add `https://github.com/UlysseM/evdance-ble-ha` with category **Integration**.
3. Install **EVDANCE BLE** and restart Home Assistant.

## Setup

1. Ensure no other BLE client (such as the official mobile app) is currently connected to the charger.
2. **Automatic discovery**: Home Assistant should automatically discover nearby `ACS*` / `EVDANCE*` chargers under **Settings → Devices & services**—click **Configure** to confirm.
3. **Manual setup**: Go to **Settings → Devices & services → Add integration → EVDANCE BLE**, pick your charger from the list of discovered Bluetooth devices, or choose **Enter address manually** and provide its Bluetooth MAC address and (optionally) advertised device name.

## Entities

Once connected and initial charger telemetry arrives, the integration exposes 15 entities:

| Platform | Entity | Category | Description |
| --- | --- | --- | --- |
| `binary_sensor` | **Bluetooth connection** | Diagnostic | Live BLE connection state (`Connected` / `Disconnected`, stays available when link drops) |
| `binary_sensor` | **Plugged in** | Primary | Whether a vehicle is connected |
| `binary_sensor` | **Charging** | Primary | Whether power is actively being delivered |
| `binary_sensor` | **Charge complete** | Primary | Whether charging has finished while still plugged in (`status` `4` or `20`) |
| `sensor` | **Status** | Primary | Detailed charger state or fault enum (with raw `status_code` attribute) |
| `sensor` | **Temperature** | Primary | Charger temperature (`°C`) |
| `sensor` | **Voltage** | Primary | Line voltage (`V`) |
| `sensor` | **Current** | Primary | Active charging current (`A`) |
| `sensor` | **Power** | Primary | Live power (`kW`) |
| `sensor` | **Energy delivered** | Primary | Current/last session energy (`Wh`, `total_increasing`) |
| `sensor` | **Total energy delivered** | Primary | Cumulative lifetime energy (`kWh`, `total_increasing`, persisted across restarts) |
| `sensor` | **Charge duration** | Primary | Elapsed session duration (`s`) |
| `switch` | **Charging** | Control | Start (`0x02`) or stop (`0x01`) charging |
| `switch` | **Plug and charge** | Config | `On` = Plug and Charge (auto-start when plugged), `Off` = Anti-theft charging |
| `number` | **Charging current limit** | Control | Max charging current slider (`6`–`16` A, `1` A step) |

Live telemetry and control entities remain **Unavailable** until the BLE link is connected *and* the first `0xFC`/`0xFE` property packet arrives, avoiding false `0 Wh` drops on startup or reconnect. **Total energy delivered** persists its lifetime counter and session watermark across Home Assistant restarts and updates live as energy is delivered.

## Development & Testing

Run the unit test suite with Python 3.12+:

```sh
python3 -m unittest discover -s tests -v
```
