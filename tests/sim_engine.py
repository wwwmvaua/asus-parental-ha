"""Offline simulation of the screen-time engine (no Home Assistant needed).

Run:  python3 tests/sim_engine.py
Stubs the few HA modules the engine imports and drives a fake clock.
"""

from __future__ import annotations

import asyncio
import py_compile
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "custom_components" / "asus_parental"
TZ = timezone(timedelta(hours=2))

# ---------- syntax check of every module ----------
for f in sorted(PKG_DIR.glob("*.py")):
    py_compile.compile(str(f), doraise=True)
print("syntax OK:", ", ".join(f.name for f in sorted(PKG_DIR.glob("*.py"))))


# ---------- fake clock ----------
class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 2, 9, 0, tzinfo=TZ)  # Wednesday
        self.mono = 1000.0

    def advance(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)
        self.mono += minutes * 60

    def set(self, dt: datetime) -> None:
        delta = (dt - self.now).total_seconds()
        self.now = dt
        self.mono += max(0.0, delta)


CLOCK = Clock()


# ---------- HA stubs ----------
def _mod(name: str, **attrs) -> types.ModuleType:
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m
    return m


class HomeAssistantError(Exception):
    pass


STORE: dict[str, dict] = {}


class Store:
    def __init__(self, hass, version, key) -> None:
        self.key = key

    async def async_load(self):
        return STORE.get(self.key)

    async def async_save(self, data) -> None:
        import copy

        STORE[self.key] = copy.deepcopy(data)


_mod("homeassistant")
_mod("homeassistant.core", HomeAssistant=object, callback=lambda f: f)
_mod("homeassistant.exceptions", HomeAssistantError=HomeAssistantError)
_mod("homeassistant.helpers")
_mod("homeassistant.helpers.event", async_track_time_interval=lambda hass, cb, interval: (lambda: None))
_mod("homeassistant.helpers.storage", Store=Store)
_mod("homeassistant.util")
_mod(
    "homeassistant.util.dt",
    now=lambda: CLOCK.now,
    as_local=lambda d: d.astimezone(TZ),
    utc_from_timestamp=lambda ts: datetime.fromtimestamp(ts, timezone.utc),
)
sys.modules["homeassistant.util"].dt = sys.modules["homeassistant.util.dt"]
_mod("asyncssh", Error=Exception, connect=None)

pkg = types.ModuleType("asus_parental")
pkg.__path__ = [str(PKG_DIR)]
sys.modules["asus_parental"] = pkg

from asus_parental import engine as eng  # noqa: E402
from asus_parental.const import DEV_ALLOW, DEV_BLOCK, DEV_IGNORE, DEV_TIMER  # noqa: E402
from asus_parental.router import ChildDevice, ParentalState  # noqa: E402

eng.time = types.SimpleNamespace(time=lambda: CLOCK.now.timestamp(), monotonic=lambda: CLOCK.mono)
eng.BLINK_DELAY = 0


# ---------- fake hass / router ----------
class State:
    def __init__(self, state) -> None:
        self.state = state


class Services:
    def __init__(self, hass) -> None:
        self.hass = hass
        self.calls: list[tuple] = []

    async def async_call(self, domain, service, data, blocking=False):
        self.calls.append((domain, service, data))
        if domain in ("switch", "light"):
            self.hass.light = "on" if service == "turn_on" else "off"


class Hass:
    def __init__(self) -> None:
        self.services = Services(self)
        self.light = "on"
        self.tasks: list = []

        class _States:
            def get(_, eid):
                return State(self.light) if eid == "switch.svitlo_kolia" else None

        self.states = _States()

    def async_create_task(self, coro):
        self.tasks.append(asyncio.ensure_future(coro))

    def async_create_background_task(self, coro, name):
        self.tasks.append(asyncio.ensure_future(coro))

    async def drain(self):
        while self.tasks:
            t = self.tasks.pop(0)
            await t

    def notes(self):
        return [c for c in self.services.calls if c[0] == "notify"]

    def toggles(self):
        return [c for c in self.services.calls if c[0] in ("switch", "light")]


class Router:
    def __init__(self, state: ParentalState) -> None:
        self.state = state
        self.writes = 0

    async def set_many(self, changes):
        self.writes += 1
        for mac, blocked in changes.items():
            self.state.devices[mac].mode = "2" if blocked else "0"


PS = "28:66:E3:36:B4:F7"
PS_LAN = "2C:CC:44:AB:2C:F0"
PHONE = "12:4B:F6:E8:F7:CA"


def make_engine(options=None, store=None):
    STORE.clear()
    if store is not None:
        STORE["asus_parental.e1"] = store
    hass = Hass()
    state = ParentalState(
        enabled_globally=True,
        separator=">",
        devices={m: ChildDevice(m, m, "0") for m in (PS, PS_LAN, PHONE)},
    )
    router = Router(state)
    coordinator = types.SimpleNamespace(data=state, router=router)

    async def _refresh():
        return None

    coordinator.async_request_refresh = _refresh
    opts = {
        "child_name": "Коля",
        "devices": [PS, PS_LAN],
        "notify_child": "notify.mobile_app_kolia",
        "notify_parent": "notify.mobile_app_tato",
        "warn_light": "switch.svitlo_kolia",
        **(options or {}),
    }
    entry = types.SimpleNamespace(entry_id="e1", options=opts)
    e = eng.ScreenTimeEngine(hass, entry, coordinator)
    return e, hass, state


async def tick_minutes(e, hass, minutes):
    """Advance the clock in 15 s steps, running the engine tick each time."""
    for _ in range(int(minutes * 4)):
        CLOCK.advance(0.25)
        await e._tick(CLOCK.now)
        await hass.drain()


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


async def expect_error(coro, text):
    try:
        await coro
    except HomeAssistantError as err:
        check(text in str(err), f"refused: «{err}»")
        return
    raise AssertionError(f"expected error containing {text!r}")


def blocked(state, mac):
    return state.devices[mac].blocked


async def main():
    # ---------------- 1. weekday: window, warnings, limit, +30 ----------------
    print("\n1) Будній день, рамки 10:00–22:00, ліміт 180 хв")
    CLOCK.set(datetime(2026, 12, 2, 9, 0, tzinfo=TZ))
    e, hass, st = make_engine()
    await e.async_start()
    await e.async_set("window_start", "10:00")
    await e.async_set("window_end", "22:00")
    check(blocked(st, PS) and blocked(st, PS_LAN), "timer devices blocked at start")
    check(not blocked(st, PHONE), "phone (not on timer) untouched")
    check(e.status() == "outside_window", "09:00 → поза рамками")
    await expect_error(e.async_start_session(), "10:00–22:00")

    CLOCK.set(datetime(2026, 12, 2, 10, 0, tzinfo=TZ))
    check(e.fits(CLOCK.now), "10:00: 3 h fit before 22:00")
    await e.async_start_session()
    check(not blocked(st, PS), "session started → PS open")
    check(e.cutoff_at().strftime("%H:%M") == "13:00", "cut-off predicted 13:00")

    await tick_minutes(e, hass, 149)
    check(not hass.toggles(), "no warning before 30 min left")
    await tick_minutes(e, hass, 1.25)
    check(len(hass.notes()) == 1 and "вимкнеться через 30 хв" in hass.notes()[0][2]["message"], "30-min warning to phone")
    check(len(hass.toggles()) == 2 and hass.light == "on", "light blinked once and restored to on")

    await tick_minutes(e, hass, 20)
    check(len(hass.notes()) == 2 and "вимкнеться через 10 хв" in hass.notes()[1][2]["message"], "10-min warning to phone")
    check(len(hass.toggles()) == 4, "light blinked once again")

    await tick_minutes(e, hass, 10)
    check(not e.c.active and blocked(st, PS), "13:00 limit reached → blocked")
    check(e.status() == "limit", "status: limit")
    print("    reserve after Mon/Tue unused:", eng.fmt(e.reserve()))
    check(abs(e.reserve() - 360 * 60) < 120, "reserve = 6 h (Mon+Tue unused)")

    await e.async_add_extra()
    check(abs(e.remaining_today() - 30 * 60) < 60, "+30 gives 30 min")
    await e.async_start_session()
    await hass.drain()
    n = len(hass.notes())
    await tick_minutes(e, hass, 21)
    check(len(hass.notes()) == n + 1 and "хв" in hass.notes()[-1][2]["message"], "after +30: 10-min warning again")
    await tick_minutes(e, hass, 10)
    check(not e.c.active, "extra 30 min used up → stopped")
    days = {d["name"]: d for d in e.week_days()}
    check(days["Ср"]["used_min"] in (209, 210) and days["Ср"]["extra"] == "0:30", "week table: Wed used 3:30 incl +0:30")
    check(days["Пн"]["saved"] == "3:00", "week table: Mon saved 3:00")
    check(days["Сб"]["left"] == "6:00" and days["Сб"]["state"] == "future", "week table: Sat planned 6:00")

    # ---------------- 2. reserve empty on Monday ----------------
    print("\n2) Понеділок: резерву немає")
    CLOCK.set(datetime(2026, 11, 30, 12, 0, tzinfo=TZ))
    e, hass, st = make_engine()
    await e.async_start()
    check(e.reserve() == 0, "Monday reserve 0 (27 h = exact weekly norm)")
    await expect_error(e.async_add_extra(), "Резерву")

    # ---------------- 3. window end cuts the session ----------------
    print("\n3) Кінець рамок раніше за ліміт")
    CLOCK.set(datetime(2026, 12, 2, 21, 0, tzinfo=TZ))
    e, hass, st = make_engine()
    await e.async_start()
    await e.async_set("window_end", "22:00")
    check(not e.fits(CLOCK.now), "21:00 with 3 h left → не встигає")
    check(abs(e.usable_before_window_end(CLOCK.now) - 3600) < 5, "usable 1 h")
    await e.async_start_session()
    check(e.cutoff_reason(CLOCK.now) == "кінець часових рамок", "reason: window end")
    await tick_minutes(e, hass, 61)
    check(not e.c.active and blocked(st, PS), "22:00 → stopped and blocked")
    check(e.status() == "outside_window", "status outside window")

    # ---------------- 4. weekend sessions + breaks ----------------
    print("\n4) Субота: сесія 180, перерва 120")
    CLOCK.set(datetime(2026, 12, 5, 10, 0, tzinfo=TZ))
    e, hass, st = make_engine()
    await e.async_start()
    await e.async_set("window_start", "10:00")
    check(e.fits(CLOCK.now), "10:00: 6 h with a 2 h break fit before 22:00")
    CLOCK.set(datetime(2026, 12, 5, 18, 0, tzinfo=TZ))
    check(not e.fits(CLOCK.now), "18:00: 6 h do not fit")
    check(abs(e.usable_before_window_end(CLOCK.now) - 3 * 3600) < 5, "18:00: usable 3 h (break would end after 22:00)")
    CLOCK.set(datetime(2026, 12, 5, 10, 0, tzinfo=TZ))
    await e.async_start_session()
    check(e.cutoff_reason(CLOCK.now) == "кінець сесії, далі перерва", "reason: session end")
    await tick_minutes(e, hass, 181)
    check(e.status() == "forced_pause" and blocked(st, PS), "after 3 h → forced break")
    check(e.fits(CLOCK.now), "13:01: remaining 3 h still fit after break")

    # ---------------- 5. force block + per-device modes ----------------
    print("\n5) Примусове блокування і режими гаджетів")
    CLOCK.set(datetime(2026, 12, 2, 15, 0, tzinfo=TZ))
    e, hass, st = make_engine()
    await e.async_start()
    await e.async_set_device_mode(PHONE, DEV_ALLOW)
    await e.async_set_device_mode(PS_LAN, DEV_BLOCK)
    await e.async_start_session()
    check(not blocked(st, PS) and blocked(st, PS_LAN) and not blocked(st, PHONE), "timer open, block closed, allow open")
    await e.async_set("force_block", True)
    check(not e.c.active and blocked(st, PS) and blocked(st, PHONE), "force block → session stopped, all closed")
    check(e.status() == "blocked", "status blocked")
    await expect_error(e.async_start_session(), "батьками")
    await e.async_set("force_block", False)
    check(not blocked(st, PHONE) and blocked(st, PS), "unblock → allow open again, timer waits for start")
    await e.async_set_device_mode(PHONE, DEV_IGNORE)
    st.devices[PHONE].mode = "2"
    await e._enforce(force=True)
    check(blocked(st, PHONE), "ignored device left as router has it")
    await e.async_set_device_mode(PS, DEV_ALLOW)
    await e.async_set_device_mode(PS_LAN, DEV_ALLOW)
    await expect_error(e.async_start_session(), "За таймером")

    # ---------------- 7. the day's break: early window, +30 once a day ----------------
    print("\n7a) Субота: перерва о 2:45 зараховується, далі без перерв")
    CLOCK.set(datetime(2026, 12, 5, 10, 0, tzinfo=TZ))
    e, hass, st = make_engine()
    await e.async_start()
    await e.async_start_session()
    await tick_minutes(e, hass, 149)
    check(not e.break_window_open(), "2:29 played: window still closed")
    await tick_minutes(e, hass, 1)
    check(e.break_window_open(), "2:30 played: window open")
    hints = [n for n in hass.notes() if n[2]["title"] == "Можна на перерву"]
    check(len(hints) == 1, "child notified once that the break may start")
    await tick_minutes(e, hass, 15)
    await e.async_pause_session()
    check(e.c.pause_counts, "pause at 2:45 counts as the day's break (if long enough)")
    await tick_minutes(e, hass, 120)
    await e.async_start_session()
    check(e.c.break_done and e.session_remaining() is None, "after 2 h break: no session limit any more")
    check(e.fits(CLOCK.now), "rest of the day fits")
    await tick_minutes(e, hass, 196)
    check(e.status() == "limit" and not e.c.forced_pause_until, "played the remaining 3:15 without a forced break")

    print("\n7b) Субота: повна перерва надто рано — нові 3 год, але перерва ще обов'язкова")
    CLOCK.set(datetime(2026, 12, 5, 10, 0, tzinfo=TZ))
    e, hass, st = make_engine()
    await e.async_start()
    await e.async_start_session()
    await tick_minutes(e, hass, 60)
    await e.async_pause_session()
    check(not e.c.pause_counts, "pause at 1:00 is outside the window")
    await tick_minutes(e, hass, 120)
    await e.async_start_session()
    check(not e.c.break_done and abs(e.session_remaining() - 180 * 60) < 60, "fresh 3 h session, break still owed")
    await tick_minutes(e, hass, 181)
    check(e.status() == "forced_pause", "forced break after the new 3 h")

    print("\n7c) Субота: коротка пауза у вікні не рахується")
    CLOCK.set(datetime(2026, 12, 5, 10, 0, tzinfo=TZ))
    e, hass, st = make_engine()
    await e.async_start()
    await e.async_start_session()
    await tick_minutes(e, hass, 160)
    await e.async_pause_session()
    await tick_minutes(e, hass, 30)
    await e.async_start_session()
    check(not e.c.break_done and abs(e.session_remaining() - 20 * 60) < 60, "30 min pause: session continues, 20 min left")
    await tick_minutes(e, hass, 21)
    check(e.status() == "forced_pause", "forced break at 3:00 of play")
    CLOCK.advance(121)
    await e._tick(CLOCK.now)
    await hass.drain()
    check(e.c.break_done, "forced break over → counts as the day's break")

    print("\n7d) Субота: +30 у першій сесії відсуває перерву на 3:30, лише раз на день")
    CLOCK.set(datetime(2026, 12, 5, 10, 0, tzinfo=TZ))
    e, hass, st = make_engine()
    await e.async_start()
    await e.async_start_session()
    await tick_minutes(e, hass, 60)
    await e.async_add_extra()
    check(abs(e.session_limit() - 210 * 60) < 1, "break point moved to 3:30")
    await expect_error(e.async_add_extra(), "раз на день")
    await tick_minutes(e, hass, 125)
    check(e.c.active and e.status() == "active", "3:05 played: still playing")
    check(e.break_window_open(), "window 3:00–3:30 open")
    await tick_minutes(e, hass, 26)
    check(e.status() == "forced_pause", "forced break at 3:30")

    # ---------------- 6. migration from v0.2 storage ----------------
    print("\n6) Міграція зі сховища v0.2")
    CLOCK.set(datetime(2026, 12, 2, 15, 0, tzinfo=TZ))
    old = {"day": "2026-12-02", "week": "2026-11-30", "day_used": 1200.0, "day_extra": 0.0,
           "week_used": 1200.0, "week_bonus": 0.0, "week_extras": 0.0, "session_used": 0.0,
           "pause_started": None, "forced_pause_until": None, "active": True, "warned": False}
    e, hass, st = make_engine(options={"night_start": "22:00:00", "night_end": "07:00:00",
                                       "weekday_limit": 120}, store=old)
    await e.async_start()
    check(e.s.window_start == "07:00" and e.s.window_end == "22:00", "window seeded from night 22:00–07:00")
    check(e.s.weekday_limit == 120, "weekday limit seeded from options")
    check(e.s.device_modes == {PS: DEV_TIMER, PS_LAN: DEV_TIMER}, "devices put on timer")
    check(not e.c.active and abs(e.remaining_today() - 100 * 60) < 1, "session not resumed; 100 min left")
    check(e.c.days_used.get("2026-12-02") == 1200.0, "today's usage carried into the week table")
    saved = STORE["asus_parental.e1"]
    check("counters" in saved and "settings" in saved, "new storage format written")

    print("\nALL OK")


asyncio.run(main())
