"""Base entity."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import Entity

from .device import HueparMeter, Topic


class HueparEntity(Entity):
    """An entity that is available while the meter is connected."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _topic: Topic | None = None

    def __init__(self, meter: HueparMeter, key: str) -> None:
        """Initialize."""
        self._meter = meter
        self._attr_translation_key = key
        self._attr_unique_id = f"{meter.address}_{key}"
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, meter.address)},
            manufacturer="Huepar",
            model=meter.name.split(" ")[0].removeprefix("LDM-"),
            name=meter.name,
        )

    @property
    def available(self) -> bool:
        """Return whether the meter is connected."""
        return self._meter.connected

    async def async_added_to_hass(self) -> None:
        """Listen for updates."""
        self.async_on_remove(self._meter.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self, topic: Topic) -> None:
        if topic is Topic.FIRMWARE and self.device_entry and self._meter.firmware:
            if self.device_entry.sw_version != self._meter.firmware:
                dr.async_get(self.hass).async_update_device(
                    self.device_entry.id, sw_version=self._meter.firmware
                )
        if topic in (Topic.CONNECTION, self._topic):
            self.async_write_ha_state()
