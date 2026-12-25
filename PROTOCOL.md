# Huepar S120G-BT BLE protocol: verified findings

Verified against a live capture (`captures/20261220-175359.jsonl`) from the
meter's own screen readings. Where this differs from
https://s120.supported.systems/developer/, this file wins.

## Device

- Advertises as `LDM-S120G eeff` (last 4 hex of its address, replaced here). No service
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

## Tilt

`F1 02 03 01 06` starts tilt reports and `F1 02 03 00 05` stops them. While on,
the meter sends about 7 a second:

`F1 02 01 00 04 | XH XL | YH YL | CK16`

Reports carry on after a disconnect, until stopped, and measuring works normally while
they are on. Commands get no acknowledgement: a stop sent about 20 ms before
disconnecting never took effect, so wait before closing the connection.

Each axis is a 12-bit number in tenths of a degree, plus a sign bit: `10` set in
the high byte means positive, clear means negative. Checked against the screen:
`10 F1 10 38` was X +24.1, Y +5.6. `00 03` is X -0.3.

## Modes

The last payload byte of the base-info reply is the mode, not a constant:
`BB RR UU MM` (`BB` is battery and `RR` is the reference point, both below). The meter sends this reply again whenever the mode changes.

**Set mode:** `F1 01 01 MM CK8`. The meter echoes it and sends base info.
Tried with 01, 03 and 10 (`captures/`, 2026-12-25). **Setting 02 turns
the laser on** and starts measuring; setting 01 stops the readings within about
a second, **but the laser stays on** for aiming until the 30 s timer. Send `F1 04 00 01
05` after it to turn the laser off. The site's stop command, `F1 04 03 00 07`, does nothing.

| MM | Mode |
|---|---|
| 00 | the stored-measurements screen |
| 01 | single |
| 02 | continuous |
| 03 | area |
| 04 | volume |
| 07 | height and distance from one slanted shot plus tilt |
| 08 | triangle: slanted side and base give height |
| 0A | two triangles, full height: shots up, level, down (or any outer, level, outer) |
| 0B | two triangles, part of the height: shots top, middle, level |
| 10 | distance between two points: two shots from one spot plus the angle turned |

## Return

`F1 04 00 01 05` acts like a short press of OFF, and the meter confirms by sending the
same bytes back. In single mode it turns the laser off. Checked by pressing measure
afterwards, which only gives a reading if the laser is already on: after setting mode
01 alone it did, and after this command it didn't. On the stored-measurements screen
OFF deletes an entry, so don't send this there.

## Reference point

`RR` in base info: 01 front, 02 middle (tripod), 03 back. Confirmed by stepping
through them on the meter. On a change the meter sends `F1 01 02 RR CK8`, then base
info. Sending the same bytes sets it; the icon on the screen followed.

## Battery

The first payload byte of base info is battery %: `3C` (60) with 2 bars on the
screen, `64` (100) with 3 bars after a battery swap. Only those two values have been
seen, so it may move in coarse steps. A fresh set read 100 on
connecting and 60 three seconds later, so treat it as a rough level.

## Errors

`F1 05 01 EE CK8` on `ae02`, where `EE` in hex is the number on the screen: `15` is
Err 15 and `16` is Err 16 (both captured). From the manual:

| Code | Meaning |
|---|---|
| 10 | battery too low |
| 15 | target out of range |
| 16 | signal too weak, or timed out |
| 18 | background too bright, or signal too strong |
| 26 | result can't be calculated or shown, e.g. a triangle's leg is longer than its slanted side |

## Results in every mode but continuous

`F1 04 01 00 LEN | UU MM | entries | CK16`. The single reading described above is
the one-entry case. Entries:

| Tag | Size | Contents |
|---|---|---|
| `11` | 3 | angle: 16-bit, tenths of a degree |
| `21 50` | 5 | measured or intermediate length: 24-bit, 1/100000 m |
| `31 50` | 5 | result: 24-bit, 1/100000 of m, m2 or m3 depending on the mode |

The low digit of a tag is the sign: 1 is positive, 0 is negative, so `10` is a
negative angle and `30` a negative result.

The `5` in `50` may be the number of decimals, which would matter for results
over 167.77215, the most 24 bits can hold. Not checked.

In multi-step modes the meter sends a packet after each step with the entries so
far, and `31` appears only in the last. Checked against the screen: area
2.008 x 0.623 = 1.251 m2; volume 1.836 x 2.495 x 1.357 = 6.216 m3; mode 08 2.757,
2.249 -> 1.595 m. Mode 07 sends angle, slanted length, distance, height:
37.3 deg, 2.518, 2.003, 1.526 m. Mode 0A 2.744, 2.179, 2.395 -> 2.662 m. Mode 0B
2.867, 2.310, 2.224 -> 1.185 m. Mode 10 -57.3 deg, 2.076, 2.415 -> -2.173 m.

In mode 10 the first packet holds the tilt of the first shot. The second holds the
angle turned between the shots, both lengths, and the distance between the points,
which takes the sign of the angle.

## Continuous

`F1 04 02 00 05 | UU 50 D2 D1 D0 | CK16` about every 0.6 s, and `F1 04 03 00 07`
when it stops. No final result or min/max is sent. Stream max, min and last matched
the screen (2.253, 1.395, 2.021 m).

## Stored measurements

`F1 03 01 NN CK8` asks for the last `NN` measurements (`14` = 20, tried; the manual
says the meter keeps 30). They arrive one per packet, oldest first, over about half a
second, in the same layout as a live result but starting `F1 03 01` instead of
`F1 04 01`. Multi-step results are stored whole. There is no timestamp, number or
end marker. Continuous and failed measurements weren't in the list.

## Adding and subtracting

The + and - buttons work on the meter only. Each shot arrives as an ordinary single
reading, with nothing to say it was added or subtracted. The stored measurement,
though, holds the running total instead of the raw reading: shots of 2.406, 1.370 (+)
and 1.203 (-) were stored as 2.406, 3.776 and 2.573 m, matching the screen. So asking
for the newest stored measurement after a reading gives the total.

Areas work the same way: 0.956 x 2.005 and then + 1.047 x 1.669 sent 1.91678 and
1.74744 m2, and stored 1.91678 and 3.66422 m2. The stored entry keeps the lengths of
the last area, so it can be matched to the reading. Volumes do the same:
3.81687 and then - 0.04678 m3 was stored as 3.7701 m3.

## Still unknown

- Whether the address stays the same across power cycles. macOS gave the
  meter the same device ID after a power cycle, which suggests yes.
- A command for the sound setting. Muting and unmuting with the FUNC button sends
  nothing, base info has no field for it, and the site lists no command. `F1 01 04 00`
  was tried as the next number after mode, reference and unit: no reply, sound stayed on.
