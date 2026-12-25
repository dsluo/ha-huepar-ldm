# Huepar laser distance meter for Home Assistant

Custom integration for Huepar S-series Bluetooth laser meters. Readings show up in Home
Assistant as you take them, and Home Assistant can take readings and change the meter's
settings.

Tested on one S120G-BT with firmware 1.0.11. Other meters whose Bluetooth name starts
with `LDM-S` should be discovered too, but are untested. Not affiliated with Huepar.

## Install

Needs Home Assistant 2026.10 or later and a Bluetooth adapter or
[ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy.html) in range.

1. In HACS, add `https://github.com/dsluo/ha-huepar-ldm` as a custom repository of type
   **Integration**, then download it. Or copy `custom_components/huepar_ldm` into
   `custom_components` in your Home Assistant config folder.
2. Restart Home Assistant.
3. Close the Huepar app and turn the meter on. It should appear as discovered under
   **Settings > Devices & services**.

## Entities

| Entity | What it does |
|---|---|
| Distance | The last result in single, continuous, triangle, height and two-point modes |
| Total distance, Total area, Total volume | The running total when you use the meter's + and - buttons |
| Area, Volume | The last area or volume |
| Measure | Fires the laser. In modes with several steps, takes the next one |
| Continuous measuring | Keeps the laser on and measures. Stops after a minute if started here |
| Mode, Reference point, Display unit | The meter's own settings |
| Battery | A rough level; only 60% and 100% have been seen |
| Error | Why the last measurement failed |
| Tilt X, Tilt Y | Off by default. Updated once a second while enabled |

Results list the mode, the individual lengths (always in meters) and any angle as
attributes. Everything is unavailable while the meter is off.

Home Assistant holds the Bluetooth connection while the meter is on, so the Huepar app
may not be able to connect. The meter's sound setting can't be read or changed over
Bluetooth, and measurements taken while disconnected are not imported.

## Develop

    pip install pytest-homeassistant-custom-component   # plus HA's bluetooth and usb requirements
    pytest

`ldm.py` talks to the meter directly from a computer, without Home Assistant.

## Laser safety

**Measure** and **Continuous measuring** turn the laser on remotely. Only use them when
you know where the meter is pointing. If the Bluetooth connection drops during
continuous measuring, Home Assistant can't turn the laser off until it reconnects.

## Credits

The protocol work started from the reverse-engineering notes at
[s120.supported.systems](https://s120.supported.systems/developer/).
[PROTOCOL.md](PROTOCOL.md) records what was checked against a real meter, including
where it differs. The Bluetooth address in the captures and tests is made up.
