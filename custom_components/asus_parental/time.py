"""Time window in which the internet may be used (parent only)."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .engine import ScreenTimeEngine, _parse_time
from .entity import EngineEntity, ParentOnly


class WindowTime(EngineEntity, ParentOnly, TimeEntity):
    _platform = "time"

    def __init__(self, engine, entry, key, name, icon) -> None:
        super().__init__(engine, entry, key, name)
        self._key = key
        self._attr_icon = icon

    @property
    def native_value(self) -> time:
        return _parse_time(getattr(self.engine.s, self._key))

    async def async_set_value(self, value: time) -> None:
        await self._require_parent()
        await self.engine.async_set(self._key, f"{value:%H:%M}")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    engine: ScreenTimeEngine = entry.runtime_data.engine
    async_add_entities(
        [
            WindowTime(engine, entry, "window_start", "Інтернет можна з", "mdi:clock-start"),
            WindowTime(engine, entry, "window_end", "Інтернет можна до", "mdi:clock-end"),
        ]
    )
