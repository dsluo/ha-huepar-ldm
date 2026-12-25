"""Measure button."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HueparConfigEntry
from .entity import HueparEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HueparConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the button."""
    async_add_entities([MeasureButton(entry.runtime_data, "measure")])


class MeasureButton(HueparEntity, ButtonEntity):
    """Fire the laser and take a reading."""

    async def async_press(self) -> None:
        """Take a reading."""
        await self._meter.async_measure()
