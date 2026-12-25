"""Huepar LDM packet building and parsing. See PROTOCOL.md for the evidence."""

from __future__ import annotations

from dataclasses import dataclass
import json

CHAR_COMMAND = "0000ae01-0000-1000-8000-00805f9b34fb"
CHAR_DATA = "0000ae02-0000-1000-8000-00805f9b34fb"

# Display unit codes, all checked against the meter's screen.
UNITS = {1: "m", 2: "ft", 3: "in", 4: "in_fraction", 5: "ft_in_fraction"}

MODE_SINGLE = 0x01


@dataclass(frozen=True)
class Reading:
    """A single distance measurement."""

    meters: float


@dataclass(frozen=True)
class DisplayUnit:
    """The unit code the meter's screen is using."""

    code: int


@dataclass(frozen=True)
class Firmware:
    """The meter's firmware version."""

    version: str


type Message = Reading | DisplayUnit | Firmware


def command(*body: int) -> bytes:
    """Frame a command: F1, body, 1-byte sum."""
    return bytes([0xF1, *body, sum(body) & 0xFF])


GET_VERSION = command(0x03, 0x03)
GET_BASE_INFO = command(0x02, 0x02, 0x01)
PRESS_MEASURE = command(0x04, 0x01, 0x01)


def set_unit(code: int) -> bytes:
    """Build the command that changes the display unit."""
    return command(0x01, 0x03, code)


def parse(data: bytes) -> Message | None:
    """Parse one notification. Return None if it is unknown or corrupt."""
    if data[:1] == b"{":
        try:
            return Firmware(str(json.loads(data.rstrip(b"\0"))["fv"]))
        except (ValueError, KeyError):
            return None

    # Unit change event: command framing, 1-byte checksum.
    if len(data) == 5 and data[:3] == b"\xf1\x01\x03":
        return DisplayUnit(data[3]) if sum(data[1:4]) & 0xFF == data[4] else None

    # Replies: F1 type subtype 00 length payload, 2-byte checksum.
    if len(data) < 7 or data[0] != 0xF1 or len(data) != 7 + data[4]:
        return None
    if sum(data[1:-2]) & 0xFFFF != int.from_bytes(data[-2:], "big"):
        return None
    payload = data[5:-2]
    if data[1:3] == b"\x02\x02" and len(payload) == 4:
        return DisplayUnit(payload[2])
    # Other modes (area, volume) are undecoded, so never report them as a distance.
    if data[1:3] == b"\x04\x01" and len(payload) == 7 and payload[1] == MODE_SINGLE:
        return Reading(int.from_bytes(payload[4:7], "big") / 100_000)
    return None
