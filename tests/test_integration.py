"""Run the integration in Home Assistant against a fake meter."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from bleak.exc import BleakError
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.huepar_ldm import device, protocol
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

ADDRESS = "AA:BB:CC:DD:EE:FF"
NAME = "LDM-S120G eeff"
INFO = SimpleNamespace(address=ADDRESS, name=NAME, connectable=True, device=object())
READING = bytes.fromhex("f1040100070201315003 10c40167")


def pkt(*body):
    """Frame a reply."""
    return b"\xf1" + bytes(body) + sum(body).to_bytes(2, "big")


def single(meters, stored=False):
    """Build a single reading, live or from memory."""
    sign = 0x31 if meters >= 0 else 0x30
    number = round(abs(meters) * 100_000).to_bytes(3, "big")
    return pkt(3 if stored else 4, 1, 0, 7, 2, 1, sign, 0x50, *number)


AREA_STEP = bytes.fromhex("f1040100070103215003106000f4")
AREA_DONE = bytes.fromhex("f1040100110103215003106021 5000f35c315001e8aa04d2")
VOLUME = bytes.fromhex("f104010016010421 5002cd30215003ce9c2150021214315009 7c31053e")
TWO_POINT = bytes.fromhex("f1040100140110 10023d2150032af0215003af5c30500350e90542")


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
        self.mode = 1
        self.reference = 3
        self.battery = 60
        self.stored = []
        self.error = None
        self.written = []
        self.lose = {}
        self.times = []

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

    async def write_gatt_char(self, char, cmd, response):
        assert char == protocol.CHAR_COMMAND and response is False
        self.written.append(cmd)
        self.times.append(asyncio.get_running_loop().time())
        if self.lose.get(cmd):
            self.lose[cmd] -= 1
            return
        if cmd == protocol.GET_VERSION:
            self.send(b'{"bv":"V1.2.2","fv":"1.0.11","i":"s120"}\0')
        elif cmd == protocol.GET_STATUS:
            if self.ignore_status:
                self.ignore_status -= 1
            else:
                self.send_base()
        elif cmd[:2] == b"\xf1\x01":
            setattr(self, {1: "mode", 2: "reference", 3: "unit"}[cmd[2]], cmd[3])
            if cmd[2] == 1 and cmd[3] == protocol.MODE_CONTINUOUS:
                self.laser = True  # going back to single leaves it on
            self.send(cmd)
            self.send_base()
        elif cmd == protocol.RETURN:
            self.laser = False
            self.send(cmd)
        elif cmd == protocol.GET_LAST_STORED and self.stored:
            self.send(self.stored.pop(0) if len(self.stored) > 1 else self.stored[0])
        elif cmd == protocol.PRESS_MEASURE:
            self.presses += 1
            if self.laser and self.error:
                self.send(self.error)
            elif self.laser and not self.dead:
                self.send(READING)
            self.laser = not self.laser

    def send_base(self):
        body = bytes(
            [2, 2, 0, 4, self.battery, self.reference, self.unit, self.mode]
        )
        self.send(b"\xf1" + body + sum(body).to_bytes(2, "big"))

    async def disconnect(self):
        self.closed_at = asyncio.get_running_loop().time()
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
        patch.object(device, "SECOND_READING_TIMEOUT", 0.05),
        patch.object(device, "TOTAL_DELAY", 0),
        patch.object(device, "STOP_TIMEOUT", 0.05),
        patch.object(device, "DISCONNECT_DELAY", 0.05),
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


@pytest.mark.parametrize(
    ("entity", "attribute", "codes"),
    [
        ("display_unit", "unit", protocol.UNITS),
        ("mode", "mode", protocol.MODES),
        ("reference_point", "reference", protocol.REFERENCES),
    ],
)
async def test_selects(hass, setup, entity, attribute, codes):
    entity_id = f"select.ldm_s120g_eeff_{entity}"
    await setup.advertise()
    for code, option in codes.items():
        # changed on the meter
        setattr(setup.meter, attribute, code)
        setup.meter.send_base()
        assert hass.states.get(entity_id).state == option
    for code, option in codes.items():
        # changed in Home Assistant
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity_id, "option": option},
            blocking=True,
        )
        assert getattr(setup.meter, attribute) == code
        assert hass.states.get(entity_id).state == option
    setattr(setup.meter, attribute, 0x7F)
    setup.meter.send_base()
    assert hass.states.get(entity_id).state == "unknown"


def state(hass, key, domain="sensor"):
    return hass.states.get(f"{domain}.ldm_s120g_eeff_{key}")


async def test_area_volume_and_two_point(hass, setup):
    await setup.advertise()
    setup.meter.send(AREA_STEP)
    assert state(hass, "area").state == "unknown"
    setup.meter.send(AREA_DONE)
    assert float(state(hass, "area").state) == 1.25098
    assert state(hass, "area").attributes["lengths_m"] == [2.008, 0.623]
    setup.meter.send(VOLUME)
    assert float(state(hass, "volume").state) == 6.21617
    assert state(hass, "distance").state == "unknown"
    setup.meter.send(TWO_POINT)
    distance = state(hass, "distance")
    assert float(distance.state) == -2.17321
    assert distance.attributes["mode"] == "two_point"
    assert distance.attributes["angle"] == -57.3


async def send_and_settle(hass, setup, reading, *stored):
    setup.meter.stored = [single(value, stored=True) for value in stored]
    setup.meter.send(single(reading))
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_total_follows_the_meter(hass, setup):
    """The session captured from the real meter, with + then -."""
    await setup.advertise()
    await send_and_settle(hass, setup, 2.406, 2.406)
    assert float(state(hass, "total_distance").state) == 2.406
    await send_and_settle(hass, setup, 1.370, 3.776)
    assert float(state(hass, "total_distance").state) == 3.776
    assert float(state(hass, "distance").state) == 1.370
    # the meter hasn't stored the new total yet when first asked
    await send_and_settle(hass, setup, 1.203, 3.776, 2.573)
    assert float(state(hass, "total_distance").state) == 2.573
    # a new measurement starts over
    await send_and_settle(hass, setup, 1.0, 1.0)
    assert float(state(hass, "total_distance").state) == 1.0


def area(first, second, value, stored=False):
    """Build an area result, live or from memory."""
    parts = b"".join(
        bytes([tag, 0x50]) + round(number * 100_000).to_bytes(3, "big")
        for tag, number in ((0x21, first), (0x21, second), (0x31, value))
    )
    return pkt(3 if stored else 4, 1, 0, 17, 1, 3, *parts)


async def test_total_area_follows_the_meter(hass, setup):
    """The session captured from the real meter, adding two areas."""
    await setup.advertise()
    first = area(0.956, 2.005, 1.91678, stored=True)
    setup.meter.stored = [first]
    setup.meter.send(area(0.956, 2.005, 1.91678))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(state(hass, "total_area").state) == 1.91678
    # not stored yet when first asked
    setup.meter.stored = [first, area(1.047, 1.669, 3.66422, stored=True)]
    setup.meter.send(area(1.047, 1.669, 1.74744))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(state(hass, "area").state) == 1.74744
    assert float(state(hass, "total_area").state) == 3.66422
    assert state(hass, "total_distance").state == "unknown"
    assert state(hass, "total_volume").state == "unknown"


async def test_total_area_ignores_another_measurement(hass, setup):
    await setup.advertise()
    setup.meter.stored = [area(1.0, 1.0, 1.0, stored=True)]
    setup.meter.send(area(2.0, 2.0, 4.0))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, "total_area").state == "unknown"


async def test_total_on_first_reading(hass, setup):
    await setup.advertise()
    # an older stored value is replaced in time
    await send_and_settle(hass, setup, 1.0, 9.0, 1.0)
    assert float(state(hass, "total_distance").state) == 1.0


async def test_total_joins_a_running_sum(hass, setup):
    await setup.advertise()
    await send_and_settle(hass, setup, 1.0, 5.0)
    assert float(state(hass, "total_distance").state) == 5.0


async def test_total_is_unknown_when_it_does_not_add_up(hass, setup):
    await setup.advertise()
    await send_and_settle(hass, setup, 1.0, 1.0)
    await send_and_settle(hass, setup, 2.0, 7.0)
    assert state(hass, "total_distance").state == "unknown"
    assert float(state(hass, "distance").state) == 2.0


async def test_unrelated_updates_do_not_repeat_a_reading(hass, setup):
    await setup.advertise()
    setup.meter.send(READING)
    before = state(hass, "distance").last_updated
    await asyncio.sleep(0.01)
    setup.meter.battery = 100
    setup.meter.send_base()
    assert state(hass, "battery").state == "100"
    assert state(hass, "distance").last_updated == before


async def test_error(hass, setup):
    await setup.advertise()
    assert state(hass, "error").state == "none"
    setup.meter.error = bytes.fromhex("f10501161c")
    with pytest.raises(HomeAssistantError, match=r"too weak.*Err 16"):
        await press(hass)
    assert state(hass, "error").state == "weak_signal"
    setup.meter.error = None
    await press(hass)
    assert state(hass, "error").state == "none"
    setup.meter.send(bytes.fromhex("f10501999f"))
    assert state(hass, "error").state == "other"


async def switch(hass, action):
    await hass.services.async_call(
        "switch",
        action,
        {"entity_id": "switch.ldm_s120g_eeff_continuous_measuring"},
        blocking=True,
    )


async def test_continuous(hass, setup):
    await setup.advertise()
    await switch(hass, "turn_on")
    assert setup.meter.mode == protocol.MODE_CONTINUOUS
    assert state(hass, "continuous_measuring", "switch").state == "on"
    setup.meter.send(bytes.fromhex("f1040200050150031574 00e8"))
    assert float(state(hass, "distance").state) == 2.021
    with pytest.raises(HomeAssistantError, match="continuously"):
        await press(hass)
    assert setup.meter.laser
    await switch(hass, "turn_off")
    assert setup.meter.mode == protocol.MODE_SINGLE
    assert not setup.meter.laser
    assert state(hass, "continuous_measuring", "switch").state == "off"


async def test_continuous_stops_after_a_minute(hass, setup):
    await setup.advertise()
    await switch(hass, "turn_on")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=50))
    await hass.async_block_till_done()
    assert setup.meter.mode == protocol.MODE_CONTINUOUS
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=62))
    await hass.async_block_till_done()
    assert setup.meter.mode == protocol.MODE_SINGLE
    assert not setup.meter.laser


async def test_limit_does_not_interrupt_another_mode(hass, setup):
    await setup.advertise()
    await switch(hass, "turn_on")
    setup.meter.mode = protocol.MODE_AREA
    setup.meter.send_base()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=62))
    await hass.async_block_till_done()
    assert setup.meter.mode == protocol.MODE_AREA
    assert protocol.RETURN not in setup.meter.written


async def test_meter_started_continuous_is_left_alone(hass, setup):
    await setup.advertise()
    setup.meter.mode = protocol.MODE_CONTINUOUS
    setup.meter.send_base()
    assert state(hass, "continuous_measuring", "switch").state == "on"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=62))
    await hass.async_block_till_done()
    setup.meter.drop()
    await setup.advertise()
    assert setup.meter.mode == protocol.MODE_CONTINUOUS


async def test_laser_is_stopped_after_a_dropped_connection(hass, setup):
    await setup.advertise()
    await switch(hass, "turn_on")
    setup.meter.drop()
    await hass.async_block_till_done()
    assert setup.meter.mode == protocol.MODE_CONTINUOUS
    await setup.advertise()
    assert setup.meter.mode == protocol.MODE_SINGLE
    assert not setup.meter.laser


async def test_laser_is_stopped_on_unload(hass, setup):
    await setup.advertise()
    await switch(hass, "turn_on")
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    assert setup.meter.mode == protocol.MODE_SINGLE
    assert not setup.meter.laser
    assert not setup.meter.is_connected


STOP_LASER = protocol.set_mode(protocol.MODE_SINGLE)


@pytest.mark.parametrize("lost", [STOP_LASER, protocol.RETURN])
async def test_lost_laser_stop_is_repeated(hass, setup, lost):
    await setup.advertise()
    await switch(hass, "turn_on")
    setup.meter.lose = {lost: 2}
    await switch(hass, "turn_off")
    assert setup.meter.mode == protocol.MODE_SINGLE
    assert not setup.meter.laser


@pytest.mark.parametrize("lost", [STOP_LASER, protocol.RETURN])
async def test_unconfirmed_laser_stop_is_reported(hass, setup, lost):
    await setup.advertise()
    await switch(hass, "turn_on")
    setup.meter.lose = {lost: 3}
    with pytest.raises(HomeAssistantError, match="laser may still be on"):
        await switch(hass, "turn_off")
    # trying again works, and so does the one minute limit
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=62))
    await hass.async_block_till_done()
    assert not setup.meter.laser


async def test_drop_before_the_laser_is_off(hass, setup):
    """The mode changed back, but the connection dropped before RETURN."""
    await setup.advertise()
    await switch(hass, "turn_on")
    setup.meter.mode = protocol.MODE_SINGLE
    setup.meter.drop()
    assert setup.meter.laser
    await setup.advertise()
    assert not setup.meter.laser


@pytest.mark.parametrize("lost", [STOP_LASER, protocol.RETURN])
async def test_unload_repeats_a_lost_laser_stop(hass, setup, lost):
    await setup.advertise()
    await switch(hass, "turn_on")
    setup.meter.lose = {lost: 1}
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    assert setup.meter.mode == protocol.MODE_SINGLE
    assert not setup.meter.laser
    assert setup.meter.closed_at - setup.meter.times[-1] >= 0.045


async def test_return_is_only_sent_to_stop_the_laser(hass, setup):
    """On the stored-measurements screen it would delete one."""
    await setup.advertise()
    await press(hass)
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    assert protocol.RETURN not in setup.meter.written


async def test_leftover_tilt_reports_are_stopped(hass, setup):
    """The meter keeps sending them after a connection drops."""
    await setup.advertise()
    assert setup.meter.written.count(protocol.STOP_TILT) == 1


async def test_tilt_is_off_by_default(hass, setup):
    await setup.advertise()
    assert state(hass, "tilt_x") is None
    assert protocol.START_TILT not in setup.meter.written


async def test_tilt(hass, setup):
    registry = er.async_get(hass)
    for axis in ("x", "y"):
        registry.async_update_entity(f"sensor.ldm_s120g_eeff_tilt_{axis}", disabled_by=None)
    assert await hass.config_entries.async_reload(setup.entry.entry_id)
    await hass.async_block_till_done()
    await setup.advertise()
    assert setup.meter.written.count(protocol.START_TILT) == 1
    setup.meter.send(bytes.fromhex("f10201000410f110380150"))
    assert float(state(hass, "tilt_x").state) == 24.1
    assert float(state(hass, "tilt_y").state) == 5.6
    # reports come about 7 times a second; only one a second is used
    setup.meter.send(bytes.fromhex("f1020100040003100000 1a"))
    assert float(state(hass, "tilt_x").state) == 24.1
    setup.entry.runtime_data._tilt_time = 0
    setup.meter.send(bytes.fromhex("f1020100040003100000 1a"))
    assert float(state(hass, "tilt_x").state) == -0.3
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    assert setup.meter.written[-1] == protocol.STOP_TILT
    # a command sent right before disconnecting is lost
    assert setup.meter.closed_at - setup.meter.times[-1] >= 0.045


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
