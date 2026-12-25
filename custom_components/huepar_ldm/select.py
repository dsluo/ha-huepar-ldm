"""Selectors for the meter's own settings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HueparConfigEntry, protocol
from .device import HueparMeter, Topic
from .entity import HueparEntity


@dataclass(frozen=True, kw_only=True)
class HueparSelectDescription(SelectEntityDescription):
    """Describes a setting."""

    codes: dict[int, str]
    code_fn: Callable[[protocol.Status], int]
    command_fn: Callable[[int], bytes]


SELECTS = (
    HueparSelectDescription(
        key="mode",
        codes=protocol.MODES,
        code_fn=lambda status: status.mode,
        command_fn=protocol.set_mode,
    ),
    HueparSelectDescription(
        key="reference",
        entity_category=EntityCategory.CONFIG,
        codes=protocol.REFERENCES,
        code_fn=lambda status: status.reference,
        command_fn=protocol.set_reference,
    ),
    HueparSelectDescription(
        key="display_unit",
        entity_category=EntityCategory.CONFIG,
        codes=protocol.UNITS,
        code_fn=lambda status: status.unit,
        command_fn=protocol.set_unit,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HueparConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selectors."""
    async_add_entities(
        HueparSelect(entry.runtime_data, description) for description in SELECTS
    )


class HueparSelect(HueparEntity, SelectEntity):
    """A setting on the meter."""

    entity_description: HueparSelectDescription
    _topic = Topic.STATUS

    def __init__(
        self, meter: HueparMeter, description: HueparSelectDescription
    ) -> None:
        """Initialize."""
        super().__init__(meter, description.key)
        self.entity_description = description
        self._attr_options = list(description.codes.values())

    @property
    def current_option(self) -> str | None:
        """Return the setting, or None for one that can't be selected."""
        if (status := self._meter.status) is None:
            return None
        description = self.entity_description
        return description.codes.get(description.code_fn(status))

    async def async_select_option(self, option: str) -> None:
        """Change the setting."""
        description = self.entity_description
        code = next(c for c, name in description.codes.items() if name == option)
        await self._meter.async_send(description.command_fn(code))
