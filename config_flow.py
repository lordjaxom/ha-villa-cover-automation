"""config_flow"""
from __future__ import annotations

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.helpers import selector

from .const import (
    CONF_CLOSE_TIME_ENTITY,
    CONF_COVERS_YAML,
    CONF_OPEN_TIME_ENTITY,
    CONF_SUN_ELEVATION_THRESHOLD,
    CONF_SUN_ENTITY,
    CONF_SUN_PROTECTION_ENTITY,
    CONF_WEATHER_ENTITY,
    CONF_WORKDAY_ENTITY,
    DEFAULT_NAME,
    DEFAULT_SUN_ELEVATION_THRESHOLD,
    DEFAULT_SUN_ENTITY,
    DOMAIN,
)


class VillaCoverAutomationConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """VillaCoverAutomationConfigFlow"""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """async_step_user"""
        errors = {}

        if user_input is not None:
            await self.async_set_unique_id(DOMAIN)
            self._abort_if_unique_id_configured()

            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={
                    CONF_NAME: user_input[CONF_NAME],
                },
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=DEFAULT_NAME): str,
            }
        )

        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(config_entry):
        return VillaCoverAutomationOptionsFlow(config_entry)


class VillaCoverAutomationOptionsFlow(config_entries.OptionsFlow):
    """VillaCoverAutomationOptionsFlow"""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        super()
        self._config_entry = config_entry

    async def async_step_init(self, user_input=None):
        """async_step_init"""
        errors = {}

        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        options = self._config_entry.options

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_WEATHER_ENTITY,
                    default=options.get(CONF_WEATHER_ENTITY, ""),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="weather")
                ),
                vol.Required(
                    CONF_WORKDAY_ENTITY,
                    default=options.get(CONF_WORKDAY_ENTITY, ""),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="binary_sensor")
                ),
                vol.Required(
                    CONF_OPEN_TIME_ENTITY,
                    default=options.get(CONF_OPEN_TIME_ENTITY, ""),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="input_datetime")
                ),
                vol.Required(
                    CONF_CLOSE_TIME_ENTITY,
                    default=options.get(CONF_CLOSE_TIME_ENTITY, ""),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="input_datetime")
                ),
                vol.Optional(
                    CONF_SUN_PROTECTION_ENTITY,
                    default=options.get(CONF_SUN_PROTECTION_ENTITY, ""),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["input_boolean", "switch"])
                ),
                vol.Optional(
                    CONF_SUN_ENTITY,
                    default=options.get(CONF_SUN_ENTITY, DEFAULT_SUN_ENTITY),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sun")
                ),
                vol.Optional(
                    CONF_SUN_ELEVATION_THRESHOLD,
                    default=options.get(
                        CONF_SUN_ELEVATION_THRESHOLD,
                        DEFAULT_SUN_ELEVATION_THRESHOLD,
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=-90,
                        max=90,
                        step=0.5,
                        mode=selector.NumberSelectorMode.BOX,
                        unit_of_measurement="°",
                    )
                ),
                vol.Optional(
                    CONF_COVERS_YAML,
                    default=options.get(CONF_COVERS_YAML, ""),
                ): selector.TextSelector(
                    selector.TextSelectorConfig(
                        multiline=True,
                        type=selector.TextSelectorType.TEXT,
                    )
                ),
            }
        )

        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
        )
