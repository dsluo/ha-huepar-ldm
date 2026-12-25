"""Continuous measuring switch."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HueparConfigEntry
from .device import Topic
from .entity import HueparEntity
from .protocol import MODE_CONTINUOUS


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HueparConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switch."""
    async_add_entities([ContinuousSwitch(entry.runtime_data, "continuous")])


class ContinuousSwitch(HueparEntity, SwitchEntity):
    """Keeps the laser on and measures, for up to a minute if started here."""

    _topic = Topic.STATUS

    @property
    def is_on(self) -> bool | None:
        """Return whether the meter is measuring continuously."""
        if (mode := self._meter.mode) is None:
            return None
        return mode == MODE_CONTINUOUS

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the laser on and start measuring."""
        await self._meter.async_start_continuous()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop measuring and turn the laser off."""
        await self._meter.async_stop_continuous()
