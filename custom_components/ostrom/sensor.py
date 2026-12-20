"""Sensors for Ostrom."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfEnergy
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import OstromConfigEntry, OstromCoordinator, OstromData

PRICE_UNIT = "EUR/kWh"


def _today_prices(data: OstromData) -> list[float]:
    today = dt_util.now().date()
    return [
        p.total_eur_per_kwh
        for p in data.prices
        if dt_util.as_local(p.start).date() == today
    ]


def _price_attrs(data: OstromData) -> dict[str, Any]:
    return {
        "prices": [
            {
                "start": dt_util.as_local(p.start).isoformat(),
                "price": round(p.total_eur_per_kwh, 5),
            }
            for p in data.prices
        ]
    }


@dataclass(frozen=True, kw_only=True)
class OstromSensorDescription(SensorEntityDescription):
    """Describes an Ostrom sensor."""

    value_fn: Callable[[OstromData], Any]
    attrs_fn: Callable[[OstromData], dict[str, Any]] | None = None
    dynamic_only: bool = False


def _current_price(data: OstromData) -> float | None:
    price = data.price_at(dt_util.utcnow())
    return round(price.total_eur_per_kwh, 5) if price else None


def _current_spot(data: OstromData) -> float | None:
    price = data.price_at(dt_util.utcnow())
    return round(price.gross_kwh_price / 100, 5) if price else None


def _min_today(data: OstromData) -> float | None:
    values = _today_prices(data)
    return round(min(values), 5) if values else None


def _max_today(data: OstromData) -> float | None:
    values = _today_prices(data)
    return round(max(values), 5) if values else None


def _avg_today(data: OstromData) -> float | None:
    values = _today_prices(data)
    return round(sum(values) / len(values), 5) if values else None


SENSORS: tuple[OstromSensorDescription, ...] = (
    OstromSensorDescription(
        key="current_price",
        translation_key="current_price",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        value_fn=_current_price,
        attrs_fn=_price_attrs,
        dynamic_only=True,
    ),
    OstromSensorDescription(
        key="current_spot_price",
        translation_key="current_spot_price",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        value_fn=_current_spot,
        dynamic_only=True,
        entity_registry_enabled_default=False,
    ),
    OstromSensorDescription(
        key="lowest_price_today",
        translation_key="lowest_price_today",
        native_unit_of_measurement=PRICE_UNIT,
        suggested_display_precision=4,
        value_fn=_min_today,
        dynamic_only=True,
    ),
    OstromSensorDescription(
        key="highest_price_today",
        translation_key="highest_price_today",
        native_unit_of_measurement=PRICE_UNIT,
        suggested_display_precision=4,
        value_fn=_max_today,
        dynamic_only=True,
    ),
    OstromSensorDescription(
        key="average_price_today",
        translation_key="average_price_today",
        native_unit_of_measurement=PRICE_UNIT,
        suggested_display_precision=4,
        value_fn=_avg_today,
        dynamic_only=True,
    ),
    OstromSensorDescription(
        key="last_reading_time",
        translation_key="last_reading_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.last_reading.start if d.last_reading else None,
    ),
    OstromSensorDescription(
        key="last_reading_energy",
        translation_key="last_reading_energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
        value_fn=lambda d: d.last_reading.kwh if d.last_reading else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OstromConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Ostrom sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        OstromSensor(coordinator, description)
        for description in SENSORS
        if coordinator.is_dynamic or not description.dynamic_only
    )


class OstromSensor(CoordinatorEntity[OstromCoordinator], SensorEntity):
    """An Ostrom sensor."""

    _attr_has_entity_name = True
    entity_description: OstromSensorDescription

    def __init__(
        self, coordinator: OstromCoordinator, description: OstromSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        contract = coordinator.contract
        self._attr_unique_id = f"{coordinator.config_entry.unique_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(coordinator.config_entry.unique_id))},
            name=f"Ostrom {contract.id}",
            manufacturer="Ostrom",
            model=contract.product_code or None,
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Refresh the state at every full hour, when the price changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(self.hass, self._async_on_hour, minute=0, second=1)
        )

    @callback
    def _async_on_hour(self, _now: datetime) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> Any:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)
