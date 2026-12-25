"""Sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    DEGREE,
    PERCENTAGE,
    EntityCategory,
    UnitOfArea,
    UnitOfLength,
    UnitOfVolume,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HueparConfigEntry
from .device import HueparMeter, Topic
from .entity import HueparEntity
from .protocol import (
    ERRORS,
    MODE_AREA,
    MODE_CONTINUOUS,
    MODE_SINGLE,
    MODE_VOLUME,
    MODES,
    Result,
)

MODE_NAMES = {**MODES, MODE_CONTINUOUS: "continuous"}


@dataclass(frozen=True, kw_only=True)
class HueparSensorDescription(SensorEntityDescription):
    """Describes a sensor."""

    topic: Topic
    value_fn: Callable[[HueparMeter], float | str | None]
    attributes_fn: Callable[[HueparMeter], dict[str, Any] | None] = lambda _: None


def _value(result: Result | None) -> float | None:
    return result.value if result else None


def _details(result: Result | None) -> dict[str, Any] | None:
    """Return how a result was measured. Lengths are always in meters."""
    if result is None:
        return None
    details: dict[str, Any] = {"mode": MODE_NAMES.get(result.mode, "unknown")}
    if result.lengths:
        details["lengths_m"] = list(result.lengths)
    if result.angle is not None:
        details["angle"] = result.angle
    return details


def _error(meter: HueparMeter) -> str:
    return "none" if meter.error is None else ERRORS.get(meter.error, "other")


# force_update: two equal readings in a row are still two measurements.
SENSORS = (
    HueparSensorDescription(
        key="distance",
        topic=Topic.DISTANCE,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfLength.METERS,
        suggested_display_precision=3,
        force_update=True,
        value_fn=lambda meter: _value(meter.distance),
        attributes_fn=lambda meter: _details(meter.distance),
    ),
    HueparSensorDescription(
        key="total",
        topic=Topic.TOTAL,
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfLength.METERS,
        suggested_display_precision=3,
        force_update=True,
        value_fn=lambda meter: meter.totals.get(MODE_SINGLE),
    ),
    HueparSensorDescription(
        key="area",
        topic=Topic.AREA,
        device_class=SensorDeviceClass.AREA,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfArea.SQUARE_METERS,
        suggested_display_precision=3,
        force_update=True,
        value_fn=lambda meter: _value(meter.area),
        attributes_fn=lambda meter: _details(meter.area),
    ),
    # No state class: Home Assistant only allows totals for this device class.
    HueparSensorDescription(
        key="volume",
        topic=Topic.VOLUME,
        device_class=SensorDeviceClass.VOLUME,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=3,
        force_update=True,
        value_fn=lambda meter: _value(meter.volume),
        attributes_fn=lambda meter: _details(meter.volume),
    ),
    HueparSensorDescription(
        key="total_area",
        topic=Topic.TOTAL_AREA,
        device_class=SensorDeviceClass.AREA,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfArea.SQUARE_METERS,
        suggested_display_precision=3,
        force_update=True,
        value_fn=lambda meter: meter.totals.get(MODE_AREA),
    ),
    HueparSensorDescription(
        key="total_volume",
        topic=Topic.TOTAL_VOLUME,
        device_class=SensorDeviceClass.VOLUME,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=3,
        force_update=True,
        value_fn=lambda meter: meter.totals.get(MODE_VOLUME),
    ),
    HueparSensorDescription(
        key="battery",
        topic=Topic.STATUS,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda meter: meter.status.battery if meter.status else None,
    ),
    HueparSensorDescription(
        key="error",
        topic=Topic.ERROR,
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=["none", *ERRORS.values(), "other"],
        value_fn=_error,
        attributes_fn=lambda meter: {"code": meter.error},
    ),
)

TILT_SENSORS = (
    HueparSensorDescription(
        key="tilt_x",
        topic=Topic.TILT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=DEGREE,
        suggested_display_precision=1,
        entity_registry_enabled_default=False,
        value_fn=lambda meter: meter.tilt.x if meter.tilt else None,
    ),
    HueparSensorDescription(
        key="tilt_y",
        topic=Topic.TILT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=DEGREE,
        suggested_display_precision=1,
        entity_registry_enabled_default=False,
        value_fn=lambda meter: meter.tilt.y if meter.tilt else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HueparConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    meter = entry.runtime_data
    async_add_entities(
        [
            *(HueparSensor(meter, description) for description in SENSORS),
            *(TiltSensor(meter, description) for description in TILT_SENSORS),
        ]
    )


class HueparSensor(HueparEntity, SensorEntity):
    """A sensor fed by the meter's notifications."""

    entity_description: HueparSensorDescription

    def __init__(
        self, meter: HueparMeter, description: HueparSensorDescription
    ) -> None:
        """Initialize."""
        super().__init__(meter, description.key)
        self.entity_description = description
        self._topic = description.topic

    @property
    def native_value(self) -> float | str | None:
        """Return the latest value."""
        return self.entity_description.value_fn(self._meter)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return details of the measurement."""
        return self.entity_description.attributes_fn(self._meter)


class TiltSensor(HueparSensor):
    """A tilt axis. The meter only reports tilt while one of these is enabled."""

    async def async_added_to_hass(self) -> None:
        """Ask for tilt reports."""
        await super().async_added_to_hass()
        await self._meter.async_add_tilt_user()

    async def async_will_remove_from_hass(self) -> None:
        """Stop tilt reports."""
        await self._meter.async_remove_tilt_user()
