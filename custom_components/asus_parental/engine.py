"""Screen-time engine: counts usage, applies daily/weekly/session/night rules,
and keeps the router in sync (internet on only while a session is active)."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, time as dtime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CHILD_NAME,
    CONF_DEVICES,
    CONF_EXTRA_STEP,
    CONF_HOLIDAY_MODE,
    CONF_HOLIDAYS,
    CONF_NIGHT_END,
    CONF_NIGHT_START,
    CONF_NOTIFY_CHILD,
    CONF_NOTIFY_PARENT,
    CONF_WARN_MINUTES,
    CONF_WEEKDAY_LIMIT,
    CONF_WEEKDAY_PAUSE,
    CONF_WEEKDAY_SESSION,
    CONF_WEEKEND_LIMIT,
    CONF_WEEKEND_PAUSE,
    CONF_WEEKEND_SESSION,
    CONF_WEEKLY_CAP,
    DAY_HOLIDAY,
    DAY_WEEKDAY,
    DAY_WEEKEND,
    DEFAULT_OPTIONS,
    DOMAIN,
    STATUS_ACTIVE,
    STATUS_FORCED_PAUSE,
    STATUS_IDLE,
    STATUS_LIMIT,
    STATUS_NIGHT,
)
from .router import RouterError

if TYPE_CHECKING:
    from . import ParentalCoordinator

_LOGGER = logging.getLogger(__name__)

TICK = timedelta(seconds=15)
MAX_TICK_GAP = 60  # never count more than this per tick (protects against HA freezes)
ENFORCE_RETRY = 20  # seconds between router re-sync attempts
SAVE_EVERY = 60

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def fmt(seconds: float) -> str:
    """'2 год 05 хв' / '45 хв'."""
    m = max(0, int(seconds // 60))
    h, m = divmod(m, 60)
    return f"{h} год {m:02d} хв" if h else f"{m} хв"


def _parse_time(value: str) -> dtime:
    parts = [int(p) for p in str(value).split(":")[:2]]
    return dtime(parts[0], parts[1] if len(parts) > 1 else 0)


def parse_holidays(text: str) -> list[tuple[date, date]]:
    """Each line: '2026-12-24 - 2027-01-07' (range) or '2026-12-31' (one day)."""
    ranges: list[tuple[date, date]] = []
    for line in (text or "").splitlines():
        found = DATE_RE.findall(line)
        try:
            if len(found) >= 2:
                a, b = date.fromisoformat(found[0]), date.fromisoformat(found[1])
                ranges.append((min(a, b), max(a, b)))
            elif len(found) == 1:
                d = date.fromisoformat(found[0])
                ranges.append((d, d))
        except ValueError:
            _LOGGER.warning("Bad holiday line ignored: %s", line)
    return ranges


@dataclass
class Rules:
    limit: int  # minutes per day
    session: int  # max continuous minutes, 0 = unlimited
    pause: int  # required break after a full session, minutes


@dataclass
class Counters:
    day: str = ""
    week: str = ""  # Monday of current week, ISO
    day_used: float = 0.0  # seconds
    day_extra: float = 0.0  # seconds added today (+30 and parent bonus)
    week_used: float = 0.0
    week_bonus: float = 0.0  # parent bonus raising the weekly cap
    week_extras: float = 0.0  # seconds the child added this week (info)
    session_used: float = 0.0  # continuous session counter
    pause_started: float | None = None  # epoch seconds
    forced_pause_until: float | None = None  # epoch seconds
    active: bool = False
    warned: bool = False


class ScreenTimeEngine:
    def __init__(self, hass: HomeAssistant, entry, coordinator: ParentalCoordinator) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.opts: dict[str, Any] = {**DEFAULT_OPTIONS, **entry.options}
        self.c = Counters()
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._listeners: list[Callable[[], None]] = []
        self._last_mono: float | None = None
        self._last_enforce = 0.0
        self._last_save = 0.0
        self._unsub: Callable[[], None] | None = None
        self._missing_warned: set[str] = set()

    # ---------- lifecycle ----------
    async def async_start(self) -> None:
        data = await self._store.async_load()
        if data:
            allowed = {f.name for f in fields(Counters)}
            self.c = Counters(**{k: v for k, v in data.items() if k in allowed})
        # Never resume a session after a restart: block, child presses "Почати" again.
        if self.c.active:
            self.c.active = False
            self.c.pause_started = time.time()
        self._rollover(dt_util.now())
        self._unsub = async_track_time_interval(self.hass, self._tick, TICK)
        await self._enforce(force=True)
        await self._save()

    async def async_stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        self._accumulate()
        await self._save()

    @callback
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    @callback
    def _notify_listeners(self) -> None:
        for cb in list(self._listeners):
            cb()

    # ---------- settings ----------
    @property
    def child_name(self) -> str:
        return self.opts[CONF_CHILD_NAME]

    @property
    def devices(self) -> list[str]:
        return [m.upper() for m in self.opts[CONF_DEVICES]]

    def day_type(self, d: date) -> str:
        if self.opts[CONF_HOLIDAY_MODE]:
            return DAY_HOLIDAY
        if any(a <= d <= b for a, b in parse_holidays(self.opts[CONF_HOLIDAYS])):
            return DAY_HOLIDAY
        return DAY_WEEKEND if d.weekday() >= 5 else DAY_WEEKDAY

    def rules(self, d: date | None = None) -> Rules:
        d = d or dt_util.now().date()
        o = self.opts
        if self.day_type(d) == DAY_WEEKDAY:
            return Rules(int(o[CONF_WEEKDAY_LIMIT]), int(o[CONF_WEEKDAY_SESSION]), int(o[CONF_WEEKDAY_PAUSE]))
        # weekends and holidays share the same rules
        return Rules(int(o[CONF_WEEKEND_LIMIT]), int(o[CONF_WEEKEND_SESSION]), int(o[CONF_WEEKEND_PAUSE]))

    @property
    def weekly_cap(self) -> float:
        return float(self.opts[CONF_WEEKLY_CAP]) * 60 + self.c.week_bonus

    def is_night(self, now: datetime) -> bool:
        s, e = _parse_time(self.opts[CONF_NIGHT_START]), _parse_time(self.opts[CONF_NIGHT_END])
        t = now.time()
        if s == e:
            return False
        return s <= t < e if s < e else (t >= s or t < e)

    def night_end_text(self) -> str:
        return _parse_time(self.opts[CONF_NIGHT_END]).strftime("%H:%M")

    # ---------- derived values (seconds) ----------
    def daily_remaining(self) -> float:
        return self.rules().limit * 60 + self.c.day_extra - self.c.day_used

    def weekly_remaining(self) -> float:
        return max(0.0, self.weekly_cap - self.c.week_used)

    def remaining_today(self) -> float:
        return max(0.0, min(self.daily_remaining(), self.weekly_remaining()))

    def session_remaining(self) -> float | None:
        r = self.rules()
        if not r.session:
            return None
        return max(0.0, min(r.session * 60 - self.c.session_used, self.remaining_today()))

    def extra_available(self) -> float:
        """How much the +N button can still give (bounded by the weekly cap)."""
        room = self.weekly_remaining() - max(0.0, self.daily_remaining())
        return max(0.0, min(float(self.opts[CONF_EXTRA_STEP]) * 60, room))

    def forced_pause_until(self) -> datetime | None:
        if self.c.forced_pause_until and self.c.forced_pause_until > time.time():
            return dt_util.utc_from_timestamp(self.c.forced_pause_until)
        return None

    def status(self) -> str:
        now = dt_util.now()
        if self.c.active:
            return STATUS_ACTIVE
        if self.is_night(now):
            return STATUS_NIGHT
        if self.forced_pause_until():
            return STATUS_FORCED_PAUSE
        if self.remaining_today() <= 0:
            return STATUS_LIMIT
        return STATUS_IDLE

    # ---------- child actions ----------
    async def async_start_session(self) -> None:
        now = dt_util.now()
        self._rollover(now)
        if self.c.active:
            return
        if not self.devices:
            raise HomeAssistantError("Не вибрано жодного пристрою в налаштуваннях інтеграції")
        if self.is_night(now):
            raise HomeAssistantError(f"Нічна заборона до {self.night_end_text()}")
        self._clear_finished_pause()
        until = self.forced_pause_until()
        if until:
            raise HomeAssistantError(f"Перерва до {dt_util.as_local(until):%H:%M}")
        if self.remaining_today() <= 0:
            raise HomeAssistantError("Час на сьогодні вичерпано")

        r = self.rules()
        ts = time.time()
        if r.session and self.c.pause_started:
            if ts - self.c.pause_started >= r.pause * 60:
                self.c.session_used = 0.0  # long enough break → fresh session
            elif self.c.session_used >= r.session * 60:
                self.c.forced_pause_until = self.c.pause_started + r.pause * 60
                raise HomeAssistantError(
                    f"Перерва до {dt_util.as_local(self.forced_pause_until()):%H:%M}"
                )

        self.c.active = True
        self.c.pause_started = None
        self._last_mono = time.monotonic()
        await self._after_change()

    async def async_pause_session(self) -> None:
        if not self.c.active:
            return
        self._stop(time.time())
        await self._after_change()

    async def async_add_extra(self) -> None:
        self._rollover(dt_util.now())
        grant = self.extra_available()
        if grant < 60:
            raise HomeAssistantError("Тижневий ліміт вичерпано — додаткового часу немає")
        self.c.day_extra += grant
        self.c.week_extras += grant
        self.c.warned = False
        self._send(
            CONF_NOTIFY_PARENT,
            "Додатковий час",
            f"{self.child_name} додав(ла) {fmt(grant)}. "
            f"На тиждень лишилось {fmt(self.weekly_remaining())}.",
        )
        await self._after_change()

    # ---------- parent actions (admin services) ----------
    async def async_parent_bonus(self, minutes: int) -> None:
        self._rollover(dt_util.now())
        self.c.day_extra += minutes * 60
        self.c.week_bonus += minutes * 60
        self.c.warned = False
        await self._after_change()

    async def async_end_pause(self) -> None:
        self.c.forced_pause_until = None
        self.c.session_used = 0.0
        await self._after_change()

    # ---------- internals ----------
    def _stop(self, ts: float) -> None:
        self._accumulate()
        self.c.active = False
        self.c.pause_started = ts
        self._last_mono = None

    def _clear_finished_pause(self) -> None:
        if self.c.forced_pause_until and self.c.forced_pause_until <= time.time():
            self.c.forced_pause_until = None
            self.c.session_used = 0.0

    def _accumulate(self) -> None:
        if not self.c.active or self._last_mono is None:
            return
        mono = time.monotonic()
        elapsed = min(mono - self._last_mono, MAX_TICK_GAP)
        self._last_mono = mono
        if elapsed > 0:
            self.c.day_used += elapsed
            self.c.week_used += elapsed
            self.c.session_used += elapsed

    def _rollover(self, now: datetime) -> None:
        today = now.date()
        monday = (today - timedelta(days=today.weekday())).isoformat()
        if self.c.week != monday:
            self.c.week = monday
            self.c.week_used = self.c.week_bonus = self.c.week_extras = 0.0
        if self.c.day != today.isoformat():
            self.c.day = today.isoformat()
            self.c.day_used = self.c.day_extra = self.c.session_used = 0.0
            self.c.forced_pause_until = None
            self.c.pause_started = None
            self.c.warned = False

    async def _tick(self, now: datetime) -> None:
        now = dt_util.as_local(now)
        self._accumulate()
        self._rollover(now)
        ts = time.time()

        if self.c.active:
            r = self.rules()
            if self.is_night(now):
                self._stop(ts)
                self._send(CONF_NOTIFY_CHILD, "Нічна заборона",
                           f"Інтернет вимкнено до {self.night_end_text()}. На добраніч!")
            elif self.remaining_today() <= 0:
                self._stop(ts)
                weekly_left = self.weekly_remaining()
                msg = "Час на сьогодні закінчився."
                if self.extra_available() >= 60:
                    msg += f" Можна додати ще (на тиждень лишилось {fmt(weekly_left)})."
                self._send(CONF_NOTIFY_CHILD, "Час вичерпано", msg)
                self._send(CONF_NOTIFY_PARENT, "Час вичерпано",
                           f"{self.child_name}: денний ліміт вичерпано.")
            elif r.session and self.c.session_used >= r.session * 60:
                self._stop(ts)
                self.c.forced_pause_until = ts + r.pause * 60
                until = dt_util.as_local(dt_util.utc_from_timestamp(self.c.forced_pause_until))
                self._send(CONF_NOTIFY_CHILD, "Перерва",
                           f"Сесію завершено. Наступна — після {until:%H:%M}.")
            elif not self.c.warned and self.remaining_today() <= int(self.opts[CONF_WARN_MINUTES]) * 60:
                self.c.warned = True
                self._send(CONF_NOTIFY_CHILD, "Скоро кінець",
                           f"Залишилось {fmt(self.remaining_today())} на сьогодні.")
        elif self.c.forced_pause_until and self.c.forced_pause_until <= ts:
            self._clear_finished_pause()
            if not self.is_night(now) and self.remaining_today() > 0:
                self._send(CONF_NOTIFY_CHILD, "Перерва закінчилась",
                           f"Можна продовжувати. Сьогодні лишилось {fmt(self.remaining_today())}.")

        await self._enforce()
        if ts - self._last_save >= SAVE_EVERY:
            await self._save()
        self._notify_listeners()

    async def _after_change(self) -> None:
        await self._save()
        await self._enforce(force=True)
        self._notify_listeners()

    async def _enforce(self, force: bool = False) -> None:
        """Make the router match: managed devices allowed only while active."""
        data = self.coordinator.data
        if data is None:
            return
        want_blocked = not self.c.active
        changes: dict[str, bool] = {}
        for mac in self.devices:
            dev = data.devices.get(mac)
            if dev is None:
                if mac not in self._missing_warned:
                    self._missing_warned.add(mac)
                    _LOGGER.warning("%s is not in the router's parental-control list", mac)
                continue
            if dev.blocked != want_blocked:
                changes[mac] = want_blocked
        if not changes:
            return
        mono = time.monotonic()
        if not force and mono - self._last_enforce < ENFORCE_RETRY:
            return
        self._last_enforce = mono
        try:
            await self.coordinator.router.set_many(changes)
        except RouterError as err:
            _LOGGER.error("Could not update router: %s", err)
            return
        await self.coordinator.async_request_refresh()

    async def _save(self) -> None:
        self._last_save = time.time()
        await self._store.async_save(asdict(self.c))

    @callback
    def _send(self, which: str, title: str, message: str) -> None:
        target = str(self.opts.get(which) or "").strip()
        if not target:
            return
        service = target.removeprefix("notify.")
        self.hass.async_create_task(
            self.hass.services.async_call(
                "notify", service, {"title": title, "message": message}, blocking=False
            )
        )
