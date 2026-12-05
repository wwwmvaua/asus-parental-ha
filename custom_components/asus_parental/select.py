"""One select per device in the router's parental-control list: how to manage it."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DEVICE_MODE_TEXT
from .engine import ScreenTimeEngine
from .entity import EngineEntity, ParentOnly

TEXT_TO_MODE = {v: k for k, v in DEVICE_MODE_TEXT.items()}


class DeviceModeSelect(EngineEntity, ParentOnly, SelectEntity):
    _platform = "select"
    _attr_options = list(DEVICE_MODE_TEXT.values())
    _attr_icon = "mdi:devices"

    def __init__(self, engine: ScreenTimeEngine, entry: ConfigEntry, mac: str, name: str) -> None:
        super().__init__(engine, entry, f"device_{mac.replace(':', '').lower()}", f"Гаджет: {name}")
        self._mac = mac

    @property
    def current_option(self) -> str:
        return DEVICE_MODE_TEXT[self.engine.device_mode(self._mac)]

    @property
    def extra_state_attributes(self) -> dict:
        data = self.engine.coordinator.data
        dev = data.devices.get(self._mac) if data else None
        return {
            "mac": self._mac,
            "router_name": dev.name if dev else None,
            "internet": None if dev is None else ("заблоковано" if dev.blocked else "відкрито"),
        }

    async def async_select_option(self, option: str) -> None:
        await self._require_parent()
        await self.engine.async_set_device_mode(self._mac, TEXT_TO_MODE[option])


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    rd = entry.runtime_data
    engine: ScreenTimeEngine = rd.engine
    added: set[str] = set()

    @callback
    def _add_new() -> None:
        data = rd.coordinator.data
        if data is None:
            return
        new = [
            DeviceModeSelect(engine, entry, mac, dev.name)
            for mac, dev in data.devices.items()
            if mac not in added
        ]
        added.update(e._mac for e in new)
        if new:
            async_add_entities(new)

    _add_new()
    # devices added later in the ASUS app show up without a restart
    entry.async_on_unload(rd.coordinator.async_add_listener(_add_new))
