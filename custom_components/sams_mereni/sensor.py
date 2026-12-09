"""Senzory SAMS měření (teploty, vodoměry, spotřeby za období)."""
from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfTemperature, UnitOfVolume
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import CONF_SPACE_NAME, DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(SamsSensor(coordinator, entry, k) for k in coordinator.data or {})


class SamsSensor(CoordinatorEntity, SensorEntity):
    def __init__(self, coordinator, entry, key):
        super().__init__(coordinator)
        self._key = key
        kind = coordinator.data[key]["kind"]
        # unique_id a názvy záměrně navazují na starou integraci denostupnova (stejná entity_id)
        self._attr_unique_id = f"{DOMAIN}_{entry.unique_id}_{key}"
        self._attr_name = coordinator.data[key]["name"]
        # entity_id pevně z názvu (stejné jako u staré integrace), ať nezávisí na názvu/oblasti zařízení
        self.entity_id = f"sensor.{slugify(self._attr_name)}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"SAMS {entry.data.get(CONF_SPACE_NAME, '')}".strip(),
            manufacturer="SAMS",
        )
        if kind == "timestamp":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        elif kind == "temp":
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_state_class = SensorStateClass.MEASUREMENT
        else:
            self._attr_device_class = SensorDeviceClass.WATER
            self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
            if kind == "water":
                self._attr_state_class = SensorStateClass.TOTAL_INCREASING

    @property
    def _d(self):
        return self.coordinator.data.get(self._key)

    @property
    def available(self):
        return super().available and self._d is not None

    @property
    def native_value(self):
        return self._d["value"]

    @property
    def extra_state_attributes(self):
        d = self._d
        attrs = {"measured_at": d["time"].isoformat()}
        if "daily" in d:
            attrs["last_day_consumption_m3"] = d["daily"]
            attrs["last_day_consumption_date"] = d["daily_date"]
            attrs["reading_pending"] = d["pending"]
            attrs["reading_suspect"] = d["suspect"]
            attrs["daily_history"] = d["history"]
        if "estimated" in d:
            attrs["estimated"] = d["estimated"]
        return attrs
