"""Connection handling for the meter."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import time

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from . import protocol

_LOGGER = logging.getLogger(__name__)

READING_TIMEOUT = 2.0
STATUS_TIMEOUT = 1.0
STATUS_ATTEMPTS = 3
RETRY_COOLDOWN = 5.0


class HueparMeter:
    """Stay connected to the meter whenever it is switched on."""

    def __init__(self, hass: HomeAssistant, address: str, name: str) -> None:
        """Initialize."""
        self.hass = hass
        self.address = address
        self.name = name
        self.distance: float | None = None
        self.unit_code: int | None = None
        self.firmware: str | None = None
        self._client: BleakClientWithServiceCache | None = None
        self._connect_task: asyncio.Task[None] | None = None
        self._retry_after = 0.0
        self._stopped = False
        self._measure_lock = asyncio.Lock()
        self._reading_event = asyncio.Event()
        self._unit_event = asyncio.Event()
        self._listeners: set[Callable[[], None]] = set()

    @property
    def connected(self) -> bool:
        """Return whether the meter is connected and ready."""
        return self._client is not None and self._client.is_connected

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call listener on every change. Return a function that removes it."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def _notify_listeners(self) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def async_advertisement(self, info: bluetooth.BluetoothServiceInfoBleak) -> None:
        """Connect when the meter is heard. It only advertises while unconnected."""
        if (
            self._stopped
            or not info.connectable
            or self.connected
            or self._connect_task is not None
            or time.monotonic() < self._retry_after
        ):
            return
        self._connect_task = self.hass.async_create_background_task(
            self._connect(info), f"huepar_ldm connect {self.address}", eager_start=False
        )

    async def _connect(self, info: bluetooth.BluetoothServiceInfoBleak) -> None:
        client: BleakClientWithServiceCache | None = None
        try:
            client = await establish_connection(
                BleakClientWithServiceCache,
                info.device,
                self.name,
                self._on_disconnect,
                ble_device_callback=lambda: (
                    bluetooth.async_ble_device_from_address(
                        self.hass, self.address, connectable=True
                    )
                    or info.device
                ),
            )
            await client.start_notify(protocol.CHAR_DATA, self._on_data)
            self._client = client
            self._notify_listeners()
            await self._write(protocol.GET_VERSION)
            await self._request_unit()
        except (BleakError, TimeoutError, HomeAssistantError) as err:
            _LOGGER.debug("%s: connection failed: %s", self.name, err)
            self._retry_after = time.monotonic() + RETRY_COOLDOWN
            self._client = None
            if client is not None:
                await self._disconnect(client)
        except asyncio.CancelledError:
            self._client = None
            if client is not None:
                await self._disconnect(client)
            raise
        finally:
            self._connect_task = None
            self._notify_listeners()

    async def _request_unit(self) -> None:
        """Ask for the display unit, again if the meter doesn't answer."""
        self._unit_event.clear()
        for _ in range(STATUS_ATTEMPTS):
            await self._write(protocol.GET_BASE_INFO)
            try:
                async with asyncio.timeout(STATUS_TIMEOUT):
                    await self._unit_event.wait()
            except TimeoutError:
                continue
            return
        _LOGGER.debug("%s: did not report its display unit", self.name)

    async def _disconnect(self, client: BleakClientWithServiceCache) -> None:
        try:
            await client.disconnect()
        except (BleakError, TimeoutError) as err:
            _LOGGER.debug("%s: disconnect failed: %s", self.name, err)

    @callback
    def _on_disconnect(self, client: BleakClientWithServiceCache) -> None:
        if client is not self._client:
            return
        self._client = None
        # Forget the reading, so reconnecting doesn't look like a new measurement,
        # and the unit, which can be changed while disconnected.
        self.distance = None
        self.unit_code = None
        self._notify_listeners()

    @callback
    def _on_data(self, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        message = protocol.parse(bytes(data))
        _LOGGER.debug("%s: received %s: %s", self.name, data.hex(" "), message)
        match message:
            case protocol.Reading(meters):
                self.distance = meters
                self._reading_event.set()
            case protocol.DisplayUnit(code):
                self.unit_code = code
                self._unit_event.set()
            case protocol.Firmware(version):
                self.firmware = version
            case _:
                return
        self._notify_listeners()

    async def _write(self, packet: bytes) -> None:
        if (client := self._client) is None:
            raise HomeAssistantError(f"{self.name} is not connected; turn it on")
        try:
            await client.write_gatt_char(protocol.CHAR_COMMAND, packet, response=False)
        except (BleakError, TimeoutError) as err:
            raise HomeAssistantError(f"Could not send to {self.name}: {err}") from err

    async def async_set_unit(self, code: int) -> None:
        """Change the display unit. The meter confirms with an event."""
        await self._write(protocol.set_unit(code))

    async def async_measure(self) -> None:
        """Take a reading.

        The command acts like the main button: with the laser off, the first
        press only turns it on, so press again if no reading arrives.
        """
        async with self._measure_lock:
            self._reading_event.clear()
            for _ in range(2):
                await self._write(protocol.PRESS_MEASURE)
                try:
                    async with asyncio.timeout(READING_TIMEOUT):
                        await self._reading_event.wait()
                except TimeoutError:
                    continue
                return
        raise HomeAssistantError(f"{self.name} did not return a reading")

    async def async_stop(self) -> None:
        """Disconnect and stay disconnected."""
        self._stopped = True
        if (task := self._connect_task) is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if (client := self._client) is not None:
            self._client = None
            await self._disconnect(client)
