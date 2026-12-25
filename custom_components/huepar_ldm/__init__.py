"""Huepar laser distance meter integration."""

from __future__ import annotations

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant

from .device import HueparMeter

PLATFORMS = [Platform.BUTTON, Platform.SELECT, Platform.SENSOR, Platform.SWITCH]

type HueparConfigEntry = ConfigEntry[HueparMeter]


async def async_setup_entry(hass: HomeAssistant, entry: HueparConfigEntry) -> bool:
    """Set up a meter. It is usually off, so don't wait for it."""
    address: str = entry.data[CONF_ADDRESS]
    meter = entry.runtime_data = HueparMeter(hass, address, entry.title)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Fires on every advertisement. The normal callback skips unchanged ones,
    # and this meter's advertisement never changes.
    entry.async_on_unload(
        bluetooth.async_register_advertisement_callback(
            hass, meter.async_advertisement, address
        )
    )

    async def _stop(_event: Event) -> None:
        await meter.async_stop()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop)
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HueparConfigEntry) -> bool:
    """Unload a meter."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_stop()
    return unloaded
