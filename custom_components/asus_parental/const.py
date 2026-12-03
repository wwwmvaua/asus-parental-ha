"""Constants for ASUS Parental Control (screen time)."""

DOMAIN = "asus_parental"

DEFAULT_PORT = 22
DEFAULT_USERNAME = "admin"

UPDATE_INTERVAL_SECONDS = 60

# MULTIFILTER_ENABLE per device (ASUSWRT): 0 = allowed, 1 = router schedule, 2 = blocked
MODE_ALLOWED = "0"
MODE_BLOCKED = "2"

# Option keys
CONF_CHILD_NAME = "child_name"
CONF_DEVICES = "devices"
CONF_WEEKDAY_LIMIT = "weekday_limit"
CONF_WEEKDAY_SESSION = "weekday_session"
CONF_WEEKDAY_PAUSE = "weekday_pause"
CONF_WEEKEND_LIMIT = "weekend_limit"
CONF_WEEKEND_SESSION = "weekend_session"
CONF_WEEKEND_PAUSE = "weekend_pause"
CONF_WEEKLY_CAP = "weekly_cap"
CONF_EXTRA_STEP = "extra_step"
CONF_NIGHT_START = "night_start"
CONF_NIGHT_END = "night_end"
CONF_HOLIDAYS = "holidays"
CONF_HOLIDAY_MODE = "holiday_mode"
CONF_NOTIFY_CHILD = "notify_child"
CONF_NOTIFY_PARENT = "notify_parent"
CONF_WARN_MINUTES = "warn_minutes"

# All durations in minutes
DEFAULT_OPTIONS = {
    CONF_CHILD_NAME: "Дитина",
    CONF_DEVICES: [],
    CONF_WEEKDAY_LIMIT: 180,
    CONF_WEEKDAY_SESSION: 0,  # 0 = no continuous-session limit
    CONF_WEEKDAY_PAUSE: 0,
    CONF_WEEKEND_LIMIT: 360,
    CONF_WEEKEND_SESSION: 180,
    CONF_WEEKEND_PAUSE: 120,
    CONF_WEEKLY_CAP: 1620,  # 27 h
    CONF_EXTRA_STEP: 30,
    CONF_NIGHT_START: "22:00:00",
    CONF_NIGHT_END: "07:00:00",
    CONF_HOLIDAYS: "",
    CONF_HOLIDAY_MODE: False,
    CONF_NOTIFY_CHILD: "",
    CONF_NOTIFY_PARENT: "",
    CONF_WARN_MINUTES: 10,
}

# Engine statuses
STATUS_ACTIVE = "active"
STATUS_IDLE = "idle"
STATUS_FORCED_PAUSE = "forced_pause"
STATUS_NIGHT = "night"
STATUS_LIMIT = "limit"

STATUS_TEXT = {
    STATUS_ACTIVE: "Інтернет увімкнено",
    STATUS_IDLE: "Пауза — можна почати",
    STATUS_FORCED_PAUSE: "Обов'язкова перерва",
    STATUS_NIGHT: "Нічна заборона",
    STATUS_LIMIT: "Час на сьогодні вичерпано",
}

DAY_WEEKDAY = "weekday"
DAY_WEEKEND = "weekend"
DAY_HOLIDAY = "holiday"
DAY_TEXT = {DAY_WEEKDAY: "Будній день", DAY_WEEKEND: "Вихідний", DAY_HOLIDAY: "Канікули"}
