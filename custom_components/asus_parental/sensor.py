"""Read-only sensors the child (and parent) see."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DAY_TEXT, STATUS_TEXT
from .engine import ScreenTimeEngine, fmt
from .entity import EngineEntity


def _minutes(seconds: float | None) -> int | None:
    return None if seconds is None else int(seconds // 60)


class MinutesSensor(EngineEntity, SensorEntity):
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_suggested_display_precision = 0

    def __init__(self, engine, entry, key, name, icon, getter: Callable[[ScreenTimeEngine], float | None]):
        super().__init__(engine, entry, key, name)
        self._attr_icon = icon
        self._getter = getter

    @property
    def native_value(self) -> int | None:
        return _minutes(self._getter(self.engine))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        v = self._getter(self.engine)
        return {"text": fmt(v) if v is not None else "—"}


class StatusSensor(EngineEntity, SensorEntity):
    _attr_icon = "mdi:account-clock"

    @property
    def native_value(self) -> str:
        return STATUS_TEXT[self.engine.status()]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        e = self.engine
        until = e.forced_pause_until()
        return {
            "status": e.status(),
            "day_type": DAY_TEXT[e.day_type(dt_util.now().date())],
            "remaining_today": fmt(e.remaining_today()),
            "used_today": fmt(e.c.day_used),
            "remaining_week": fmt(e.weekly_remaining()),
            "used_week": fmt(e.c.week_used),
            "extra_available": fmt(e.extra_available()),
            "extras_used_week": fmt(e.c.week_extras),
            "pause_until": dt_util.as_local(until).strftime("%H:%M") if until else None,
            "night": f"{e.opts['night_start'][:5]}–{e.opts['night_end'][:5]}",
        }


class PauseUntilSensor(EngineEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:timer-sand"

    @property
    def native_value(self):
        return self.engine.forced_pause_until()


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    engine: ScreenTimeEngine = entry.runtime_data.engine
    async_add_entities(
        [
            StatusSensor(engine, entry, "status", "Стан"),
            MinutesSensor(engine, entry, "remaining_today", "Залишилось сьогодні", "mdi:timer-outline",
                          lambda e: e.remaining_today()),
            MinutesSensor(engine, entry, "used_today", "Використано сьогодні", "mdi:timer-check-outline",
                          lambda e: e.c.day_used),
            MinutesSensor(engine, entry, "remaining_week", "Залишилось на тиждень", "mdi:calendar-week",
                          lambda e: e.weekly_remaining()),
            MinutesSensor(engine, entry, "used_week", "Використано за тиждень", "mdi:calendar-check",
                          lambda e: e.c.week_used),
            MinutesSensor(engine, entry, "session_remaining", "Залишилось у сесії", "mdi:timer-play-outline",
                          lambda e: e.session_remaining()),
            PauseUntilSensor(engine, entry, "pause_until", "Перерва до"),
        ]
    )
