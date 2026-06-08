"""__init__"""
from __future__ import annotations

import logging
from datetime import time as dt_time
from typing import Any

import yaml

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.event import async_track_time_change, async_track_state_change_event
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

    entry_data: dict[str, Any] = {
        "entry": entry,
        "unsub_callbacks": [],
        "time_unsub_callbacks": []
    }

    hass.data[DOMAIN][entry.entry_id] = entry_data

    _register_time_triggers(hass, entry)
    _register_time_entity_change_listener(hass, entry)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: VillaCoverConfigEntry) -> bool:
    """Unload a config entry."""
    entry_data = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)

    if entry_data:
        for unsub in entry_data.get("unsub_callbacks", []):
            unsub()
        for unsub in entry_data.get("time_unsub_callbacks", []):
            unsub()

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


def _get_time_from_entity(hass: HomeAssistant, entity_id: str) -> dt_time | None:
    """Read a time value from an input_datetime entity."""
    state = hass.states.get(entity_id)

    if state is None:
        return None

    # input_datetime with time only usually has attributes hour/minute/second.
    hour = state.attributes.get("hour")
    minute = state.attributes.get("minute")
    second = state.attributes.get("second", 0)

    if hour is not None and minute is not None:
        try:
            return dt_time(int(hour), int(minute), int(second))
        except (TypeError, ValueError):
            return None

    # Fallback: state might be "HH:MM:SS" or "HH:MM".
    try:
        parts = [int(part) for part in state.state.split(":")]
    except ValueError:
        return None

    if len(parts) == 2:
        return dt_time(parts[0], parts[1], 0)

    if len(parts) == 3:
        return dt_time(parts[0], parts[1], parts[2])

    return None


def _register_time_triggers(hass: HomeAssistant, entry: VillaCoverConfigEntry) -> None:
    """Register or re-register daily time triggers."""
    entry_data = hass.data[DOMAIN][entry.entry_id]

    for unsub in entry_data.get("time_unsub_callbacks", []):
        unsub()

    entry_data["time_unsub_callbacks"] = []

    unsub_callbacks: list[Any] = entry_data["time_unsub_callbacks"]

    open_time_entity = entry.options.get(CONF_OPEN_TIME_ENTITY)
    close_time_entity = entry.options.get(CONF_CLOSE_TIME_ENTITY)

    async def handle_open_time(now) -> None:
        _LOGGER.info("Open time reached, applying open mode")
        await _apply_mode(hass, "open")

    async def handle_close_time(now) -> None:
        _LOGGER.info("Close time reached, applying close mode")
        await _apply_mode(hass, "close")

    if open_time_entity:
        open_time = _get_time_from_entity(hass, open_time_entity)
        if open_time is not None:
            _LOGGER.debug("Registering open time trigger at %s", open_time)
            unsub_callbacks.append(
                async_track_time_change(
                    hass,
                    handle_open_time,
                    hour=open_time.hour,
                    minute=open_time.minute,
                    second=open_time.second,
                )
            )

    if close_time_entity:
        close_time = _get_time_from_entity(hass, close_time_entity)
        if close_time is not None:
            _LOGGER.debug("Registering close time trigger at %s", close_time)
            unsub_callbacks.append(
                async_track_time_change(
                    hass,
                    handle_close_time,
                    hour=close_time.hour,
                    minute=close_time.minute,
                    second=close_time.second,
                )
            )


def _register_time_entity_change_listener(
    hass: HomeAssistant,
    entry: VillaCoverConfigEntry,
) -> None:
    """Re-register time triggers when configured time entities change."""
    open_time_entity = entry.options.get(CONF_OPEN_TIME_ENTITY)
    close_time_entity = entry.options.get(CONF_CLOSE_TIME_ENTITY)

    entities = [
        entity_id
        for entity_id in (open_time_entity, close_time_entity)
        if entity_id
    ]

    if not entities:
        return

    async def handle_time_entity_changed(event) -> None:
        _LOGGER.info("Time entity %s changed; re-registering time triggers",
                     event.data.get("entity_id"))
        _register_time_triggers(hass, entry)

    unsub = async_track_state_change_event(
        hass,
        entities,
        handle_time_entity_changed,
    )

    hass.data[DOMAIN][entry.entry_id]["unsub_callbacks"].append(unsub)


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
