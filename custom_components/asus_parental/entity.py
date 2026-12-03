"""Base entity bound to the screen-time engine."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .engine import ScreenTimeEngine


class EngineEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _platform = "sensor"

    def __init__(self, engine: ScreenTimeEngine, entry: ConfigEntry, key: str, name: str) -> None:
        self.engine = engine
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        # Stable, predictable IDs for dashboards (second child would get a _2 suffix)
        self.entity_id = f"{self._platform}.screen_time_{key}"
        self._attr_name = name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Інтернет: {engine.child_name}",
            manufacturer="ASUS parental control",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.engine.add_listener(self.async_write_ha_state))
