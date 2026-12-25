"""Huepar LDM packet building and parsing. See PROTOCOL.md for the evidence."""

from __future__ import annotations

from dataclasses import dataclass
import json

CHAR_COMMAND = "0000ae01-0000-1000-8000-00805f9b34fb"
CHAR_DATA = "0000ae02-0000-1000-8000-00805f9b34fb"

MODE_SINGLE = 0x01
MODE_CONTINUOUS = 0x02
MODE_AREA = 0x03
MODE_VOLUME = 0x04

# Codes checked against the meter's screen. Mode 00 is its stored-measurements
# screen. Continuous is left out because selecting it turns the laser on.
UNITS = {1: "m", 2: "ft", 3: "in", 4: "in_fraction", 5: "ft_in_fraction"}
REFERENCES = {1: "front", 2: "middle", 3: "back"}
MODES = {
    MODE_SINGLE: "single",
    MODE_AREA: "area",
    MODE_VOLUME: "volume",
    0x07: "height_angle",
    0x08: "triangle",
    0x0A: "triangle_full",
    0x0B: "triangle_partial",
    0x10: "two_point",
}
ERRORS = {
    10: "battery_low",
    15: "out_of_range",
    16: "weak_signal",
    18: "strong_signal",
    26: "calculation",
}


@dataclass(frozen=True)
class Result:
    """A measurement. value is None until the last step of a multi-step mode."""

    mode: int
    value: float | None
    lengths: tuple[float, ...] = ()
    angle: float | None = None


@dataclass(frozen=True)
class Stored:
    """A measurement from the meter's memory."""

    result: Result


@dataclass(frozen=True)
class Continuous:
    """One reading from continuous measuring."""

    meters: float


@dataclass(frozen=True)
class Status:
    """Battery and settings."""

    battery: int
    reference: int
    unit: int
    mode: int


@dataclass(frozen=True)
class Tilt:
    """Tilt in degrees."""

    x: float
    y: float


@dataclass(frozen=True)
class MeterError:
    """A failed measurement. code is the number on the screen."""

    code: int


@dataclass(frozen=True)
class Firmware:
    """The meter's firmware version."""

    version: str


@dataclass(frozen=True)
class Returned:
    """The meter accepted RETURN."""


type Message = (
    Result | Stored | Continuous | Status | Tilt | MeterError | Firmware | Returned
)


def command(*body: int) -> bytes:
    """Frame a command: F1, body, 1-byte sum."""
    return bytes([0xF1, *body, sum(body) & 0xFF])


GET_VERSION = command(0x03, 0x03)
GET_STATUS = command(0x02, 0x02, 0x01)
GET_LAST_STORED = command(0x03, 0x01, 0x01)
PRESS_MEASURE = command(0x04, 0x01, 0x01)
# Acts like a short press of OFF. In single mode that turns the laser off, but on the
# stored-measurements screen it deletes one, so only send it in a known mode.
RETURN = command(0x04, 0x00, 0x01)
START_TILT = command(0x02, 0x03, 0x01)
STOP_TILT = command(0x02, 0x03, 0x00)


def set_mode(code: int) -> bytes:
    """Build the command that changes the measuring mode."""
    return command(0x01, 0x01, code)


def set_reference(code: int) -> bytes:
    """Build the command that changes the reference point."""
    return command(0x01, 0x02, code)


def set_unit(code: int) -> bytes:
    """Build the command that changes the display unit."""
    return command(0x01, 0x03, code)


def _parse_result(payload: bytes) -> Result | None:
    """Parse unit, mode, then tagged entries."""
    if len(payload) < 2:
        return None
    lengths: list[float] = []
    angle = value = None
    rest = payload[2:]
    while rest:
        kind, sign = rest[0] >> 4, 1 if rest[0] & 0x0F else -1
        if kind == 1 and len(rest) >= 3:
            angle = sign * int.from_bytes(rest[1:3], "big") / 10
            rest = rest[3:]
        # 0x50 may be a number of decimals. Reject anything else, not guess.
        elif kind in (2, 3) and len(rest) >= 5 and rest[1] == 0x50:
            number = sign * int.from_bytes(rest[2:5], "big") / 100_000
            if kind == 2:
                lengths.append(number)
            else:
                value = number
            rest = rest[5:]
        else:
            return None
    return Result(payload[1], value, tuple(lengths), angle)


def _tilt_axis(high: int, low: int) -> float:
    """Decode one axis: 0x10 in the high byte means positive."""
    size = ((high & 0x0F) << 8 | low) / 10
    return size if high & 0x10 or not size else -size


def parse(data: bytes) -> Message | None:
    """Parse one notification. Return None if it is unknown or corrupt."""
    if data[:1] == b"{":
        try:
            return Firmware(str(json.loads(data.rstrip(b"\0"))["fv"]))
        except (ValueError, KeyError):
            return None

    # The meter confirms this command by repeating it.
    if data == RETURN:
        return Returned()

    # Errors use command framing. The code is the screen's decimal digits in hex.
    if len(data) == 5 and data[:3] == b"\xf1\x05\x01":
        digits = f"{data[3]:02x}"
        if sum(data[1:4]) & 0xFF != data[4] or not digits.isdecimal():
            return None
        return MeterError(int(digits))

    # Replies: F1 type subtype 00 length payload, 2-byte checksum. Short setting
    # events are ignored, as the full status always follows them.
    if len(data) < 7 or data[0] != 0xF1 or len(data) != 7 + data[4]:
        return None
    if sum(data[1:-2]) & 0xFFFF != int.from_bytes(data[-2:], "big"):
        return None
    payload = data[5:-2]
    match data[1], data[2]:
        case 0x02, 0x01 if len(payload) == 4:
            return Tilt(_tilt_axis(*payload[:2]), _tilt_axis(*payload[2:]))
        case 0x02, 0x02 if len(payload) == 4:
            return Status(*payload)
        case 0x03, 0x01:
            result = _parse_result(payload)
            return Stored(result) if result else None
        case 0x04, 0x01:
            return _parse_result(payload)
        case 0x04, 0x02 if len(payload) == 5 and payload[1] == 0x50:
            return Continuous(int.from_bytes(payload[2:5], "big") / 100_000)
    return None
