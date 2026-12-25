"""Display unit selector."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HueparConfigEntry
from .entity import HueparEntity
from .protocol import UNITS


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HueparConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selector."""
    async_add_entities([DisplayUnitSelect(entry.runtime_data, "display_unit")])


class DisplayUnitSelect(HueparEntity, SelectEntity):
    """The unit on the meter's own screen."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(UNITS.values())

    @property
    def current_option(self) -> str | None:
        """Return the unit, or None for one we haven't identified."""
        return UNITS.get(self._meter.unit_code or 0)

    async def async_select_option(self, option: str) -> None:
        """Change the unit."""
        code = next(code for code, unit in UNITS.items() if unit == option)
        await self._meter.async_set_unit(code)
