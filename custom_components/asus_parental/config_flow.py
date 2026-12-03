"""Config flow (router + child + devices) and options flow (all rules)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TimeSelector,
)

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
    DEFAULT_OPTIONS,
    DEFAULT_PORT,
    DEFAULT_USERNAME,
    DOMAIN,
)
from .router import AsusParentalRouter, ParentalState, RouterError


def _minutes(max_value: int) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(min=0, max=max_value, step=5, unit_of_measurement="хв", mode=NumberSelectorMode.BOX)
    )


def _device_selector(state: ParentalState | None) -> SelectSelector:
    options = [
        SelectOptionDict(value=d.mac, label=f"{d.name} ({d.mac})")
        for d in (state.devices.values() if state else [])
    ]
    return SelectSelector(SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST))


def _basic_schema(state: ParentalState | None) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_CHILD_NAME): TextSelector(),
            vol.Required(CONF_DEVICES): _device_selector(state),
            vol.Optional(CONF_NOTIFY_CHILD): TextSelector(),
            vol.Optional(CONF_NOTIFY_PARENT): TextSelector(),
        }
    )


def _rules_schema(state: ParentalState | None) -> vol.Schema:
    return _basic_schema(state).extend(
        {
            vol.Required(CONF_WEEKDAY_LIMIT): _minutes(1440),
            vol.Required(CONF_WEEKDAY_SESSION): _minutes(1440),
            vol.Required(CONF_WEEKDAY_PAUSE): _minutes(600),
            vol.Required(CONF_WEEKEND_LIMIT): _minutes(1440),
            vol.Required(CONF_WEEKEND_SESSION): _minutes(1440),
            vol.Required(CONF_WEEKEND_PAUSE): _minutes(600),
            vol.Required(CONF_WEEKLY_CAP): _minutes(10080),
            vol.Required(CONF_EXTRA_STEP): _minutes(240),
            vol.Required(CONF_WARN_MINUTES): _minutes(120),
            vol.Required(CONF_NIGHT_START): TimeSelector(),
            vol.Required(CONF_NIGHT_END): TimeSelector(),
            vol.Required(CONF_HOLIDAY_MODE): BooleanSelector(),
            vol.Optional(CONF_HOLIDAYS): TextSelector(TextSelectorConfig(multiline=True)),
        }
    )


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    out = {**DEFAULT_OPTIONS, **user_input}
    for k, v in out.items():
        if isinstance(v, float) and v.is_integer():
            out[k] = int(v)
    out[CONF_DEVICES] = [m.upper() for m in out[CONF_DEVICES]]
    return out


class AsusParentalConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._state: ParentalState | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return AsusParentalOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_HOST])
            self._abort_if_unique_id_configured()
            router = AsusParentalRouter(
                user_input[CONF_HOST], user_input[CONF_PORT],
                user_input[CONF_USERNAME], user_input[CONF_PASSWORD],
            )
            try:
                self._state = await router.read_state()
            except RouterError:
                errors["base"] = "cannot_connect"
            else:
                if not self._state.devices:
                    errors["base"] = "no_devices"
                else:
                    self._data = user_input
                    return await self.async_step_child()

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
                vol.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
                vol.Required(CONF_PASSWORD): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_child(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=f"Інтернет: {user_input[CONF_CHILD_NAME]}",
                data=self._data,
                options=_clean(user_input),
            )
        schema = self.add_suggested_values_to_schema(_basic_schema(self._state), DEFAULT_OPTIONS)
        return self.async_show_form(step_id="child", data_schema=schema)


class AsusParentalOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_clean(user_input))
        entry = self.config_entry
        state = None
        rd = getattr(entry, "runtime_data", None)
        if rd is not None:
            state = rd.coordinator.data
        current = {**DEFAULT_OPTIONS, **entry.options}
        schema = self.add_suggested_values_to_schema(_rules_schema(state), current)
        return self.async_show_form(step_id="init", data_schema=schema)
