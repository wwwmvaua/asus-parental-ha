"""Read-only sensors the child (and parent) see."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DAY_TEXT, STATUS_TEXT
from .engine import ScreenTimeEngine, fmt, fmt_short
from .entity import EngineEntity


def _minutes(seconds: float | None) -> int | None:
    return None if seconds is None else int(seconds // 60)


class MinutesSensor(EngineEntity, SensorEntity):
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_suggested_display_precision = 0

    def __init__(self, engine, entry, key, name, icon, getter: Callable[[ScreenTimeEngine], float | None],
                 stats: bool = False):
        super().__init__(engine, entry, key, name)
        self._attr_icon = icon
        self._getter = getter
        if stats:
            # long-term statistics → daily/weekly history graphs for parents
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int | None:
        return _minutes(self._getter(self.engine))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"text": fmt(self._getter(self.engine))}


class StatusSensor(EngineEntity, SensorEntity):
    """Main sensor; its attributes carry ready-made texts for the dashboards."""

    _attr_icon = "mdi:account-clock"

    @property
    def native_value(self) -> str:
        return STATUS_TEXT[self.engine.status()]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        e = self.engine
        now = dt_util.now()
        until = e.forced_pause_until()
        cutoff = e.cutoff_at(now)
        rem = e.remaining_today()
        usable = e.usable_before_window_end(now)
        limit_today = e.rules().limit * 60 + e.c.day_extra
        return {
            "status": e.status(),
            "day_type": DAY_TEXT[e.day_type(now.date())],
            "remaining_today": fmt(rem),
            "remaining_today_min": _minutes(rem),
            "used_today": fmt(e.c.day_used),
            "used_today_min": _minutes(e.c.day_used),
            "limit_today": fmt(limit_today),
            "limit_today_min": _minutes(limit_today),
            "session_remaining": fmt(e.session_remaining()) if e.session_remaining() is not None else None,
            "remaining_week": fmt(e.weekly_remaining()),
            "used_week": fmt(e.c.week_used),
            "weekly_cap": fmt(e.weekly_cap),
            "reserve": fmt(e.reserve()),
            "extra_available": fmt(e.extra_available()),
            "extra_available_min": _minutes(e.extra_available()),
            "extras_used_week": fmt(e.c.week_extras),
            "pause_until": dt_util.as_local(until).strftime("%H:%M") if until else None,
            "window": e.window_text(),
            "window_start": e.s.window_start,
            "window_end": e.s.window_end,
            "in_window": e.in_window(now),
            "window_left": fmt(e.window_left(now)) if e.window_left(now) is not None else None,
            "fits": e.fits(now),
            "usable_before_end": fmt(usable),
            "will_lose": fmt(max(0.0, rem - usable)),
            "cutoff": cutoff.strftime("%H:%M") if cutoff else None,
            "cutoff_in": fmt(e.seconds_to_cutoff(now)) if cutoff else None,
            "cutoff_reason": e.cutoff_reason(now) or None,
            "force_block": e.s.force_block,
            # the day's break (weekends/holidays)
            "has_break_rule": bool(e.rules().session),
            "break_length": fmt(e.rules().pause * 60),
            "break_done": e.c.break_done,
            "break_window_open": e.break_window_open(),
            "break_window_at": (
                (now + timedelta(seconds=e.break_window_in())).strftime("%H:%M")
                if e.c.active and e.break_window_in() else None
            ),
            "break_pending": bool(e.c.pause_started and e.c.pause_counts and not e.c.active),
            "break_ends": (
                dt_util.as_local(dt_util.utc_from_timestamp(e.c.pause_started + e.rules().pause * 60)).strftime("%H:%M")
                if e.c.pause_started and e.c.pause_counts and not e.c.active else None
            ),
            "extra_used_today": e.c.extra_used_today,
        }


class WeekSensor(EngineEntity, SensorEntity):
    """State: weekly reserve (what +30 can draw from); attributes: Mon..Sun."""

    _attr_icon = "mdi:calendar-week"
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_suggested_display_precision = 0

    @property
    def native_value(self) -> int:
        return int(self.engine.reserve() // 60)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        e = self.engine
        # usage counted before per-day tracking existed (update mid-week)
        untracked = e.c.week_used - sum(e.c.days_used.values())
        return {
            "days": e.week_days(),
            "untracked": fmt_short(untracked) if untracked >= 60 else "",
            "cap": fmt(e.weekly_cap),
            "used": fmt(e.c.week_used),
            "remaining": fmt(e.weekly_remaining()),
            "planned_rest": fmt(e.planned_future()),
            "reserve": fmt(e.reserve()),
            "extras_used": fmt(e.c.week_extras),
        }


class TimestampSensor(EngineEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, engine, entry, key, name, icon, getter) -> None:
        super().__init__(engine, entry, key, name)
        self._attr_icon = icon
        self._getter = getter

    @property
    def native_value(self):
        return self._getter(self.engine)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    engine: ScreenTimeEngine = entry.runtime_data.engine
    async_add_entities(
        [
            StatusSensor(engine, entry, "status", "Стан"),
            MinutesSensor(engine, entry, "remaining_today", "Залишилось сьогодні", "mdi:timer-outline",
                          lambda e: e.remaining_today()),
            MinutesSensor(engine, entry, "used_today", "Використано сьогодні", "mdi:timer-check-outline",
                          lambda e: e.c.day_used, stats=True),
            MinutesSensor(engine, entry, "remaining_week", "Залишилось на тиждень", "mdi:calendar-week",
                          lambda e: e.weekly_remaining()),
            MinutesSensor(engine, entry, "used_week", "Використано за тиждень", "mdi:calendar-check",
                          lambda e: e.c.week_used, stats=True),
            MinutesSensor(engine, entry, "session_remaining", "Залишилось у сесії", "mdi:timer-play-outline",
                          lambda e: e.session_remaining()),
            WeekSensor(engine, entry, "week", "Резерв тижня"),
            TimestampSensor(engine, entry, "pause_until", "Перерва до", "mdi:timer-sand",
                            lambda e: e.forced_pause_until()),
            TimestampSensor(engine, entry, "cutoff", "Інтернет вимкнеться о", "mdi:timer-off-outline",
                            lambda e: e.cutoff_at()),
        ]
    )
