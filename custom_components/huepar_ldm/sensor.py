"""Distance sensor."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfLength
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HueparConfigEntry
from .device import HueparMeter
from .entity import HueparEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HueparConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensor."""
    async_add_entities([DistanceSensor(entry.runtime_data)])


class DistanceSensor(HueparEntity, SensorEntity):
    """The last reading. The meter always sends metric."""

    # Two equal readings in a row are still two measurements.
    _attr_force_update = True
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfLength.METERS
    _attr_suggested_display_precision = 3

    def __init__(self, meter: HueparMeter) -> None:
        """Initialize."""
        super().__init__(meter, "distance")

    @property
    def native_value(self) -> float | None:
        """Return the last reading."""
        return self._meter.distance
