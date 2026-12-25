# Huepar laser distance meter for Home Assistant

Custom integration for Huepar S-series Bluetooth meters. Checked against one
S120G-BT, firmware 1.0.11. The protocol is described in [PROTOCOL.md](PROTOCOL.md).

## Install

1. Copy `custom_components/huepar_ldm` into `custom_components/` in your Home
   Assistant config folder.
2. Restart Home Assistant.
3. Close the Huepar app and turn the meter on. It should appear under
   **Settings > Devices & services** as discovered.

## Entities

| Entity | What it does |
|---|---|
| Distance | The last result in single, continuous, triangle, height and two-point modes |
| Total | The running total when you use the meter's + and - buttons |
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
