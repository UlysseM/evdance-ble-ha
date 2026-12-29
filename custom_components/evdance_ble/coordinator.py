"""Home Assistant push coordinator managing a persistent EVDANCE BLE link."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
import time
from typing import TYPE_CHECKING

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import close_stale_connections_by_address

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .client import EvdanceClient, is_connect_abort_error
from .const import (
    CONF_DEVICE_NAME,
    CONF_USER_ID,
    DEFAULT_MAX_RECONNECT_DELAY,
    DEFAULT_RECONNECT_DELAY,
    DEFAULT_STABLE_CONNECTION_SEC,
    DEFAULT_WATCHDOG_INTERVAL,
    DEFAULT_WATCHDOG_TIMEOUT,
    DOMAIN,
    usable_device_name,
)
from .state import ChargerState

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)


def next_backoff(
    current: float,
    base: float = DEFAULT_RECONNECT_DELAY,
    maximum: float = DEFAULT_MAX_RECONNECT_DELAY,
) -> float:
    """Compute the next exponential reconnect backoff delay in seconds."""
    if base <= 0:
        base = DEFAULT_RECONNECT_DELAY
    if maximum < base:
        maximum = base
    if current < base:
        return base
    return min(current * 2.0, maximum)


class EvdanceCoordinator(DataUpdateCoordinator[ChargerState]):
    """Coordinate persistent BLE connection, telemetry updates, and control commands."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        watchdog_timeout: float = DEFAULT_WATCHDOG_TIMEOUT,
        watchdog_interval: float = DEFAULT_WATCHDOG_INTERVAL,
        reconnect_delay: float = DEFAULT_RECONNECT_DELAY,
        max_reconnect_delay: float = DEFAULT_MAX_RECONNECT_DELAY,
    ) -> None:
        self.address: str = entry.data[CONF_ADDRESS]
        self.formatted_mac: str = format_mac(self.address)
        self.device_name: str = entry.data.get(CONF_DEVICE_NAME, "") or entry.title
        self.user_id: str = entry.data.get(CONF_USER_ID, "")

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{self.formatted_mac}",
            update_interval=None,
        )
        self.data = ChargerState()

        self._watchdog_timeout = watchdog_timeout
        self._watchdog_interval = watchdog_interval
        self._reconnect_delay = reconnect_delay
        self._max_reconnect_delay = max(max_reconnect_delay, reconnect_delay)

        self._client = EvdanceClient(
            address=self.address,
            device_name=self.device_name,
            user_id=self.user_id,
            on_state_change=self._async_handle_state_change,
        )

        self._stop_event = asyncio.Event()
        self._advertisement_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._unsub_bluetooth: Callable[[], None] | None = None
        self._consecutive_failures = 0
        self._connect_count = 0
        self._last_error: str | None = None

    @property
    def client(self) -> EvdanceClient:
        """Return the underlying EVDANCE BLE protocol client."""
        return self._client

    @property
    def diagnostics_summary(self) -> dict[str, object]:
        """Return diagnostic counters and link status for HA diagnostics."""
        last_act = self._client.last_activity
        since_last = round(time.monotonic() - last_act, 1) if last_act > 0 else None
        return {
            "connected": self.data.connected,
            "has_telemetry": self.data.has_telemetry,
            "connect_count": self._connect_count,
            "consecutive_failures": self._consecutive_failures,
            "last_error": self._last_error,
            "seconds_since_last_activity": since_last,
            "disconnect_reason": self._client.disconnect_reason or None,
        }

    def async_start(self) -> None:
        """Register HA Bluetooth discovery callbacks and launch the reconnect loop."""
        if self._unsub_bluetooth is None:
            self._unsub_bluetooth = bluetooth.async_register_callback(
                self.hass,
                self._async_on_bluetooth_event,
                {"address": self.address, "connectable": True},
                BluetoothScanningMode.ACTIVE,
            )

        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = self.config_entry.async_create_background_task(
                self.hass,
                self._async_connection_loop(),
                name=f"{DOMAIN}_ble_{self.formatted_mac}",
            )

    async def async_stop(self, _event: Event | None = None) -> None:
        """Stop the reconnect loop and disconnect cleanly from the charger."""
        self._stop_event.set()
        self._advertisement_event.set()

        if self._unsub_bluetooth is not None:
            self._unsub_bluetooth()
            self._unsub_bluetooth = None

        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        await self._client.async_disconnect()

    @callback
    def _async_on_bluetooth_event(
        self,
        service_info: BluetoothServiceInfoBleak,
        _change: BluetoothChange,
    ) -> None:
        """Wake the reconnect loop immediately when the charger advertises nearby."""
        usable = usable_device_name(service_info.name, self.address)
        if usable:
            self.device_name = usable
            self._client.update_device_name(usable)
        if not self._client.is_connected:
            self._advertisement_event.set()

    @callback
    def _async_handle_state_change(self, state: ChargerState) -> None:
        """Push updated ChargerState to all Home Assistant entities."""
        self.async_set_updated_data(state)

    def _get_ble_device(self) -> BLEDevice | None:
        """Retrieve the freshest connectable BLEDevice from Home Assistant."""
        return bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )

    async def _async_connection_loop(self) -> None:
        """Maintain a persistent BLE connection using HA's Bluetooth adapters."""
        backoff = self._reconnect_delay

        try:
            while not self._stop_event.is_set():
                self._advertisement_event.clear()
                ble_device = self._get_ble_device()
                if ble_device is None:
                    self._last_error = "device_not_found"
                    _LOGGER.debug(
                        "EVDANCE charger %s not currently seen by Home Assistant Bluetooth; waiting",
                        self.address,
                    )
                    await self._async_wait_for_device_or_stop(backoff)
                    if self._advertisement_event.is_set():
                        backoff = self._reconnect_delay
                    else:
                        backoff = next_backoff(
                            backoff, self._reconnect_delay, self._max_reconnect_delay
                        )
                    continue

                try:
                    await self._client.async_connect(ble_device)
                except asyncio.CancelledError:
                    raise
                except Exception as err:  # noqa: BLE001
                    self._consecutive_failures += 1
                    self._last_error = str(err)
                    _LOGGER.warning(
                        "EVDANCE BLE connect to %s failed (attempt %d); retrying in %.0fs: %s",
                        self.address,
                        self._consecutive_failures,
                        backoff,
                        err,
                    )
                    if is_connect_abort_error(err):
                        try:
                            await close_stale_connections_by_address(self.address)
                        except Exception:  # noqa: BLE001
                            _LOGGER.debug(
                                "Failed to close stale BLE connections for %s",
                                self.address,
                                exc_info=True,
                            )
                    await self._async_sleep_or_stop(backoff)
                    backoff = next_backoff(
                        backoff, self._reconnect_delay, self._max_reconnect_delay
                    )
                    continue

                self._consecutive_failures = 0
                self._connect_count += 1
                self._last_error = None
                conn_start = time.monotonic()
                _LOGGER.info(
                    "Connected to EVDANCE charger %s (%s)",
                    self._client.connected_name,
                    self.address,
                )

                await self._async_monitor_connection(conn_start)

                if time.monotonic() - conn_start >= DEFAULT_STABLE_CONNECTION_SEC:
                    backoff = self._reconnect_delay
                else:
                    backoff = next_backoff(
                        backoff, self._reconnect_delay, self._max_reconnect_delay
                    )

                await self._client.async_disconnect()
                if not self._stop_event.is_set():
                    await self._async_sleep_or_stop(backoff)
        except asyncio.CancelledError:
            await self._client.async_disconnect()
            raise

    async def _async_monitor_connection(self, conn_start: float) -> None:
        """Wait until disconnect, stop signal, or telemetry watchdog expiry."""
        disconnect_event = self._client.disconnect_event
        while not self._stop_event.is_set():
            if disconnect_event.is_set():
                _LOGGER.warning(
                    "EVDANCE BLE connection to %s lost (%s); reconnecting",
                    self.address,
                    self._client.disconnect_reason,
                )
                return

            last_seen = max(conn_start, self._client.last_activity)
            since = time.monotonic() - last_seen
            if since > self._watchdog_timeout:
                _LOGGER.warning(
                    "EVDANCE BLE telemetry from %s stalled for %.0fs (>%.0fs); reconnecting",
                    self.address,
                    since,
                    self._watchdog_timeout,
                )
                return

            wait_stop = asyncio.create_task(self._stop_event.wait())
            wait_disc = asyncio.create_task(disconnect_event.wait())
            try:
                _done, pending = await asyncio.wait(
                    {wait_stop, wait_disc},
                    timeout=self._watchdog_interval,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
            except asyncio.CancelledError:
                wait_stop.cancel()
                wait_disc.cancel()
                await asyncio.gather(wait_stop, wait_disc, return_exceptions=True)
                raise

    async def _async_wait_for_device_or_stop(self, timeout: float) -> None:
        """Wait until an advertisement arrives, stop is signaled, or timeout elapses."""
        wait_stop = asyncio.create_task(self._stop_event.wait())
        wait_adv = asyncio.create_task(self._advertisement_event.wait())
        try:
            _done, pending = await asyncio.wait(
                {wait_stop, wait_adv},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        except asyncio.CancelledError:
            wait_stop.cancel()
            wait_adv.cancel()
            await asyncio.gather(wait_stop, wait_adv, return_exceptions=True)
            raise

    async def _async_sleep_or_stop(self, seconds: float) -> None:
        """Sleep up to `seconds`, waking early if shutdown is requested."""
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except TimeoutError:
            return

    async def async_start_charging(self) -> None:
        """Start charging on the connected EVDANCE charger."""
        await self._async_run_command("start charging", self._client.async_start_charging)

    async def async_stop_charging(self) -> None:
        """Stop charging on the connected EVDANCE charger."""
        await self._async_run_command("stop charging", self._client.async_stop_charging)

    async def async_set_max_current(self, amps: int) -> None:
        """Set maximum charging current limit in Amps (6-16 A)."""
        await self._async_run_command(
            f"set max current to {amps} A",
            lambda: self._client.async_set_max_current(amps),
        )

    async def async_set_plug_and_charge(self, enabled: bool) -> None:
        """Toggle Plug and Charge (True) vs Anti-theft mode (False)."""
        mode = "Plug and Charge" if enabled else "Anti-theft"
        await self._async_run_command(
            f"set working mode to {mode}",
            lambda: self._client.async_set_plug_and_charge(enabled),
        )

    async def _async_run_command(
        self, description: str, coro_factory: Callable[[], Awaitable[None]]
    ) -> None:
        try:
            await coro_factory()
        except (BleakError, ValueError) as err:
            raise HomeAssistantError(
                f"Failed to {description} on EVDANCE charger {self.address}: {err}"
            ) from err
