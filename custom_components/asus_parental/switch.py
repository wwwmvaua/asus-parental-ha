"""Force block / holidays (parent) and warning switches (child may change)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .engine import ScreenTimeEngine
from .entity import EngineEntity, ParentOnly


class SettingSwitch(EngineEntity, ParentOnly, SwitchEntity):
    _platform = "switch"

    def __init__(self, engine, entry, key, name, icon, parent_only=True, config=False) -> None:
        super().__init__(engine, entry, key, name)
        self._key = key
        self._attr_icon = icon
        self._parent_only = parent_only
        if config:
            self._attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        return bool(getattr(self.engine.s, self._key))

    async def _set(self, value: bool) -> None:
        if self._parent_only:
            await self._require_parent()
        await self.engine.async_set(self._key, value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    engine: ScreenTimeEngine = entry.runtime_data.engine
    async_add_entities(
        [
            SettingSwitch(engine, entry, "force_block", "Примусове блокування", "mdi:web-cancel"),
            SettingSwitch(engine, entry, "holiday_mode", "Канікули (правила вихідних)", "mdi:beach"),
            SettingSwitch(engine, entry, "warn_phone", "Попередження на телефон", "mdi:cellphone-message",
                          parent_only=False, config=True),
            SettingSwitch(engine, entry, "warn_light", "Попередження світлом", "mdi:lightbulb-alert-outline",
                          parent_only=False, config=True),
        ]
    )
