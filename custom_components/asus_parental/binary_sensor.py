"""Actual router state: is internet open on the managed devices right now."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import ParentalCoordinator
from .const import DOMAIN
from .engine import ScreenTimeEngine


class InternetOpenSensor(CoordinatorEntity[ParentalCoordinator], BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Інтернет на пристроях"

    def __init__(self, coordinator: ParentalCoordinator, engine: ScreenTimeEngine, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self.engine = engine
        self._attr_unique_id = f"{entry.entry_id}_internet_open"
        self.entity_id = "binary_sensor.screen_time_internet_open"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    def _managed(self):
        devs = self.coordinator.data.devices
        return [devs[m] for m in self.engine.devices if m in devs]

    @property
    def is_on(self) -> bool:
        managed = self._managed()
        return bool(managed) and any(not d.blocked for d in managed)

    @property
    def icon(self) -> str:
        return "mdi:web" if self.is_on else "mdi:web-off"

    @property
    def extra_state_attributes(self):
        return {d.name: ("відкрито" if not d.blocked else "заблоковано") for d in self._managed()}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    rd = entry.runtime_data
    async_add_entities([InternetOpenSensor(rd.coordinator, rd.engine, entry)])
