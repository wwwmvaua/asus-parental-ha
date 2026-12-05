"""Limits (parent) and warning lead times (child may change)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .engine import ScreenTimeEngine
from .entity import EngineEntity, ParentOnly


class SettingNumber(EngineEntity, ParentOnly, NumberEntity):
    _platform = "number"
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = 0
    _attr_native_step = 5
    parent_only = True

    def __init__(self, engine, entry, key, name, icon, max_value) -> None:
        super().__init__(engine, entry, key, name)
        self._key = key
        self._attr_icon = icon
        self._attr_native_max_value = max_value

    @property
    def native_value(self) -> int:
        return int(getattr(self.engine.s, self._key))

    async def async_set_native_value(self, value: float) -> None:
        if self.parent_only:
            await self._require_parent()
        await self.engine.async_set(self._key, int(value))


class WarnNumber(SettingNumber):
    parent_only = False
    _attr_native_step = 1
    _attr_entity_category = EntityCategory.CONFIG


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    engine: ScreenTimeEngine = entry.runtime_data.engine
    async_add_entities(
        [
            SettingNumber(engine, entry, "weekday_limit", "Будні: ліміт на день", "mdi:calendar-weekend-outline", 1440),
            SettingNumber(engine, entry, "weekend_limit", "Вихідні: ліміт на день", "mdi:calendar-weekend", 1440),
            SettingNumber(engine, entry, "weekend_session", "Вихідні: макс. сесія підряд", "mdi:timer-play-outline", 1440),
            SettingNumber(engine, entry, "weekend_pause", "Вихідні: перерва після сесії", "mdi:coffee-outline", 600),
            SettingNumber(engine, entry, "break_early", "Вихідні: перерву можна почати раніше на",
                          "mdi:coffee-to-go-outline", 120),
            SettingNumber(engine, entry, "weekly_cap", "Тижневий ліміт", "mdi:calendar-week", 10080),
            WarnNumber(engine, entry, "warn_first", "Перше попередження за", "mdi:bell-ring-outline", 120),
            WarnNumber(engine, entry, "warn_second", "Друге попередження за", "mdi:bell-alert-outline", 60),
        ]
    )
