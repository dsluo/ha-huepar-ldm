"""Connection handling for the meter."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from enum import Enum, auto
import logging
import time

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later

from . import protocol

_LOGGER = logging.getLogger(__name__)

READING_TIMEOUT = 2.0
SECOND_READING_TIMEOUT = 5.0
TOTAL_DELAY = 0.5
TOTAL_ATTEMPTS = 3
TILT_INTERVAL = 1.0
# Commands are not acknowledged, and one sent right before disconnecting is lost.
DISCONNECT_DELAY = 0.5
# The laser stays on while measuring continuously, so never leave it running.
CONTINUOUS_LIMIT = 60.0
STATUS_TIMEOUT = 1.0
STATUS_ATTEMPTS = 3
STOP_TIMEOUT = 2.0
STOP_ATTEMPTS = 3
RETRY_COOLDOWN = 5.0


ERROR_TEXT = {
    10: "battery too low",
    15: "target out of range",
    16: "signal too weak; try a lighter surface or move closer",
    18: "too much light; shade the target or try a less reflective surface",
    26: "the result can't be calculated from these measurements",
}


class Topic(Enum):
    """What changed, so entities only write when their own value did."""

    CONNECTION = auto()
    DISTANCE = auto()
    TOTAL = auto()
    TOTAL_AREA = auto()
    TOTAL_VOLUME = auto()
    AREA = auto()
    VOLUME = auto()
    STATUS = auto()
    TILT = auto()
    ERROR = auto()
    FIRMWARE = auto()


TOTAL_TOPICS = {
    protocol.MODE_SINGLE: Topic.TOTAL,
    protocol.MODE_AREA: Topic.TOTAL_AREA,
    protocol.MODE_VOLUME: Topic.TOTAL_VOLUME,
}

type Listener = Callable[[Topic], None]


class HueparMeter:
    """Stay connected to the meter whenever it is switched on."""

    def __init__(self, hass: HomeAssistant, address: str, name: str) -> None:
        """Initialize."""
        self.hass = hass
        self.address = address
        self.name = name
        self._clear()
        self.firmware: str | None = None
        self._client: BleakClientWithServiceCache | None = None
        self._connect_task: asyncio.Task[None] | None = None
        self._retry_after = 0.0
        self._stopped = False
        self._measure_lock = asyncio.Lock()
        self._reading_event = asyncio.Event()
        self._error_code: int | None = None
        self._status_event = asyncio.Event()
        self._stored_event = asyncio.Event()
        self._returned_event = asyncio.Event()
        self._stored: protocol.Result | None = None
        self._total_task: asyncio.Task[None] | None = None
        self._tilt_users = 0
        self._tilt_time = 0.0
        self._continuous_started = False
        self._cancel_limit: Callable[[], None] | None = None
        self._listeners: set[Listener] = set()

    def _clear(self) -> None:
        """Forget readings, so reconnecting doesn't look like a new measurement."""
        self.distance: protocol.Result | None = None
        self.totals: dict[int, float] = {}
        self.area: protocol.Result | None = None
        self.volume: protocol.Result | None = None
        self.status: protocol.Status | None = None
        self.tilt: protocol.Tilt | None = None
        self.error: int | None = None

    @property
    def connected(self) -> bool:
        """Return whether the meter is connected and ready."""
        return self._client is not None and self._client.is_connected

    @property
    def mode(self) -> int | None:
        """Return the measuring mode."""
        return self.status.mode if self.status else None

    @callback
    def async_add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call listener on every change. Return a function that removes it."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def _notify_listeners(self, topic: Topic) -> None:
        for listener in list(self._listeners):
            listener(topic)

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
            self._notify_listeners(Topic.CONNECTION)
            await self._write(protocol.GET_VERSION)
            await self._request_status()
            if self._continuous_started and self.mode in (
                protocol.MODE_SINGLE,
                protocol.MODE_CONTINUOUS,
            ):
                # The connection dropped before the laser was confirmed off.
                await self.async_stop_continuous()
            self._continuous_started = False
            # The meter keeps sending tilt after a connection drops, so also
            # turn it off if nobody wants it.
            await self._write(
                protocol.START_TILT if self._tilt_users else protocol.STOP_TILT
            )
        except (BleakError, TimeoutError, HomeAssistantError) as err:
            _LOGGER.debug("%s: connection failed: %s", self.name, err)
            self._retry_after = time.monotonic() + RETRY_COOLDOWN
            self._drop()
            if client is not None:
                await self._disconnect(client)
        except asyncio.CancelledError:
            self._client = None
            if client is not None:
                await self._disconnect(client)
            raise
        finally:
            self._connect_task = None

    async def _request_status(self) -> None:
        """Ask for battery and settings, again if the meter doesn't answer."""
        self._status_event.clear()
        for _ in range(STATUS_ATTEMPTS):
            await self._write(protocol.GET_STATUS)
            try:
                async with asyncio.timeout(STATUS_TIMEOUT):
                    await self._status_event.wait()
            except TimeoutError:
                continue
            return
        _LOGGER.debug("%s: did not report its status", self.name)

    async def _disconnect(self, client: BleakClientWithServiceCache) -> None:
        try:
            await client.disconnect()
        except (BleakError, TimeoutError) as err:
            _LOGGER.debug("%s: disconnect failed: %s", self.name, err)

    @callback
    def _on_disconnect(self, client: BleakClientWithServiceCache) -> None:
        if client is self._client:
            self._drop()

    @callback
    def _drop(self) -> None:
        """Mark the meter as disconnected."""
        if self._client is None:
            return
        self._client = None
        self._clear()
        self._cancel_continuous_limit()
        if self._total_task is not None:
            self._total_task.cancel()
        self._notify_listeners(Topic.CONNECTION)

    @callback
    def _on_data(self, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        message = protocol.parse(bytes(data))
        _LOGGER.debug("%s: received %s: %s", self.name, data.hex(" "), message)
        match message:
            case protocol.Result():
                self._on_result(message)
            case protocol.Continuous(meters):
                self.distance = protocol.Result(protocol.MODE_CONTINUOUS, meters)
                self._notify_listeners(Topic.DISTANCE)
            case protocol.Stored(result):
                self._stored = result
                self._stored_event.set()
            case protocol.Status():
                changed = message != self.status
                self.status = message
                self._status_event.set()
                if message.mode not in (protocol.MODE_SINGLE, protocol.MODE_CONTINUOUS):
                    # Someone is using another mode, so leave the meter alone.
                    self._continuous_started = False
                    self._cancel_continuous_limit()
                if changed:
                    self._notify_listeners(Topic.STATUS)
            case protocol.Tilt():
                now = time.monotonic()
                if now - self._tilt_time >= TILT_INTERVAL and message != self.tilt:
                    self._tilt_time = now
                    self.tilt = message
                    self._notify_listeners(Topic.TILT)
            case protocol.MeterError(code):
                self.error = self._error_code = code
                self._reading_event.set()
                self._notify_listeners(Topic.ERROR)
            case protocol.Returned():
                self._returned_event.set()
            case protocol.Firmware(version):
                self.firmware = version
                self._notify_listeners(Topic.FIRMWARE)

    @callback
    def _on_result(self, result: protocol.Result) -> None:
        """Handle a finished measurement, or one step of one."""
        self._error_code = None
        self._reading_event.set()
        if self.error is not None:
            self.error = None
            self._notify_listeners(Topic.ERROR)
        if result.value is None:
            return
        if result.mode == protocol.MODE_AREA:
            self.area = result
            self._notify_listeners(Topic.AREA)
        elif result.mode == protocol.MODE_VOLUME:
            self.volume = result
            self._notify_listeners(Topic.VOLUME)
        else:
            self.distance = result
            self._notify_listeners(Topic.DISTANCE)
        if result.mode in TOTAL_TOPICS:
            if self._total_task is not None:
                self._total_task.cancel()
            self._total_task = self.hass.async_create_background_task(
                self._update_total(result, result.value),
                f"huepar_ldm total {self.address}",
            )

    async def _update_total(self, result: protocol.Result, reading: float) -> None:
        """Read the running total.

        The meter never says whether + or - was used, but it stores the total
        in place of the reading. Ask again if it hasn't stored this one yet.
        """
        topic = TOTAL_TOPICS[result.mode]
        previous = self.totals.get(result.mode)
        possible = {round(reading, 5)}
        if previous is not None:
            possible |= {round(previous + s * reading, 5) for s in (1, -1)}
        for attempt in range(1, TOTAL_ATTEMPTS + 1):
            await asyncio.sleep(TOTAL_DELAY)
            self._stored = None
            self._stored_event.clear()
            try:
                await self._write(protocol.GET_LAST_STORED)
                async with asyncio.timeout(STATUS_TIMEOUT):
                    await self._stored_event.wait()
            except TimeoutError:
                continue
            except HomeAssistantError:
                return
            if self._stored is not None and self._stored.mode == result.mode:
                value = self._stored.value
                # Areas and volumes are stored with their lengths, which tells
                # us it is the right one. A single reading has nothing else:
                # with no earlier total to check against, a different value may be
                # a running total or just not stored yet, so only trust it last.
                if result.lengths:
                    trusted = self._stored.lengths == result.lengths
                else:
                    last_chance = previous is None and attempt == TOTAL_ATTEMPTS
                    trusted = last_chance or (
                        value is not None and round(value, 5) in possible
                    )
                if value is not None and trusted:
                    self.totals[result.mode] = value
                    self._notify_listeners(topic)
                    return
        # Better unknown than a total that doesn't follow from the reading.
        self.totals.pop(result.mode, None)
        self._notify_listeners(topic)

    async def _write(self, packet: bytes) -> None:
        if (client := self._client) is None:
            raise HomeAssistantError(f"{self.name} is not connected; turn it on")
        try:
            await client.write_gatt_char(protocol.CHAR_COMMAND, packet, response=False)
        except (BleakError, TimeoutError) as err:
            raise HomeAssistantError(f"Could not send to {self.name}: {err}") from err

    async def async_send(self, packet: bytes) -> None:
        """Send a setting. The meter confirms with a status message."""
        await self._write(packet)

    async def async_start_continuous(self) -> None:
        """Turn the laser on and measure until stopped, or for a minute."""
        await self._write(protocol.set_mode(protocol.MODE_CONTINUOUS))
        self._continuous_started = True
        self._cancel_continuous_limit()

        async def _limit(_now: object) -> None:
            self._cancel_limit = None
            try:
                await self.async_stop_continuous()
            except HomeAssistantError as err:
                _LOGGER.warning("%s: could not stop measuring: %s", self.name, err)

        self._cancel_limit = async_call_later(self.hass, CONTINUOUS_LIMIT, _limit)

    async def async_stop_continuous(self) -> None:
        """Stop measuring and turn the laser off.

        Going back to single mode stops the readings but leaves the laser on for
        aiming, so follow it with RETURN. Commands can get lost, so wait for the
        meter to confirm each one.
        """
        await self._confirmed(
            protocol.set_mode(protocol.MODE_SINGLE),
            self._status_event,
            lambda: self.mode == protocol.MODE_SINGLE,
        )
        await self._confirmed(protocol.RETURN, self._returned_event, lambda: True)
        self._continuous_started = False
        self._cancel_continuous_limit()

    async def _confirmed(
        self, packet: bytes, event: asyncio.Event, done: Callable[[], bool]
    ) -> None:
        """Send a command, repeating it until the meter confirms."""
        for _ in range(STOP_ATTEMPTS):
            event.clear()
            await self._write(packet)
            try:
                async with asyncio.timeout(STOP_TIMEOUT):
                    await event.wait()
                    while not done():
                        event.clear()
                        await event.wait()
            except TimeoutError:
                continue
            return
        raise HomeAssistantError(
            f"{self.name} did not confirm that it stopped. The laser may still be "
            "on; press OFF on the meter"
        )

    @callback
    def _cancel_continuous_limit(self) -> None:
        if self._cancel_limit is not None:
            self._cancel_limit()
            self._cancel_limit = None

    async def async_add_tilt_user(self) -> None:
        """Start tilt reports for the first entity that wants them."""
        self._tilt_users += 1
        if self._tilt_users == 1 and self.connected:
            await self._write(protocol.START_TILT)

    async def async_remove_tilt_user(self) -> None:
        """Stop tilt reports when no entity wants them."""
        self._tilt_users -= 1
        if not self._tilt_users and self.connected:
            try:
                await self._write(protocol.STOP_TILT)
            except HomeAssistantError as err:
                _LOGGER.debug("%s: could not stop tilt: %s", self.name, err)

    async def async_measure(self) -> None:
        """Take a reading, or the next step of a multi-step mode.

        The command acts like the main button: with the laser off, the first
        press only turns it on, so press again if no reading arrives.
        """
        if self.mode == protocol.MODE_CONTINUOUS:
            raise HomeAssistantError(
                f"{self.name} is measuring continuously; stop that first"
            )
        async with self._measure_lock:
            self._reading_event.clear()
            for wait in (READING_TIMEOUT, SECOND_READING_TIMEOUT):
                await self._write(protocol.PRESS_MEASURE)
                try:
                    async with asyncio.timeout(wait):
                        await self._reading_event.wait()
                except TimeoutError:
                    continue
                if (code := self._error_code) is not None:
                    text = ERROR_TEXT.get(code, "unknown error")
                    raise HomeAssistantError(f"{self.name}: {text} (Err {code})")
                return
        raise HomeAssistantError(f"{self.name} did not return a reading")

    async def async_stop(self) -> None:
        """Disconnect and stay disconnected."""
        self._stopped = True
        if (task := self._connect_task) is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if (client := self._client) is not None:
            if self._continuous_started:
                try:
                    await self.async_stop_continuous()
                except HomeAssistantError as err:
                    _LOGGER.warning("%s: could not stop measuring: %s", self.name, err)
            await asyncio.sleep(DISCONNECT_DELAY)
            self._drop()
            await self._disconnect(client)
