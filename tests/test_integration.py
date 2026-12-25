"""Run the integration in Home Assistant against a fake meter."""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from bleak.exc import BleakError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.huepar_ldm import device, protocol
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr

ADDRESS = "AA:BB:CC:DD:EE:FF"
NAME = "LDM-S120G eeff"
INFO = SimpleNamespace(address=ADDRESS, name=NAME, connectable=True, device=object())
READING = bytes.fromhex("f1040100070201315003 10c40167")


class FakeMeter:
    """Behaves like the captures: a press toggles the laser or measures."""

    def __init__(self):
        self.is_connected = False
        self.laser = False
        self.dead = False
        self.fail_connect = False
        self.connects = 0
        self.unit = 2
        self.presses = 0
        self.ignore_status = 0

    async def establish(self, _cls, _dev, _name, on_disconnect, **_kw):
        self.connects += 1
        if self.fail_connect:
            raise BleakError("nope")
        self.on_disconnect = on_disconnect
        self.is_connected = True
        return self

    async def start_notify(self, char, cb):
        assert char == protocol.CHAR_DATA
        self.send = lambda b: cb(None, bytearray(b))

    async def write_gatt_char(self, char, pkt, response):
        assert char == protocol.CHAR_COMMAND and response is False
        if pkt == protocol.GET_VERSION:
            self.send(b'{"bv":"V1.2.2","fv":"1.0.11","i":"s120"}\0')
        elif pkt == protocol.GET_BASE_INFO:
            if self.ignore_status:
                self.ignore_status -= 1
            else:
                self.send_base()
        elif pkt[:3] == b"\xf1\x01\x03":
            self.unit = pkt[3]
            self.send(pkt)
            self.send_base()
        elif pkt == protocol.PRESS_MEASURE:
            self.presses += 1
            if self.laser and not self.dead:
                self.send(READING)
            self.laser = not self.laser

    def send_base(self):
        body = bytes([2, 2, 0, 4, 0x3C, 3, self.unit, 1])
        self.send(b"\xf1" + body + sum(body).to_bytes(2, "big"))

    async def disconnect(self):
        self.drop()

    def drop(self):
        self.is_connected = False
        self.on_disconnect(self)


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations, enable_bluetooth):
    """Allow custom integrations and mock the Bluetooth stack."""


@pytest.fixture
async def setup(hass):
    meter = FakeMeter()
    callbacks = []

    def register(_hass, cb, address):
        assert address == ADDRESS
        callbacks.append(cb)
        return lambda: callbacks.remove(cb)

    entry = MockConfigEntry(
        domain="huepar_ldm", title=NAME, unique_id=ADDRESS, data={"address": ADDRESS}
    )
    entry.add_to_hass(hass)
    with (
        patch.object(device, "establish_connection", meter.establish),
        patch.object(device, "READING_TIMEOUT", 0.05),
        patch.object(device, "STATUS_TIMEOUT", 0.05),
        patch(
            "homeassistant.components.bluetooth.async_register_advertisement_callback",
            register,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        async def advertise():
            for cb in list(callbacks):
                cb(INFO)
            await hass.async_block_till_done(wait_background_tasks=True)

        yield SimpleNamespace(
            meter=meter, entry=entry, advertise=advertise, callbacks=callbacks
        )
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


DIST = "sensor.ldm_s120g_eeff_distance"
BUTTON = "button.ldm_s120g_eeff_measure"
UNIT = "select.ldm_s120g_eeff_display_unit"


async def press(hass):
    await hass.services.async_call(
        "button", "press", {"entity_id": BUTTON}, blocking=True
    )


async def test_lifecycle(hass, setup):
    assert hass.states.get(DIST).state == "unavailable"
    await setup.advertise()
    assert hass.states.get(DIST).state == "unknown"
    assert hass.states.get(UNIT).state == "ft"
    [dev] = dr.async_entries_for_config_entry(dr.async_get(hass), setup.entry.entry_id)
    assert (dev.sw_version, dev.model) == ("1.0.11", "S120G")

    # reading from the meter's own button
    setup.meter.send(READING)
    await hass.async_block_till_done()
    state = hass.states.get(DIST)
    assert float(state.state) == 2.009

    # an identical reading still counts as an update
    await asyncio.sleep(0.01)
    setup.meter.send(READING)
    await hass.async_block_till_done()
    assert hass.states.get(DIST).last_updated > state.last_updated

    # switched off, then on again: the old reading must not come back
    setup.meter.drop()
    await hass.async_block_till_done()
    assert hass.states.get(DIST).state == "unavailable"
    await setup.advertise()
    assert hass.states.get(DIST).state == "unknown"
    assert setup.meter.connects == 2
    await setup.advertise()
    assert setup.meter.connects == 2


@pytest.mark.parametrize(("laser", "presses"), [(False, 2), (True, 1)])
async def test_measure(hass, setup, laser, presses):
    await setup.advertise()
    setup.meter.laser = laser
    await press(hass)
    assert setup.meter.presses == presses
    assert float(hass.states.get(DIST).state) == 2.009


async def test_measure_no_reading(hass, setup):
    await setup.advertise()
    setup.meter.dead = True
    with pytest.raises(HomeAssistantError, match="did not return a reading"):
        await press(hass)
    assert setup.meter.presses == 2


async def test_unit(hass, setup):
    await setup.advertise()
    await hass.services.async_call(
        "select", "select_option", {"entity_id": UNIT, "option": "m"}, blocking=True
    )
    assert setup.meter.unit == 1
    assert hass.states.get(UNIT).state == "m"
    for code, option in protocol.UNITS.items():
        setup.meter.unit = code
        setup.meter.send_base()
        await hass.async_block_till_done()
        assert hass.states.get(UNIT).state == option
    setup.meter.unit = 9
    setup.meter.send_base()
    await hass.async_block_till_done()
    assert hass.states.get(UNIT).state == "unknown"


async def test_unit_request_is_retried(hass, setup):
    setup.meter.ignore_status = 2
    await setup.advertise()
    assert hass.states.get(UNIT).state == "ft"


async def test_silent_status_still_connects(hass, setup):
    setup.meter.ignore_status = 99
    await setup.advertise()
    assert hass.states.get(UNIT).state == "unknown"
    assert hass.states.get(DIST).state == "unknown"


async def test_old_unit_is_forgotten_on_disconnect(hass, setup):
    await setup.advertise()
    setup.meter.drop()
    setup.meter.ignore_status = 99
    await setup.advertise()
    assert hass.states.get(UNIT).state == "unknown"


async def test_failed_connect_backs_off_then_retries(hass, setup):
    setup.meter.fail_connect = True
    await setup.advertise()
    await setup.advertise()
    assert setup.meter.connects == 1
    setup.meter.fail_connect = False
    setup.entry.runtime_data._retry_after = 0
    await setup.advertise()
    assert hass.states.get(DIST).state == "unknown"


async def test_unload_disconnects(hass, setup):
    await setup.advertise()
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    assert not setup.meter.is_connected
    assert not setup.callbacks


async def test_discovery_flow(hass):
    result = await hass.config_entries.flow.async_init(
        "huepar_ldm", context={"source": SOURCE_BLUETOOTH}, data=INFO
    )
    assert result["step_id"] == "confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"
    assert (result["title"], result["data"]) == (NAME, {"address": ADDRESS})
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_init(
        "huepar_ldm", context={"source": SOURCE_BLUETOOTH}, data=INFO
    )
    assert result["reason"] == "already_configured"


async def test_user_flow(hass):
    target = "homeassistant.components.bluetooth.async_discovered_service_info"
    with patch(target, return_value=[]):
        result = await hass.config_entries.flow.async_init(
            "huepar_ldm", context={"source": SOURCE_USER}
        )
    assert result["reason"] == "no_devices_found"
    with patch(target, return_value=[INFO]):
        result = await hass.config_entries.flow.async_init(
            "huepar_ldm", context={"source": SOURCE_USER}
        )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"address": ADDRESS}
    )
    assert result["type"] == "create_entry"
