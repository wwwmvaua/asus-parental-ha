"""Buttons for the child (start, pause, +30 min) and a warning test for parents."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_EXTRA_STEP
from .engine import ScreenTimeEngine
from .entity import EngineEntity, ParentOnly


class StartButton(EngineEntity, ButtonEntity):
    _platform = "button"
    _attr_icon = "mdi:play-circle"

    async def async_press(self) -> None:
        await self.engine.async_start_session()


class PauseButton(EngineEntity, ButtonEntity):
    _platform = "button"
    _attr_icon = "mdi:pause-circle"

    async def async_press(self) -> None:
        await self.engine.async_pause_session()


class ExtraButton(EngineEntity, ButtonEntity):
    _platform = "button"
    _attr_icon = "mdi:timer-plus"

    async def async_press(self) -> None:
        await self.engine.async_add_extra()


class TestWarningButton(EngineEntity, ParentOnly, ButtonEntity):
    _platform = "button"
    _attr_icon = "mdi:bell-check-outline"
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self._require_parent()
        await self.engine.async_test_warning()


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    engine: ScreenTimeEngine = entry.runtime_data.engine
    step = int(engine.opts[CONF_EXTRA_STEP])
    async_add_entities(
        [
            StartButton(engine, entry, "start", "Почати"),
            PauseButton(engine, entry, "pause", "Пауза"),
            ExtraButton(engine, entry, "extra", f"Додати {step} хв"),
            TestWarningButton(engine, entry, "test_warning", "Перевірити попередження"),
        ]
    )
