"""Base entity bound to the screen-time engine."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import HomeAssistantError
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


class ParentOnly:
    """Mixin: refuse changes made from a non-admin account (the child).

    Home Assistant has no per-entity permissions, so a non-admin user could call
    number.set_value etc. on these entities. The service call's context tells us
    who did it; automations/scripts (no user) are allowed."""

    async def _require_parent(self) -> None:
        ctx = getattr(self, "_context", None)
        user_id = ctx.user_id if ctx else None
        if user_id is None:
            return
        user = await self.hass.auth.async_get_user(user_id)
        if user is None or not user.is_admin:
            raise HomeAssistantError("Це налаштування можуть змінювати лише батьки")
