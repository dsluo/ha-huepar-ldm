# /// script
# requires-python = ">=3.11"
# dependencies = ["bleak>=0.22"]
# ///
"""Talk to a Huepar S-series (LDM-S120 etc.) laser distance meter over BLE.

Finds the meter by advertised name, dumps its GATT table, subscribes to every
notify/indicate characteristic, optionally sends commands, and logs every
packet (hex + checksum checks) to stdout and captures/<timestamp>.jsonl.

  uv run ldm.py --scan                      # list nearby BLE devices
  uv run ldm.py --probe --listen 90         # info commands, then listen
  uv run ldm.py --measure 3                 # take 3 readings remotely
  uv run ldm.py --send f1040101 --listen 30 # send (checksum appended), listen
  uv run ldm.py --send-raw f104010106       # send exactly these bytes
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from bleak import BleakClient, BleakScanner

NAME_PREFIX = "LDM"
CHAR_TX = "0000ae01-0000-1000-8000-00805f9b34fb"

# Commands from https://s120.supported.systems/developer/reference/commands/
# (without checksum; ck8 is appended when sent)
PROBE = [
    ("GET_DEVICE_MAC", "f10302"),
    ("GET_DEVICE_VERSION", "f10303"),
    ("GET_DEVICE_BASE_INFO", "f1020201"),
    ("CLICK_MEASURE_BUTTON", "f1040101"),
]

T0 = time.monotonic()
LOG = None


def ck8(body: bytes) -> int:
    return sum(body) & 0xFF


def with_ck(hexstr: str) -> bytes:
    b = bytes.fromhex(hexstr.replace(" ", ""))
    return b + bytes([ck8(b[1:])])


def describe(data: bytes) -> str:
    notes = []
    if data[:1] == b"\xf1" and len(data) >= 3:
        if ck8(data[1:-1]) == data[-1]:
            notes.append("ck8 ok")
        if len(data) >= 4 and (sum(data[1:-2]) & 0xFFFF) == int.from_bytes(data[-2:], "big"):
            notes.append("ck16 ok")
        if not notes:
            notes.append("no ck match")
        # Measurement: F1 04 01 00 LEN [setting, 01 31 50, 24-bit distance in 0.01 mm] CK16
        if data[1:3] == b"\x04\x01" and len(data) >= 12:
            mm = int.from_bytes(data[-5:-2], "big") / 100
            notes.append(f"DIST {mm / 1000:.3f} m = {mm / 304.8:.3f} ft (setting byte {data[5]:02x})")
    else:
        notes.append("not F1-framed")
    asc = "".join(chr(c) if 32 <= c < 127 else "." for c in data)
    return f"[{', '.join(notes)}] ascii={asc!r}"


def log(kind: str, **fields):
    t = time.monotonic() - T0
    rec = {"t": round(t, 3), "kind": kind, **fields}
    if LOG:
        LOG.write(json.dumps(rec) + "\n")
        LOG.flush()
    extra = " ".join(f"{k}={v}" for k, v in fields.items() if k not in ("hex", "note"))
    line = f"{t:8.3f}  {kind:<6} {extra}"
    if "hex" in fields:
        line += f"  {fields['hex']}  {fields.get('note', '')}"
    print(line, flush=True)


def short(uuid: str) -> str:
    u = uuid.lower()
    return u[4:8] if u.endswith("-0000-1000-8000-00805f9b34fb") else u


async def scan(seconds: float):
    found = await BleakScanner.discover(timeout=seconds, return_adv=True)
    rows = sorted(found.values(), key=lambda da: -(da[1].rssi or -999))
    for d, ad in rows:
        name = ad.local_name or d.name or ""
        mark = "  <== meter?" if name.startswith(NAME_PREFIX) else ""
        print(f"{ad.rssi:>4} dBm  {d.address}  {name!r}  svc={ad.service_uuids} mfr={ {k: v.hex() for k, v in ad.manufacturer_data.items()} }{mark}")


async def run(args):
    print(f"Waiting up to {args.wait:.0f}s for a device named {NAME_PREFIX}* (turn the meter on)...", flush=True)
    adv_seen = {}

    def match(d, ad):
        name = ad.local_name or d.name or ""
        if name.startswith(NAME_PREFIX):
            adv_seen["ad"] = ad
            return True
        return False

    dev = await BleakScanner.find_device_by_filter(match, timeout=args.wait)
    if not dev:
        sys.exit("Meter not found. Is it on, and not connected to the phone app?")
    ad = adv_seen.get("ad")
    log("found", name=dev.name, address=dev.address, rssi=getattr(ad, "rssi", None),
        svc=getattr(ad, "service_uuids", None),
        mfr={k: v.hex() for k, v in (ad.manufacturer_data.items() if ad else [])})

    disconnected = asyncio.Event()

    def on_disconnect(_):
        log("disc")
        disconnected.set()

    async with BleakClient(dev, disconnected_callback=on_disconnect) as client:
        log("conn", mtu=client.mtu_size)
        subs = []
        for svc in client.services:
            print(f"  service {short(svc.uuid)}  {svc.description}")
            for ch in svc.characteristics:
                val = ""
                if "read" in ch.properties:
                    try:
                        val = f"  value={bytes(await client.read_gatt_char(ch)).hex()}"
                    except Exception as e:
                        val = f"  read failed: {e}"
                print(f"    char {short(ch.uuid)}  {ch.properties}{val}")
                if {"notify", "indicate"} & set(ch.properties):
                    subs.append(ch)

        measured = asyncio.Event()
        for ch in subs:
            name = short(ch.uuid)

            def handler(_c, data: bytearray, name=name):
                b = bytes(data)
                log("rx", char=name, len=len(b), hex=b.hex(" "), note=describe(b))
                if b[:3] == b"\xf1\x04\x01":
                    measured.set()

            try:
                await client.start_notify(ch, handler)
                log("sub", char=name)
            except Exception as e:
                log("subfail", char=name, err=str(e))

        sends = []
        if args.probe:
            sends += [(label, with_ck(h)) for label, h in PROBE]
        sends += [("send", with_ck(h)) for h in args.send]
        sends += [("raw", bytes.fromhex(h.replace(" ", ""))) for h in args.send_raw]

        for label, pkt in sends:
            if disconnected.is_set():
                break
            log("tx", label=label, hex=pkt.hex(" "))
            await client.write_gatt_char(CHAR_TX, pkt, response=False)
            await asyncio.sleep(args.gap)

        # The measure command acts like the meter's main button: if the laser is
        # off, the first press only turns it on. Press, wait, press again if needed.
        for i in range(args.measure):
            for attempt in (1, 2):
                if disconnected.is_set():
                    break
                measured.clear()
                pkt = with_ck("f1040101")
                log("tx", label=f"measure {i + 1} press {attempt}", hex=pkt.hex(" "))
                await client.write_gatt_char(CHAR_TX, pkt, response=False)
                try:
                    await asyncio.wait_for(measured.wait(), timeout=2.0)
                    break
                except asyncio.TimeoutError:
                    log("note", msg="no reading after 2 s (laser was off?)")
            await asyncio.sleep(args.gap)

        if args.listen and not disconnected.is_set():
            print(f"Listening {args.listen:.0f}s. Press the measure button on the meter, change modes/units, etc.", flush=True)
            try:
                await asyncio.wait_for(disconnected.wait(), timeout=args.listen)
            except asyncio.TimeoutError:
                pass
    log("done")


def main():
    global LOG
    p = argparse.ArgumentParser()
    p.add_argument("--scan", action="store_true", help="just list nearby BLE devices")
    p.add_argument("--scan-time", type=float, default=8)
    p.add_argument("--wait", type=float, default=60, help="seconds to wait for the meter to appear")
    p.add_argument("--probe", action="store_true", help="send the known info commands + one measure")
    p.add_argument("--send", action="append", default=[], help="hex without checksum (ck8 appended)")
    p.add_argument("--send-raw", action="append", default=[], help="hex sent as-is")
    p.add_argument("--measure", type=int, default=0, help="take N readings, pressing twice if needed")
    p.add_argument("--gap", type=float, default=2.0, help="seconds between sends")
    p.add_argument("--listen", type=float, default=0, help="seconds to listen after sending")
    args = p.parse_args()

    if args.scan:
        asyncio.run(scan(args.scan_time))
        return

    cap = Path(__file__).parent / "captures"
    cap.mkdir(exist_ok=True)
    path = cap / f"{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    LOG = path.open("w")
    print(f"Logging to {path}", flush=True)
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
