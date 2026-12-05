"""Constants for ASUS Parental Control (screen time)."""

DOMAIN = "asus_parental"

DEFAULT_PORT = 22
DEFAULT_USERNAME = "admin"

UPDATE_INTERVAL_SECONDS = 60

# MULTIFILTER_ENABLE per device (ASUSWRT): 0 = allowed, 1 = router schedule, 2 = blocked
MODE_ALLOWED = "0"
MODE_BLOCKED = "2"

# ---- Option keys (integration settings, changed via "Configure") ----
CONF_CHILD_NAME = "child_name"
CONF_DEVICES = "devices"  # devices put on the timer when the integration is first set up
CONF_WEEKDAY_SESSION = "weekday_session"
CONF_WEEKDAY_PAUSE = "weekday_pause"
CONF_EXTRA_STEP = "extra_step"
CONF_HOLIDAYS = "holidays"
CONF_NOTIFY_CHILD = "notify_child"
CONF_NOTIFY_PARENT = "notify_parent"
CONF_WARN_LIGHT = "warn_light"  # switch./light. entity that blinks before the cut-off

# Legacy option keys (v0.2): used once to seed the dashboard settings below.
CONF_WEEKDAY_LIMIT = "weekday_limit"
CONF_WEEKEND_LIMIT = "weekend_limit"
CONF_WEEKEND_SESSION = "weekend_session"
CONF_WEEKEND_PAUSE = "weekend_pause"
CONF_WEEKLY_CAP = "weekly_cap"
CONF_NIGHT_START = "night_start"
CONF_NIGHT_END = "night_end"
CONF_HOLIDAY_MODE = "holiday_mode"
CONF_WARN_MINUTES = "warn_minutes"

# All durations in minutes
DEFAULT_OPTIONS = {
    CONF_CHILD_NAME: "Дитина",
    CONF_DEVICES: [],
    CONF_WEEKDAY_SESSION: 0,  # 0 = no continuous-session limit
    CONF_WEEKDAY_PAUSE: 0,
    CONF_EXTRA_STEP: 30,
    CONF_HOLIDAYS: "",
    CONF_NOTIFY_CHILD: "",
    CONF_NOTIFY_PARENT: "",
    CONF_WARN_LIGHT: "",
    # legacy seeds
    CONF_WEEKDAY_LIMIT: 180,
    CONF_WEEKEND_LIMIT: 360,
    CONF_WEEKEND_SESSION: 180,
    CONF_WEEKEND_PAUSE: 120,
    CONF_WEEKLY_CAP: 1620,  # 27 h
    CONF_NIGHT_START: "22:00:00",
    CONF_NIGHT_END: "07:00:00",
    CONF_HOLIDAY_MODE: False,
    CONF_WARN_MINUTES: 10,
}

# ---- Per-device modes (select entity per router device) ----
DEV_TIMER = "timer"  # internet only during the child's session
DEV_ALLOW = "allow"  # always open (still closed by the parent's force block)
DEV_BLOCK = "block"  # always closed
DEV_IGNORE = "ignore"  # integration leaves this device alone

DEVICE_MODE_TEXT = {
    DEV_TIMER: "За таймером",
    DEV_ALLOW: "Завжди дозволено",
    DEV_BLOCK: "Завжди заблоковано",
    DEV_IGNORE: "Не керувати",
}

# ---- Engine statuses ----
STATUS_ACTIVE = "active"
STATUS_IDLE = "idle"
STATUS_FORCED_PAUSE = "forced_pause"
STATUS_OUTSIDE = "outside_window"
STATUS_LIMIT = "limit"
STATUS_BLOCKED = "blocked"

STATUS_TEXT = {
    STATUS_ACTIVE: "Інтернет увімкнено",
    STATUS_IDLE: "Пауза — можна почати",
    STATUS_FORCED_PAUSE: "Обов'язкова перерва",
    STATUS_OUTSIDE: "Поза часовими рамками",
    STATUS_LIMIT: "Час на сьогодні вичерпано",
    STATUS_BLOCKED: "Заблоковано батьками",
}

DAY_WEEKDAY = "weekday"
DAY_WEEKEND = "weekend"
DAY_HOLIDAY = "holiday"
DAY_TEXT = {DAY_WEEKDAY: "Будній день", DAY_WEEKEND: "Вихідний", DAY_HOLIDAY: "Канікули"}

WEEKDAY_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]
