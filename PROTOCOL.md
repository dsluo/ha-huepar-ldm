# Huepar S120G-BT BLE protocol: verified findings

Verified against a live capture (`captures/20261220-175359.jsonl`) from the
meter's own screen readings. Where this differs from
https://s120.supported.systems/developer/, this file wins.

## Device

- Advertises as `LDM-S120G eeff` (last 4 hex of its address). No service
  UUIDs or manufacturer data in the advertisement: match on name `LDM-*`.
- Firmware reply: `{"bv":"V1.2.2","fv":"1.0.11","i":"s120"}`.
- No pairing. MTU negotiated to 185 on macOS.
- Stayed connected for 98 s, with gaps of up to 34 s between packets, and no
  idle disconnect.
- The USB-C port (the site says micro-USB; this unit has USB-C) is treated as power-only. Plugged into the Mac, no USB
  device or serial port appeared and nothing showed in the system log.

## GATT

Service `0000ae30-0000-1000-8000-00805f9b34fb`:

| Char | Properties | Use |
|---|---|---|
| `ae01` | write-without-response | commands |
| `ae02` | notify | all replies and events seen so far |
| `ae05` | indicate | nothing seen yet |

## Framing

- **Commands** (app to meter): `F1 TT SS PP CK8`, where CK8 = sum of the bytes after
  `F1`, mod 256.
- **Replies**: `F1 TT SS 00 LEN <payload> CK16`, where CK16 = 16-bit big-endian sum
  of every byte after `F1` up to the checksum. The site's 1-byte checksum is wrong here.
- **Short events** from the meter use the command format (`CK8`).
- The **firmware reply** is bare JSON plus a trailing `00`, with no `F1` frame.

## Confirmed commands

| Command | Bytes | Reply |
|---|---|---|
| Get MAC | `F1 03 02 05` | `F1 03 00 0C <12 ASCII hex> CK16` |
| Get version | `F1 03 03 06` | JSON (see above) |
| Get base info | `F1 02 02 01 05` | `F1 02 02 00 04 3C 03 XX 01 CK16` |
| Measure (remote) | `F1 04 01 01 06` | measurement, about 1 s later |

## Measurement

`F1 04 01 00 07 | SS 01 31 50 | D2 D1 D0 | CK16`

- `D2 D1 D0`: distance, 24-bit big-endian, in 0.01 mm. The meter always sends
  metric, whatever unit the display shows. Checked 4/4 against the screen.
- `SS`: follows the setting byte `XX` (below). `01 31 50` was constant.
- The meter also sends a reading when you press its own measure button, so
  polling isn't needed.

### Remote measure

`F1 04 01 01 06` acts like a press of the meter's main button, not "measure now":

- If the laser is off, the press only turns the laser on, and no reading comes back.
- If the laser is on, the press measures. The reading arrives 0.64 to 0.96 s
  later, and the laser turns off.

So a reliable remote reading is: press, wait about 2 s, and press again if no
reading arrived (`ldm.py --measure N`). Across 3 readings in
`captures/20261220-180753.jsonl`, each needed exactly two presses. The
reading (2.009 m) matched the screen (6.591 ft).

## Display unit

When the unit changes, by the meter's units button or by command, the meter sends:

```
F1 01 03 UU CK8
F1 02 02 00 04 3C 03 UU 01 CK16   (same as the base-info reply)
```

**Set unit:** send `F1 01 03 UU CK8`, the same bytes the meter sends.
Confirmed in `captures/20261220-180009.jsonl`: the meter echoes the command,
and base info reads back the new `UU`. The setting survives power-off.

The units button steps through the codes in order, then wraps to 01. The
developer pages' table is wrong, and the manual's list has a percent unit that
this meter doesn't show:

| UU | Unit | Evidence |
|---|---|---|
| 01 | m | confirmed: display changed ft to m when sent |
| 02 | ft | confirmed: display changed m to ft when sent |
| 03 | in | confirmed: screen showed inches after the button moved it on from ft |
| 04 | fractional in | confirmed: next on screen after 03 |
| 05 | ft + fractional in | confirmed: next on screen after 04, then back to m |

`3C` (60) may be battery %.

## Tilt

`F1 02 03 01 06` starts tilt reports and `F1 02 03 00 05` stops them. While on,
the meter sends about 7 a second:

`F1 02 01 00 04 | XH XL | YH YL | CK16`

Each axis is a 12-bit number in tenths of a degree, plus a sign bit: `10` set in
the high byte means positive, clear means negative. Checked against the screen:
`10 F1 10 38` was X +24.1, Y +5.6. `00 03` is X -0.3.

## Still unknown

- Area, volume and Pythagoras payloads.
- Whether the address stays the same across power cycles. macOS gave the
  meter the same device ID after a power cycle, which suggests yes.
