"""Screen-time engine: counts usage, applies the time window and the daily/weekly/
session rules, warns before the cut-off and keeps the router in sync."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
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
    CONF_WARN_LIGHT,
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
    DEV_ALLOW,
    DEV_BLOCK,
    DEV_IGNORE,
    DEV_TIMER,
    DOMAIN,
    STATUS_ACTIVE,
    STATUS_BLOCKED,
    STATUS_FORCED_PAUSE,
    STATUS_IDLE,
    STATUS_LIMIT,
    STATUS_OUTSIDE,
    WEEKDAY_SHORT,
)
from .router import RouterError

if TYPE_CHECKING:
    from . import ParentalCoordinator

_LOGGER = logging.getLogger(__name__)

TICK = timedelta(seconds=15)
MAX_TICK_GAP = 60  # never count more than this per tick (protects against HA freezes)
ENFORCE_RETRY = 20  # seconds between router re-sync attempts
SAVE_EVERY = 60
REARM_MARGIN = 90  # a warning fires again once the cut-off moved this far past its level
BLINK_TIMES = 1
BLINK_DELAY = 0.8  # seconds between relay toggles

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def fmt(seconds: float | None) -> str:
    """'2 год 05 хв' / '45 хв'."""
    if seconds is None:
        return "—"
    m = max(0, int(seconds // 60))
    h, m = divmod(m, 60)
    return f"{h} год {m:02d} хв" if h else f"{m} хв"


def fmt_short(seconds: float) -> str:
    """'3:05' (hours:minutes) for compact tables."""
    m = max(0, int(seconds // 60))
    return f"{m // 60}:{m % 60:02d}"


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
class Settings:
    """Rules the parent changes from the dashboard (persisted, no reload needed)."""

    window_start: str = "07:00"
    window_end: str = "22:00"
    weekday_limit: int = 180
    weekend_limit: int = 360
    weekend_session: int = 180
    weekend_pause: int = 120
    weekly_cap: int = 1620
    holiday_mode: bool = False
    force_block: bool = False
    warn_phone: bool = True
    warn_light: bool = True
    warn_first: int = 30
    warn_second: int = 10
    break_early: int = 30  # the day's break may start this many minutes early
    device_modes: dict[str, str] = field(default_factory=dict)  # MAC upper -> DEV_*


@dataclass
class Counters:
    day: str = ""
    week: str = ""  # Monday of current week, ISO
    day_used: float = 0.0  # seconds
    day_extra: float = 0.0  # seconds added today (+30 and parent bonus)
    week_used: float = 0.0
    week_bonus: float = 0.0  # parent bonus raising the weekly cap
    week_extras: float = 0.0  # seconds the child added this week (info)
    days_used: dict[str, float] = field(default_factory=dict)  # ISO date -> seconds
    days_extra: dict[str, float] = field(default_factory=dict)
    session_used: float = 0.0  # continuous session counter
    session_extra: float = 0.0  # extra time added before the day's break: moves the break later
    pause_started: float | None = None  # epoch seconds
    pause_counts: bool = False  # current pause began inside the early-break window
    forced_pause_until: float | None = None  # epoch seconds
    break_done: bool = False  # the day's break is taken: no more session limit today
    extra_used_today: bool = False  # the child's +30 is allowed once a day
    break_hint_sent: bool = False  # "you may take the break now" already sent today
    active: bool = False
    warned_levels: list[int] = field(default_factory=list)


def _load(cls, data: dict | None):
    allowed = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in (data or {}).items() if k in allowed})


class ScreenTimeEngine:
    def __init__(self, hass: HomeAssistant, entry, coordinator: ParentalCoordinator) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.opts: dict[str, Any] = {**DEFAULT_OPTIONS, **entry.options}
        self.c = Counters()
        self.s = Settings()
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._listeners: list[Callable[[], None]] = []
        self._last_mono: float | None = None
        self._last_enforce = 0.0
        self._last_save = 0.0
        self._unsub: Callable[[], None] | None = None
        self._missing_warned: set[str] = set()
        self._blink_lock = asyncio.Lock()

    # ---------- lifecycle ----------
    async def async_start(self) -> None:
        data = await self._store.async_load()
        if data and "counters" in data:
            self.c = _load(Counters, data["counters"])
            self.s = _load(Settings, data.get("settings"))
        else:
            # first run or v0.2 storage (flat counters): seed settings from the options
            self.c = _load(Counters, data)
            self.s = self._seed_settings()
            if self.c.day and self.c.day_used and not self.c.days_used:
                self.c.days_used[self.c.day] = self.c.day_used
                self.c.days_extra[self.c.day] = self.c.day_extra
        # Never resume a session after a restart: block, child presses "Почати" again.
        if self.c.active:
            self.c.active = False
            self.c.pause_started = time.time()
        self._rollover(dt_util.now())
        self._unsub = async_track_time_interval(self.hass, self._tick, TICK)
        await self._enforce(force=True)
        await self._save()

    def _seed_settings(self) -> Settings:
        o = self.opts
        return Settings(
            window_start=str(o[CONF_NIGHT_END])[:5],
            window_end=str(o[CONF_NIGHT_START])[:5],
            weekday_limit=int(o[CONF_WEEKDAY_LIMIT]),
            weekend_limit=int(o[CONF_WEEKEND_LIMIT]),
            weekend_session=int(o[CONF_WEEKEND_SESSION]),
            weekend_pause=int(o[CONF_WEEKEND_PAUSE]),
            weekly_cap=int(o[CONF_WEEKLY_CAP]),
            holiday_mode=bool(o[CONF_HOLIDAY_MODE]),
            warn_second=int(o[CONF_WARN_MINUTES]),
            device_modes={m.upper(): DEV_TIMER for m in o[CONF_DEVICES]},
        )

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

    def device_mode(self, mac: str) -> str:
        return self.s.device_modes.get(mac.upper(), DEV_IGNORE)

    @property
    def devices(self) -> list[str]:
        """Devices on the timer (internet only during a session)."""
        return [m for m, mode in self.s.device_modes.items() if mode == DEV_TIMER]

    def day_type(self, d: date) -> str:
        if self.s.holiday_mode:
            return DAY_HOLIDAY
        if any(a <= d <= b for a, b in parse_holidays(self.opts[CONF_HOLIDAYS])):
            return DAY_HOLIDAY
        return DAY_WEEKEND if d.weekday() >= 5 else DAY_WEEKDAY

    def rules(self, d: date | None = None) -> Rules:
        d = d or dt_util.now().date()
        if self.day_type(d) == DAY_WEEKDAY:
            o = self.opts
            return Rules(int(self.s.weekday_limit), int(o[CONF_WEEKDAY_SESSION]), int(o[CONF_WEEKDAY_PAUSE]))
        # weekends and holidays share the same rules
        return Rules(int(self.s.weekend_limit), int(self.s.weekend_session), int(self.s.weekend_pause))

    @property
    def weekly_cap(self) -> float:
        return float(self.s.weekly_cap) * 60 + self.c.week_bonus

    async def async_set(self, key: str, value: Any) -> None:
        """Change one dashboard setting (validated by the entity)."""
        setattr(self.s, key, value)
        if key == "force_block" and value and self.c.active:
            self._stop(time.time())
        await self._after_change()

    async def async_set_device_mode(self, mac: str, mode: str) -> None:
        self.s.device_modes[mac.upper()] = mode
        await self._after_change()

    # ---------- time window ----------
    def _window(self) -> tuple[dtime, dtime]:
        return _parse_time(self.s.window_start), _parse_time(self.s.window_end)

    def window_text(self) -> str:
        s, e = self._window()
        return f"{s:%H:%M}–{e:%H:%M}" if s != e else "цілодобово"

    def in_window(self, now: datetime) -> bool:
        s, e = self._window()
        if s == e:
            return True
        t = now.time()
        return s <= t < e if s < e else (t >= s or t < e)

    def window_left(self, now: datetime) -> float | None:
        """Seconds until the window closes (None = no window)."""
        s, e = self._window()
        if s == e:
            return None
        if not self.in_window(now):
            return 0.0
        end = now.replace(hour=e.hour, minute=e.minute, second=0, microsecond=0)
        if end <= now:
            end += timedelta(days=1)
        return (end - now).total_seconds()

    # ---------- derived values (seconds) ----------
    def daily_remaining(self) -> float:
        return self.rules().limit * 60 + self.c.day_extra - self.c.day_used

    def weekly_remaining(self) -> float:
        return max(0.0, self.weekly_cap - self.c.week_used)

    def remaining_today(self) -> float:
        return max(0.0, min(self.daily_remaining(), self.weekly_remaining()))

    def session_limit(self) -> float | None:
        """Continuous play allowed before the day's break (seconds); None = no limit
        (no session rule today, or the day's break is already taken)."""
        r = self.rules()
        if not r.session or self.c.break_done:
            return None
        return r.session * 60 + self.c.session_extra

    def session_remaining(self) -> float | None:
        lim = self.session_limit()
        if lim is None:
            return None
        return max(0.0, min(lim - self.c.session_used, self.remaining_today()))

    def break_window_open(self) -> bool:
        """A pause started now (and lasting the full break) counts as the day's break."""
        lim = self.session_limit()
        return lim is not None and self.c.session_used >= lim - self.s.break_early * 60

    def break_window_in(self) -> float | None:
        """Seconds of play left until the early-break window opens (None = n/a)."""
        lim = self.session_limit()
        if lim is None:
            return None
        return max(0.0, lim - self.s.break_early * 60 - self.c.session_used)

    def planned_future(self, today: date | None = None) -> float:
        """Normal daily limits of the days left in this week after today (seconds)."""
        today = today or dt_util.now().date()
        return sum(self.rules(today + timedelta(days=i)).limit * 60 for i in range(1, 7 - today.weekday()))

    def reserve(self) -> float:
        """Weekly time not needed for today's and the coming days' normal limits."""
        return max(0.0, self.weekly_remaining() - max(0.0, self.daily_remaining()) - self.planned_future())

    def extra_available(self) -> float:
        """How much the +N button can give now (once a day, only from the weekly reserve)."""
        if self.c.extra_used_today:
            return 0.0
        return min(float(self.opts[CONF_EXTRA_STEP]) * 60, self.reserve())

    def forced_pause_until(self) -> datetime | None:
        if self.c.forced_pause_until and self.c.forced_pause_until > time.time():
            return dt_util.utc_from_timestamp(self.c.forced_pause_until)
        return None

    def seconds_to_cutoff(self, now: datetime) -> float | None:
        """While a session runs: seconds until the internet goes off by itself."""
        if not self.c.active:
            return None
        candidates = [self.remaining_today()]
        sess = self.session_remaining()
        if sess is not None:
            candidates.append(sess)
        win = self.window_left(now)
        if win is not None:
            candidates.append(win)
        return max(0.0, min(candidates))

    def cutoff_reason(self, now: datetime) -> str:
        cut = self.seconds_to_cutoff(now)
        if cut is None:
            return ""
        win = self.window_left(now)
        if win is not None and win <= cut + 1:
            return "кінець часових рамок"
        sess = self.session_remaining()
        if sess is not None and sess <= cut + 1 and sess < self.remaining_today():
            return "кінець сесії, далі перерва"
        return "закінчується час на сьогодні"

    def cutoff_at(self, now: datetime | None = None) -> datetime | None:
        now = now or dt_util.now()
        cut = self.seconds_to_cutoff(now)
        return None if cut is None else now + timedelta(seconds=cut)

    def usable_before_window_end(self, now: datetime) -> float:
        """How much of today's remaining time can still be used before the window
        closes, counting the required breaks between sessions."""
        rem = self.remaining_today()
        if not self.in_window(now):
            return 0.0
        win = self.window_left(now)
        t = win if win is not None else rem
        r = self.rules()
        lim = self.session_limit()
        if lim is None:
            return min(rem, t)

        # After the day's break there is no session limit any more.
        unlimited = float("inf")
        ts = time.time()
        until = self.c.forced_pause_until
        if until and until > ts:
            t -= until - ts
            sess = unlimited
        else:
            sess = lim - self.c.session_used
            if not self.c.active and self.c.pause_started:
                rested = ts - self.c.pause_started
                if rested >= r.pause * 60:
                    # full break done: counts as the day's break only if begun in the window
                    sess = unlimited if self.c.pause_counts else r.session * 60
                elif sess <= 0:
                    t -= r.pause * 60 - rested
                    sess = unlimited
            elif sess <= 0:
                t -= r.pause * 60
                sess = unlimited

        usable = 0.0
        while t > 0 and rem > 0:
            chunk = min(sess, rem, t)
            usable += chunk
            rem -= chunk
            t -= chunk
            if rem <= 0 or t <= 0:
                break
            t -= r.pause * 60
            sess = unlimited
        return max(0.0, usable)

    def fits(self, now: datetime) -> bool:
        return self.usable_before_window_end(now) >= self.remaining_today() - 60

    def status(self) -> str:
        now = dt_util.now()
        if self.s.force_block:
            return STATUS_BLOCKED
        if self.c.active:
            return STATUS_ACTIVE
        if not self.in_window(now):
            return STATUS_OUTSIDE
        if self.forced_pause_until():
            return STATUS_FORCED_PAUSE
        if self.remaining_today() <= 0:
            return STATUS_LIMIT
        return STATUS_IDLE

    def week_days(self) -> list[dict[str, Any]]:
        """Mon..Sun breakdown for dashboards."""
        today = dt_util.now().date()
        monday = today - timedelta(days=today.weekday())
        out = []
        for i in range(7):
            d = monday + timedelta(days=i)
            iso = d.isoformat()
            used = self.c.days_used.get(iso, 0.0)
            extra = self.c.days_extra.get(iso, 0.0)
            limit = self.rules(d).limit * 60
            if d < today:
                state, left = "past", 0.0
                saved = max(0.0, limit + extra - used)
            elif d == today:
                state, left, saved = "today", self.remaining_today(), 0.0
            else:
                state, left, saved = "future", float(limit), 0.0
            out.append(
                {
                    "name": WEEKDAY_SHORT[i],
                    "date": d.strftime("%d.%m"),
                    "state": state,
                    "type": self.day_type(d),
                    "limit_min": int(limit // 60),
                    "used_min": int(used // 60),
                    "extra_min": int(extra // 60),
                    "left_min": int(left // 60),
                    "saved_min": int(saved // 60),
                    "limit": fmt_short(limit),
                    "used": fmt_short(used),
                    "extra": fmt_short(extra) if extra else "",
                    "left": fmt_short(left),
                    "saved": fmt_short(saved) if saved else "",
                }
            )
        return out

    # ---------- child actions ----------
    async def async_start_session(self) -> None:
        now = dt_util.now()
        self._rollover(now)
        if self.c.active:
            return
        if self.s.force_block:
            raise HomeAssistantError("Інтернет заблоковано батьками")
        if not self.devices:
            raise HomeAssistantError("Жоден гаджет не стоїть у режимі «За таймером»")
        if not self.in_window(now):
            raise HomeAssistantError(f"Інтернет можна лише {self.window_text()}")
        self._clear_finished_pause()
        until = self.forced_pause_until()
        if until:
            raise HomeAssistantError(f"Перерва до {dt_util.as_local(until):%H:%M}")
        if self.remaining_today() <= 0:
            raise HomeAssistantError("Час на сьогодні вичерпано")

        r = self.rules()
        ts = time.time()
        lim = self.session_limit()
        if lim is not None and self.c.pause_started:
            if ts - self.c.pause_started >= r.pause * 60:
                if self.c.pause_counts:
                    self._finish_break()  # full break begun in the window = the day's break
                else:
                    # full break, but too early: just a fresh session, break still owed
                    self.c.session_used = 0.0
                    self.c.session_extra = 0.0
            elif self.c.session_used >= lim:
                self.c.forced_pause_until = self.c.pause_started + r.pause * 60
                raise HomeAssistantError(
                    f"Перерва до {dt_util.as_local(self.forced_pause_until()):%H:%M}"
                )

        self.c.active = True
        self.c.pause_started = None
        self._last_mono = time.monotonic()
        # Levels already passed at the start are not announced (the dashboard shows them).
        self.c.warned_levels = []
        self._check_warnings(now, silent=True)
        await self._after_change()

    async def async_pause_session(self) -> None:
        if not self.c.active:
            return
        self._stop(time.time())
        await self._after_change()

    async def async_add_extra(self) -> None:
        self._rollover(dt_util.now())
        if self.c.extra_used_today:
            raise HomeAssistantError("Додатковий час можна взяти лише раз на день")
        grant = self.extra_available()
        if grant < 60:
            raise HomeAssistantError(
                "Резерву на тиждень немає: додатковий час буде, коли в інші дні "
                "використаєш менше норми"
            )
        self.c.extra_used_today = True
        self._add_day_extra(grant)
        self.c.week_extras += grant
        if self.session_limit() is not None:
            self.c.session_extra += grant  # before the day's break: the break moves later
        self._send(
            CONF_NOTIFY_PARENT,
            "Додатковий час",
            f"{self.child_name} додав(ла) {fmt(grant)}. "
            f"Резерв на тиждень: {fmt(self.reserve())}.",
        )
        await self._after_change()

    # ---------- parent actions ----------
    async def async_parent_bonus(self, minutes: int) -> None:
        self._rollover(dt_util.now())
        self._add_day_extra(minutes * 60)
        self.c.week_bonus += minutes * 60
        if minutes > 0 and self.session_limit() is not None:
            self.c.session_extra += minutes * 60
        await self._after_change()

    async def async_end_pause(self) -> None:
        """Parent ends the break early: it counts as the day's break."""
        self._finish_break()
        await self._after_change()

    async def async_test_warning(self) -> None:
        now = dt_util.now()
        cut = self.seconds_to_cutoff(now)
        self._warn(now, cut if cut is not None else self.s.warn_first * 60, test=True)

    # ---------- internals ----------
    def _add_day_extra(self, seconds: float) -> None:
        self.c.day_extra += seconds
        self.c.days_extra[self.c.day] = self.c.days_extra.get(self.c.day, 0.0) + seconds

    def _stop(self, ts: float) -> None:
        self._accumulate()
        self.c.active = False
        self.c.pause_started = ts
        self.c.pause_counts = self.break_window_open()
        self._last_mono = None

    def _finish_break(self) -> None:
        """The day's break is taken: no session limit for the rest of the day."""
        self.c.forced_pause_until = None
        self.c.session_used = 0.0
        self.c.session_extra = 0.0
        self.c.pause_counts = False
        if self.rules().session:
            self.c.break_done = True

    def _clear_finished_pause(self) -> None:
        if self.c.forced_pause_until and self.c.forced_pause_until <= time.time():
            self._finish_break()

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
            self.c.days_used[self.c.day] = self.c.days_used.get(self.c.day, 0.0) + elapsed

    def _rollover(self, now: datetime) -> None:
        today = now.date()
        monday = (today - timedelta(days=today.weekday())).isoformat()
        if self.c.week != monday:
            self.c.week = monday
            self.c.week_used = self.c.week_bonus = self.c.week_extras = 0.0
            self.c.days_used = {}
            self.c.days_extra = {}
        if self.c.day != today.isoformat():
            self.c.day = today.isoformat()
            self.c.day_used = self.c.day_extra = self.c.session_used = self.c.session_extra = 0.0
            self.c.forced_pause_until = None
            self.c.pause_started = None
            self.c.pause_counts = False
            self.c.break_done = False
            self.c.extra_used_today = False
            self.c.break_hint_sent = False
            self.c.warned_levels = []

    def _warn_levels(self) -> list[int]:
        return sorted({int(x) for x in (self.s.warn_first, self.s.warn_second) if int(x) > 0}, reverse=True)

    def _check_warnings(self, now: datetime, silent: bool = False) -> None:
        cut = self.seconds_to_cutoff(now)
        if cut is None:
            return
        fired = False
        for lvl in self._warn_levels():
            if cut <= lvl * 60:
                if lvl not in self.c.warned_levels:
                    self.c.warned_levels.append(lvl)
                    fired = True
            elif cut > lvl * 60 + REARM_MARGIN and lvl in self.c.warned_levels:
                self.c.warned_levels.remove(lvl)  # e.g. after +30: warn again later
        if fired and not silent:
            self._warn(now, cut)

    @callback
    def _warn(self, now: datetime, cut: float, test: bool = False) -> None:
        at = now + timedelta(seconds=cut)
        reason = self.cutoff_reason(now) or "закінчується час"
        title = "Перевірка попередження" if test else "Скоро вимкнеться інтернет"
        if self.s.warn_phone:
            self._send(
                CONF_NOTIFY_CHILD,
                title,
                f"Інтернет вимкнеться через {fmt(cut)} (о {at:%H:%M}): {reason}.",
            )
        if self.s.warn_light:
            self.hass.async_create_background_task(self._blink(), f"{DOMAIN}_blink")

    async def _blink(self) -> None:
        entity_id = str(self.opts.get(CONF_WARN_LIGHT) or "").strip()
        if not entity_id or self._blink_lock.locked():
            return
        async with self._blink_lock:
            st = self.hass.states.get(entity_id)
            if st is None or st.state not in ("on", "off"):
                _LOGGER.warning("Cannot blink %s (state: %s)", entity_id, st.state if st else None)
                return
            domain = entity_id.split(".", 1)[0]
            first, second = ("turn_off", "turn_on") if st.state == "on" else ("turn_on", "turn_off")
            try:
                for _ in range(BLINK_TIMES):
                    for service in (first, second):
                        await self.hass.services.async_call(
                            domain, service, {"entity_id": entity_id}, blocking=True
                        )
                        await asyncio.sleep(BLINK_DELAY)
            except HomeAssistantError as err:
                _LOGGER.warning("Blinking %s failed: %s", entity_id, err)

    async def _tick(self, now: datetime) -> None:
        now = dt_util.as_local(now)
        self._accumulate()
        self._rollover(now)
        ts = time.time()

        if self.c.active:
            r = self.rules()
            if self.s.force_block:
                self._stop(ts)
            elif not self.in_window(now):
                self._stop(ts)
                self._send(CONF_NOTIFY_CHILD, "Інтернет вимкнено",
                           f"Часові рамки закінчились. Інтернет можна {self.window_text()}.")
            elif self.remaining_today() <= 0:
                self._stop(ts)
                msg = "Час на сьогодні закінчився."
                if self.extra_available() >= 60:
                    msg += f" Можна додати ще з резерву тижня ({fmt(self.reserve())})."
                self._send(CONF_NOTIFY_CHILD, "Час вичерпано", msg)
                self._send(CONF_NOTIFY_PARENT, "Час вичерпано",
                           f"{self.child_name}: денний ліміт вичерпано.")
            elif (lim := self.session_limit()) is not None and self.c.session_used >= lim:
                self._stop(ts)
                self.c.forced_pause_until = ts + r.pause * 60
                until = dt_util.as_local(dt_util.utc_from_timestamp(self.c.forced_pause_until))
                self._send(CONF_NOTIFY_CHILD, "Перерва",
                           f"Час на перерву. Після {until:%H:%M} решту дня можна грати без перерв.")
            else:
                if self.break_window_open() and not self.c.break_hint_sent:
                    self.c.break_hint_sent = True
                    self._send(CONF_NOTIFY_CHILD, "Можна на перерву",
                               f"Якщо зараз натиснеш «Пауза» і відпочинеш {fmt(r.pause * 60)}, "
                               "перерву зараховано, і далі гратимеш без перерв.")
                self._check_warnings(now)
        elif self.c.forced_pause_until and self.c.forced_pause_until <= ts:
            self._clear_finished_pause()
            if self.in_window(now) and self.remaining_today() > 0 and not self.s.force_block:
                self._send(CONF_NOTIFY_CHILD, "Перерва закінчилась",
                           f"Можна продовжувати без перерв. Сьогодні лишилось {fmt(self.remaining_today())}.")

        await self._enforce()
        if ts - self._last_save >= SAVE_EVERY:
            await self._save()
        self._notify_listeners()

    async def _after_change(self) -> None:
        await self._save()
        await self._enforce(force=True)
        self._notify_listeners()

    def wanted_blocked(self, mac: str) -> bool | None:
        """Router state a device should have now (None = leave it alone)."""
        mode = self.device_mode(mac)
        if mode == DEV_IGNORE:
            return None
        if mode == DEV_BLOCK:
            return True
        if mode == DEV_ALLOW:
            return self.s.force_block
        return self.s.force_block or not self.c.active

    async def _enforce(self, force: bool = False) -> None:
        """Make the router match the wanted state of every managed device."""
        data = self.coordinator.data
        if data is None:
            return
        changes: dict[str, bool] = {}
        for mac in self.s.device_modes:
            want = self.wanted_blocked(mac)
            if want is None:
                continue
            dev = data.devices.get(mac)
            if dev is None:
                if mac not in self._missing_warned:
                    self._missing_warned.add(mac)
                    _LOGGER.warning("%s is not in the router's parental-control list", mac)
                continue
            if dev.blocked != want:
                changes[mac] = want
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
        await self._store.async_save({"counters": asdict(self.c), "settings": asdict(self.s)})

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
