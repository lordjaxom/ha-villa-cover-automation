"""__init__"""
from __future__ import annotations

import logging
from typing import Any

import yaml

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.typing import ConfigType

from .const import (
    CONF_CLOSE_TIME_ENTITY,
    CONF_COVERS_YAML,
    CONF_NAME,
    CONF_OPEN_TIME_ENTITY,
    CONF_WEATHER_ENTITY,
    CONF_WORKDAY_ENTITY,
    DOMAIN,
    SERVICE_CLOSE_ALL,
    SERVICE_OPEN_ALL,
)

_LOGGER = logging.getLogger(__name__)


type VillaCoverConfigEntry = ConfigEntry[dict[str, Any]]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up Villa Cover Automation and register services."""

    async def handle_open_all(call: ServiceCall) -> None:
        await _apply_mode(hass, "open")

    async def handle_close_all(call: ServiceCall) -> None:
        await _apply_mode(hass, "close")

    hass.services.async_register(DOMAIN, SERVICE_OPEN_ALL, handle_open_all)
    hass.services.async_register(DOMAIN, SERVICE_CLOSE_ALL, handle_close_all)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: VillaCoverConfigEntry) -> bool:
    """Set up a config entry."""
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = entry

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: VillaCoverConfigEntry) -> bool:
    """Unload a config entry."""
    hass.data[DOMAIN].pop(entry.entry_id, None)
    return True


async def _async_update_listener(
    hass: HomeAssistant,
    entry: VillaCoverConfigEntry,
) -> None:
    """Reload the config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def _apply_mode(hass: HomeAssistant, mode: str) -> None:
    """Apply open or close mode to all configured covers."""
    entries: dict[str, VillaCoverConfigEntry] = hass.data.get(DOMAIN, {})

    if not entries:
        _LOGGER.warning("No %s config entries found", DOMAIN)
        return

    for entry in entries.values():
        covers = _parse_covers(entry.options.get(CONF_COVERS_YAML, ""))
        is_workday = _is_workday(hass, entry)

        for cover in covers:
            cover_entity = cover.get("cover_entity")
            if not cover_entity:
                _LOGGER.warning("Skipping cover without cover_entity: %s", cover)
                continue

            position = _pick_position(cover, mode, is_workday)

            if position < 0:
                _LOGGER.debug(
                    "Skipping %s for mode %s because position is %s",
                    cover_entity,
                    mode,
                    position,
                )
                continue

            _LOGGER.info(
                "Setting %s to position %s for mode %s",
                cover_entity,
                position,
                mode,
            )

            await hass.services.async_call(
                "cover",
                "set_cover_position",
                {
                    "entity_id": cover_entity,
                    "position": position,
                },
                blocking=False,
            )


def _parse_covers(covers_yaml: str) -> list[dict[str, Any]]:
    """Parse covers YAML from options."""
    if not covers_yaml.strip():
        return []

    try:
        parsed = yaml.safe_load(covers_yaml)
    except yaml.YAMLError as err:
        _LOGGER.error("Invalid covers YAML: %s", err)
        return []

    if parsed is None:
        return []

    if not isinstance(parsed, list):
        _LOGGER.error("covers_yaml must be a list")
        return []

    covers: list[dict[str, Any]] = []
    for item in parsed:
        if not isinstance(item, dict):
            _LOGGER.warning("Skipping invalid cover config item: %s", item)
            continue
        covers.append(item)

    return covers


def _is_workday(hass: HomeAssistant, entry: VillaCoverConfigEntry) -> bool:
    """Return whether today is a workday."""
    workday_entity = entry.options.get(CONF_WORKDAY_ENTITY)

    if not workday_entity:
        return True

    state = hass.states.get(workday_entity)
    if state is None:
        _LOGGER.warning("Workday entity %s not found; assuming workday", workday_entity)
        return True

    return state.state == "on"


def _pick_position(
    cover: dict[str, Any],
    mode: str,
    is_workday: bool,
) -> int:
    """Pick position for cover and mode."""
    if mode == "open":
        key = "open_position_workday" if is_workday else "open_position_weekend"
    elif mode == "close":
        key = "close_position_workday" if is_workday else "close_position_weekend"
    else:
        raise ValueError(f"Unsupported mode: {mode}")

    return _int_position(cover.get(key, -1))


def _int_position(value: Any) -> int:
    """Convert a configured position to int and clamp expected range."""
    try:
        position = int(value)
    except (TypeError, ValueError):
        return -1

    if position < -1:
        return -1

    if position > 100:
        return 100

    return position
