"""Async BLE client for EVDANCE chargers using Bleak and bleak-retry-connector."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import time
from typing import Any

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import (
    BleakClientWithServiceCache,
    establish_connection,
)

from .const import (
    DEFAULT_CHAR_UUID,
    MAX_CHARGING_AMPS,
    MIN_CHARGING_AMPS,
    usable_device_name,
)
from .protocol import (
    MSG_TYPE_ACK,
    MSG_TYPE_AUTH_REQ,
    MSG_TYPE_AUTH_RESULT,
    MSG_TYPE_CONNECT_STATUS,
    MSG_TYPE_DEVICE_INFO_JSON,
    MSG_TYPE_DP_REPORT,
    MSG_TYPE_PROPERTY_JSON1,
    MSG_TYPE_PROPERTY_JSON2,
    FrameAccumulator,
    ProtocolError,
    build_ack,
    build_auth_response,
    build_set_max_current,
    build_set_plug_and_charge,
    build_start_charging,
    build_stop_charging,
    decode_dp,
    decode_frame,
)
from .state import ChargerState

_LOGGER = logging.getLogger(__name__)

_STANDARD_SERVICE_PREFIXES = ("00001800", "00001801")

_CONNECT_ABORT_PATTERNS = (
    "le-connection-abort-by-local",
    "br-connection-aborted-by-local",
    "br-connection-create-socket",
    "DoesNotExist",
    'Method "Get"',
)

_LINK_LOST_WRITE_PATTERNS = (
    "NotConnected",
    "Not connected",
    "DoesNotExist",
    "NotReady",
    "UnknownObject",
    "Connection reset",
    "closed",
    "disconnected",
)


def is_connect_abort_error(err: BaseException) -> bool:
    """Return True if a connect error indicates a stale BlueZ device/connection cache."""
    msg = str(err)
    return any(pattern in msg for pattern in _CONNECT_ABORT_PATTERNS)


def is_link_lost_write_error(err: BaseException) -> bool:
    """Return True if a GATT write error indicates the BLE link is gone."""
    msg = str(err)
    return any(pattern in msg for pattern in _LINK_LOST_WRITE_PATTERNS)


def find_characteristics(
    services: Any,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Select (write_char, notify_char) from discovered GATT services."""
    write_char: BleakGATTCharacteristic | None = None
    notify_char: BleakGATTCharacteristic | None = None
    write_exact = False

    for svc in services:
        svc_uuid = str(svc.uuid).lower()
        if svc_uuid.startswith(_STANDARD_SERVICE_PREFIXES):
            continue

        for ch in svc.characteristics:
            uuid_str = str(ch.uuid).lower()
            is_default = uuid_str == DEFAULT_CHAR_UUID
            props = {p.lower() for p in (getattr(ch, "properties", None) or ())}
            can_notify = not props or "notify" in props or "indicate" in props
            can_write = (
                not props or "write-without-response" in props or "write" in props
            )

            if is_default or (notify_char is None and can_notify):
                notify_char = ch

            if is_default or (
                not write_exact
                and can_write
                and (write_char is None or "ff02" in uuid_str)
            ):
                write_char = ch
                if is_default:
                    write_exact = True

    if notify_char is None:
        raise BleakError("no notify characteristic found on EVDANCE charger")
    if write_char is None:
        write_char = notify_char
    return write_char, notify_char


class EvdanceClient:
    """Persistent BLE protocol client for an EVDANCE EV charger."""

    def __init__(
        self,
        address: str,
        device_name: str = "",
        user_id: str = "",
        on_state_change: Callable[[ChargerState], None] | None = None,
        client_class: type[BleakClientWithServiceCache] = BleakClientWithServiceCache,
    ) -> None:
        self._address = address
        self._configured_name = device_name
        self._connected_name = device_name
        self._user_id = user_id
        self._on_state_change = on_state_change
        self._client_class = client_class

        self._client: BleakClientWithServiceCache | None = None
        self._write_char: BleakGATTCharacteristic | None = None
        self._notify_char: BleakGATTCharacteristic | None = None
        self._write_with_response = False

        self._accumulator = FrameAccumulator()
        self._state = ChargerState()
        self._write_lock = asyncio.Lock()
        self._disconnect_event = asyncio.Event()
        self._disconnect_reason = ""
        self._expected_disconnect = False
        self._last_activity = 0.0
        self._bg_tasks: set[asyncio.Task[None]] = set()

    @property
    def address(self) -> str:
        """Return the charger's BLE MAC address."""
        return self._address

    @property
    def connected_name(self) -> str:
        """Return the active advertised device name used in the 0x0D handshake."""
        return self._connected_name

    @property
    def state(self) -> ChargerState:
        """Return a snapshot of the current charger state."""
        return self._state.snapshot()

    @property
    def is_connected(self) -> bool:
        """Return True if the BLE link is currently established."""
        return self._state.connected and self._client is not None

    @property
    def last_activity(self) -> float:
        """Return monotonic timestamp of the last received BLE notification or connect."""
        return self._last_activity

    @property
    def disconnect_event(self) -> asyncio.Event:
        """Event set whenever the active BLE link drops unexpectedly."""
        return self._disconnect_event

    @property
    def disconnect_reason(self) -> str:
        """Human-readable reason for the most recent unexpected disconnect."""
        return self._disconnect_reason

    def set_on_state_change(
        self, callback: Callable[[ChargerState], None] | None
    ) -> None:
        """Register or replace the state change callback."""
        self._on_state_change = callback

    def update_device_name(self, name: str | None) -> None:
        """Update fallback device name when a usable advertised name is observed."""
        usable = usable_device_name(name, self._address)
        if usable:
            self._configured_name = usable

    async def async_connect(self, ble_device: BLEDevice) -> None:
        """Connect to the charger via bleak-retry-connector and enable notifications."""
        await self.async_disconnect()

        advertised = usable_device_name(ble_device.name, self._address)
        if advertised:
            self._connected_name = advertised
            self._configured_name = advertised
        elif self._configured_name:
            self._connected_name = self._configured_name
        else:
            self._connected_name = ble_device.name or self._address

        self._expected_disconnect = False
        self._disconnect_reason = ""
        self._disconnect_event.clear()

        def _disconnected_cb(client: BleakClientWithServiceCache) -> None:
            if client is not self._client:
                return
            if not self._expected_disconnect:
                self._signal_disconnect("bleak_disconnected_callback")

        client = await establish_connection(
            client_class=self._client_class,
            device=ble_device,
            name=self._connected_name or self._address,
            disconnected_callback=_disconnected_cb,
            use_services_cache=True,
            max_attempts=3,
        )

        self._client = client
        try:
            write_char, notify_char = find_characteristics(client.services)
            self._write_char = write_char
            self._notify_char = notify_char
            props = {
                p.lower() for p in (getattr(write_char, "properties", None) or ())
            }
            # Match the Go client: prefer WriteWithoutResponse on 0000ff01.
            self._write_with_response = bool(
                props and "write-without-response" not in props
            )

            self._accumulator.reset()
            self._last_activity = time.monotonic()
            self._state.connected = True
            self._state.has_telemetry = False

            # Enable notifications after marking connected so an immediate 0x0E
            # AuthReq can reply without racing the connection flag.
            await client.start_notify(notify_char, self._on_notify)
        except Exception:
            if hasattr(client, "clear_cache"):
                try:
                    await client.clear_cache()
                except Exception:  # noqa: BLE001
                    _LOGGER.debug("Failed to clear GATT service cache", exc_info=True)
            await self.async_disconnect(notify_state=False)
            raise

        _LOGGER.debug(
            "EVDANCE BLE connected name=%s addr=%s notify=%s write=%s",
            self._connected_name,
            self._address,
            notify_char.uuid,
            write_char.uuid,
        )
        self._emit_state()

    async def async_disconnect(self, *, notify_state: bool = True) -> None:
        """Close the active BLE connection and clean up notification/write tasks."""
        self._expected_disconnect = True
        was_connected = self._state.connected
        client = self._client
        notify_char = self._notify_char

        self._client = None
        self._write_char = None
        self._notify_char = None
        self._state.connected = False
        self._state.has_telemetry = False
        self._accumulator.reset()

        tasks = list(self._bg_tasks)
        self._bg_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        if client is not None:
            if notify_char is not None and client.is_connected:
                try:
                    await client.stop_notify(notify_char)
                except Exception:  # noqa: BLE001
                    _LOGGER.debug("Ignoring stop_notify error during disconnect", exc_info=True)
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Ignoring BLE disconnect error", exc_info=True)

        if notify_state and was_connected:
            self._emit_state()

    async def async_start_charging(self) -> None:
        """Send the DP 0x12 start-charging command (0x02)."""
        await self._async_write_packet(build_start_charging())

    async def async_stop_charging(self) -> None:
        """Send the DP 0x12 stop-charging command (0x01)."""
        await self._async_write_packet(build_stop_charging())

    async def async_set_max_current(self, amps: int) -> None:
        """Send the DP 0x04 command to set the max charging current (6-16 A)."""
        if amps < MIN_CHARGING_AMPS or amps > MAX_CHARGING_AMPS:
            raise ValueError(
                f"charging current {amps} A out of range [{MIN_CHARGING_AMPS}, {MAX_CHARGING_AMPS}]"
            )
        await self._async_write_packet(build_set_max_current(amps))

    async def async_set_plug_and_charge(self, enabled: bool) -> None:
        """Send the DP 0x0E command toggling Plug and Charge (True) vs Anti-theft (False)."""
        await self._async_write_packet(build_set_plug_and_charge(enabled))

    async def _async_write_packet(self, frame: bytes) -> None:
        client = self._client
        write_char = self._write_char
        if not self._state.connected or client is None or write_char is None:
            raise BleakError("not connected")

        async with self._write_lock:
            client = self._client
            write_char = self._write_char
            if not self._state.connected or client is None or write_char is None:
                raise BleakError("not connected")
            try:
                await client.write_gatt_char(
                    write_char,
                    frame,
                    response=self._write_with_response,
                )
            except Exception as err:
                if is_link_lost_write_error(err):
                    self._signal_disconnect(f"write_error: {err}")
                raise
            _LOGGER.debug("BLE TX (%s): %s", self._address, frame.hex())

    def _schedule_protocol_reply(self, frame: bytes, label: str) -> None:
        """Schedule an asynchronous protocol reply (0x0D auth / 0xFA ACK) from a sync callback."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _LOGGER.debug("No running event loop to send %s", label)
            return

        async def _send() -> None:
            try:
                await self._async_write_packet(frame)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Failed to send %s: %s", label, err)

        task = loop.create_task(_send())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def _on_notify(
        self, _sender: BleakGATTCharacteristic | int, data: bytearray
    ) -> None:
        """Handle an incoming BLE GATT notification chunk."""
        self._last_activity = time.monotonic()
        frames = self._accumulator.push(data)
        for raw_frame in frames:
            self._handle_frame(raw_frame)

    def _handle_frame(self, raw: bytes) -> None:
        try:
            msg = decode_frame(raw)
        except ProtocolError as err:
            _LOGGER.warning("BLE frame decode error: %s (raw=%s)", err, raw.hex())
            return

        if msg.msg_type == MSG_TYPE_AUTH_REQ:
            _LOGGER.debug(
                "RX AuthReq (0x0E); sending 0x0D auth response (name=%s)",
                self._connected_name,
            )
            resp = build_auth_response(self._connected_name, self._user_id)
            self._schedule_protocol_reply(resp, "0x0D auth response")

        elif msg.msg_type == MSG_TYPE_AUTH_RESULT:
            ok = (
                msg.sub_type == 0x02
                and len(msg.payload) > 0
                and msg.payload[0] == 0x01
            )
            _LOGGER.debug(
                "RX AuthResult (0x10): ok=%s sub_type=0x%02X payload=%s",
                ok,
                msg.sub_type,
                msg.payload.hex(),
            )

        elif msg.msg_type == MSG_TYPE_CONNECT_STATUS:
            _LOGGER.debug(
                "RX ConnectStatus (0x02); sending ACK (payload=%s)",
                msg.payload.hex(),
            )
            self._schedule_protocol_reply(
                build_ack(MSG_TYPE_CONNECT_STATUS), "0x02 ACK"
            )

        elif msg.msg_type in (MSG_TYPE_PROPERTY_JSON1, MSG_TYPE_PROPERTY_JSON2):
            json_payload = msg.payload
            if json_payload and json_payload[0] != ord("{"):
                idx = json_payload.find(b"{")
                if idx >= 0:
                    json_payload = json_payload[idx:]
            _LOGGER.debug(
                "RX PropertyJSON (0x%02X, sub_type=0x%02X): %s",
                msg.msg_type,
                msg.sub_type,
                json_payload.decode("utf-8", errors="replace"),
            )
            try:
                changed = self._state.apply_property_json(json_payload)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("PropertyJSON parse error: %s", err)
                return
            if changed:
                self._emit_state()

        elif msg.msg_type == MSG_TYPE_DP_REPORT:
            try:
                dp = decode_dp(msg.payload)
            except ProtocolError as err:
                _LOGGER.warning(
                    "DP decode error: %s (payload=%s)", err, msg.payload.hex()
                )
                return
            _LOGGER.debug("RX DP (0x07): key=0x%04X val=%s", dp.key, dp.value.hex())
            try:
                changed = self._state.apply_dp(dp)
            except ProtocolError as err:
                _LOGGER.warning("DP apply error: %s", err)
                return
            if changed:
                self._emit_state()

        elif msg.msg_type == MSG_TYPE_DEVICE_INFO_JSON:
            _LOGGER.debug(
                "RX DeviceInfoJSON (0xFB): %s",
                msg.payload.decode("utf-8", errors="replace"),
            )

        elif msg.msg_type == MSG_TYPE_ACK:
            if len(msg.payload) >= 2:
                _LOGGER.debug(
                    "RX ACK (0xFA): acked=0x%02X status=0x%02X sub_type=0x%02X",
                    msg.payload[0],
                    msg.payload[1],
                    msg.sub_type,
                )

        else:
            _LOGGER.debug(
                "RX unhandled BLE message: msg_type=0x%02X payload=%s",
                msg.msg_type,
                msg.payload.hex(),
            )

    def _signal_disconnect(self, reason: str) -> None:
        if not self._disconnect_event.is_set():
            self._disconnect_reason = reason
            self._disconnect_event.set()

    def _emit_state(self) -> None:
        if self._on_state_change is not None:
            self._on_state_change(self._state.snapshot())
