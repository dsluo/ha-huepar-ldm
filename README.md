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

- **Distance**: the last reading, from the meter's button or from Home Assistant.
- **Measure**: fires the laser and takes a reading.
- **Display unit**: the unit on the meter's screen (meters, feet, inches, fractional
  inches, or feet and fractional inches).

All are unavailable while the meter is off. Home Assistant holds the Bluetooth
connection while the meter is on, so the Huepar app may not be able to connect.
Only single distance readings are supported; area, volume and other modes are ignored.

## Develop

    pip install pytest-homeassistant-custom-component   # plus HA's bluetooth and usb requirements
    pytest

`ldm.py` talks to the meter directly from a computer, without Home Assistant.
