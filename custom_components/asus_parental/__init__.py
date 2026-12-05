"""ASUS Parental Control (screen time) for Home Assistant."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, UPDATE_INTERVAL_SECONDS
from .engine import ScreenTimeEngine
from .router import AsusParentalRouter, ParentalState, RouterError

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.SENSOR,
    Platform.BUTTON,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.TIME,
]


class ParentalCoordinator(DataUpdateCoordinator[ParentalState]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, router: AsusParentalRouter) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
        )
        self.router = router

    async def _async_update_data(self) -> ParentalState:
        try:
            return await self.router.read_state()
        except RouterError as err:
            raise UpdateFailed(str(err)) from err


@dataclass
class RuntimeData:
    coordinator: ParentalCoordinator
    engine: ScreenTimeEngine


def _engines(hass: HomeAssistant) -> list[ScreenTimeEngine]:
    return [
        e.runtime_data.engine
        for e in hass.config_entries.async_entries(DOMAIN)
        if isinstance(getattr(e, "runtime_data", None), RuntimeData)
    ]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    router = AsusParentalRouter(
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = ParentalCoordinator(hass, entry, router)
    await coordinator.async_config_entry_first_refresh()

    engine = ScreenTimeEngine(hass, entry, coordinator)
    entry.runtime_data = RuntimeData(coordinator, engine)
    await engine.async_start()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    if not hass.services.has_service(DOMAIN, "parent_bonus"):
        _register_services(hass)
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await entry.runtime_data.engine.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


def _register_services(hass: HomeAssistant) -> None:
    """Parent-only (admin) services — a non-admin child account cannot call them."""

    async def parent_bonus(call: ServiceCall) -> None:
        for engine in _engines(hass):
            await engine.async_parent_bonus(call.data["minutes"])

    async def end_pause(call: ServiceCall) -> None:
        for engine in _engines(hass):
            await engine.async_end_pause()

    async_register_admin_service(
        hass,
        DOMAIN,
        "parent_bonus",
        parent_bonus,
        vol.Schema({vol.Required("minutes"): vol.All(vol.Coerce(int), vol.Range(min=-600, max=600))}),
    )
    async_register_admin_service(hass, DOMAIN, "end_pause", end_pause, vol.Schema({}))
