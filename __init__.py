"""__init__"""
from __future__ import annotations

import asyncio
import logging
from datetime import time, datetime, timedelta
from typing import Any

from voluptuous import In, Required, Schema
import yaml

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation
from homeassistant.helpers.event import async_track_point_in_time, async_track_state_change_event
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt

from .const import (
    CONF_CLOSE_TIME_ENTITY,
    CONF_COVERS_YAML,
    CONF_OPEN_TIME_ENTITY,
    CONF_WEATHER_ENTITY,
    CONF_WORKDAY_ENTITY,
    DOMAIN,
    SERVICE_CLOSE_ALL,
    SERVICE_OPEN_ALL,
    SERVICE_BUTTON_EVENT,
    ATTR_COVER_ENTITY,
    ATTR_DIRECTION,
    ATTR_EVENT_TYPE,
    BUTTON_EVENT_BTN_UP,
    BUTTON_EVENT_BTN_DOWN,
    BUTTON_EVENT_SINGLE_PUSH,
    BUTTON_EVENT_DOUBLE_PUSH,
    BUTTON_EVENT_TRIPLE_PUSH,
    BUTTON_EVENT_LONG_PUSH,
    DIRECTION_UP,
    DIRECTION_DOWN,
    POSITION_TOLERANCE,
    COVER_DELAY_SECONDS
)
from .sun_protection import SunProtectionController

_LOGGER = logging.getLogger(__name__)


type VillaCoverConfigEntry = ConfigEntry[dict[str, Any]]


async def async_setup(hass: HomeAssistant, _: ConfigType) -> bool:
    """Set up Villa Cover Automation and register services."""

    async def handle_open_all(_: ServiceCall) -> None:
        await _apply_mode(hass, "open")

    async def handle_close_all(_: ServiceCall) -> None:
        await _apply_mode(hass, "close")

    async def handle_button_event(call: ServiceCall) -> None:
        await _handle_button_event_from_service(
            hass=hass,
            cover_entity=call.data[ATTR_COVER_ENTITY],
            direction=call.data[ATTR_DIRECTION],
            event_type=call.data[ATTR_EVENT_TYPE],
        )

    hass.services.async_register(DOMAIN, SERVICE_OPEN_ALL, handle_open_all)
    hass.services.async_register(DOMAIN, SERVICE_CLOSE_ALL, handle_close_all)
    hass.services.async_register(DOMAIN, SERVICE_BUTTON_EVENT, handle_button_event, schema=Schema({
        Required(ATTR_COVER_ENTITY): config_validation.entity_id,
        Required(ATTR_DIRECTION): In([DIRECTION_UP, DIRECTION_DOWN]),
        Required(ATTR_EVENT_TYPE): In([
            BUTTON_EVENT_BTN_DOWN,
            BUTTON_EVENT_BTN_UP,
            BUTTON_EVENT_SINGLE_PUSH,
            BUTTON_EVENT_DOUBLE_PUSH,
            BUTTON_EVENT_LONG_PUSH
        ])
    }))

    return True


async def async_setup_entry(hass: HomeAssistant, entry: VillaCoverConfigEntry) -> bool:
    """Set up a config entry."""
    hass.data.setdefault(DOMAIN, {})

    entry_data: dict[str, Any] = {
        "entry": entry,
        "unsub_callbacks": [],
        "time_unsub_callbacks": [],
        "button_hold_active": {},
    }

    hass.data[DOMAIN][entry.entry_id] = entry_data

    _register_time_triggers(hass, entry)
    _register_time_entity_change_listener(hass, entry)
    _register_button_listeners(hass, entry)

    sun_protection = SunProtectionController(
        hass,
        entry,
        _parse_covers(entry.options.get(CONF_COVERS_YAML, "")),
    )
    entry_data["sun_protection"] = sun_protection
    entry_data["unsub_callbacks"].extend(await sun_protection.async_setup())

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: VillaCoverConfigEntry) -> bool:
    """Unload a config entry."""
    entry_data = hass.data[DOMAIN].pop(entry.entry_id, None)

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


async def _apply_mode_for_entry(
    hass: HomeAssistant,
    entry: VillaCoverConfigEntry,
    mode: str
) -> None:
    covers = _parse_covers(entry.options.get(CONF_COVERS_YAML, ""))
    is_workday = _is_workday(hass, entry)
    moved_any = False

    for cover in covers:
        cover_entity = cover.get("cover_entity")
        if not cover_entity:
            _LOGGER.warning("Skipping cover without cover_entity: %s", cover)
            continue

        if mode == "close" and _is_close_prevented(hass, cover):
            _LOGGER.debug(
                "Skipping %s for mode %s because prevent_close_sensor is on",
                cover_entity, mode
            )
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

        if moved_any:
            await asyncio.sleep(COVER_DELAY_SECONDS)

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
        moved_any = True


async def _apply_mode(hass: HomeAssistant, mode: str) -> None:
    """Apply open or close mode to all configured covers."""
    entries: dict[str, Any] = hass.data[DOMAIN]

    if not entries:
        _LOGGER.warning("No %s config entries found", DOMAIN)
        return

    for entry_data in entries.values():
        entry: VillaCoverConfigEntry = entry_data["entry"]
        await _apply_mode_for_entry(hass, entry, mode)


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


def _get_time_from_entity(hass: HomeAssistant, entity_id: str) -> time | None:
    """Read a time value from an input_datetime entity."""
    state = hass.states.get(entity_id)

    if state is None:
        return None

    # input_datetime with time only usually has attributes hour/minute/second.
    hour = state.attributes.get("hour")
    minute = state.attributes.get("minute")
    second = state.attributes.get("second", 0)
    try:
        return time(int(hour), int(minute), int(second))
    except (TypeError, ValueError):
        return None


def _register_time_triggers(hass: HomeAssistant, entry: VillaCoverConfigEntry) -> None:
    """Register or re-register daily time triggers."""
    entry_data = hass.data[DOMAIN][entry.entry_id]

    for unsub in entry_data.get("time_unsub_callbacks", []):
        unsub()

    entry_data["time_unsub_callbacks"] = []

    open_callback = _register_time_trigger_callback(hass, entry, CONF_OPEN_TIME_ENTITY, "open")
    if open_callback is not None:
        entry_data["time_unsub_callbacks"].append(open_callback)

    close_callback = _register_time_trigger_callback(hass, entry, CONF_CLOSE_TIME_ENTITY, "close")
    if close_callback is not None:
        entry_data["time_unsub_callbacks"].append(close_callback)


def _register_time_trigger_callback(
    hass: HomeAssistant,
    entry: VillaCoverConfigEntry,
    option: str,
    mode: str
) -> None:
    """Make a handler for option and mode if applicable."""
    time_entity = entry.options.get(option)
    if not time_entity:
        return

    trigger_time = _get_time_from_entity(hass, time_entity)
    if trigger_time is None:
        return

    next_trigger_time = _next_datetime_for_time(trigger_time)
    async def handle_trigger_time(_) -> None:
        _LOGGER.info("Time reached for %s of %s at %s", mode, entry.title, next_trigger_time)
        await _apply_mode_for_entry(hass, entry, mode)
        _register_time_triggers(hass, entry)

    _LOGGER.debug("Registering %s time trigger for %s at %s", mode, entry.title, next_trigger_time)
    return async_track_point_in_time(hass, handle_trigger_time, next_trigger_time)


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


def _register_button_listeners(hass: HomeAssistant, entry: VillaCoverConfigEntry) -> None:
    """Register optional button event listeners for configured covers."""
    entry_data = hass.data[DOMAIN][entry.entry_id]
    covers = _parse_covers(entry.options.get(CONF_COVERS_YAML, ""))

    for cover in covers:
        cover_entity = cover.get("cover_entity")
        button_up_entity = cover.get("button_up_entity")
        button_down_entity = cover.get("button_down_entity")

        if not cover_entity:
            continue

        if button_up_entity:
            _LOGGER.info(
                "Registering UP button listener for %s: %s",
                cover_entity,
                button_up_entity,
            )

            async def handle_up_event(
                event: Event,
                cover_config: dict[str, Any] = cover,
            ) -> None:
                await _handle_button_event_from_button(hass, entry, cover_config, DIRECTION_UP,
                                                       event)

            unsub = async_track_state_change_event(
                hass,
                [button_up_entity],
                handle_up_event,
            )
            entry_data["unsub_callbacks"].append(unsub)

        if button_down_entity:
            _LOGGER.info(
                "Registering DOWN button listener for %s: %s",
                cover_entity,
                button_down_entity,
            )

            async def handle_down_event(
                event: Event,
                cover_config: dict[str, Any] = cover,
            ) -> None:
                await _handle_button_event_from_button(hass, entry, cover_config, DIRECTION_DOWN,
                                                       event)

            unsub = async_track_state_change_event(
                hass,
                [button_down_entity],
                handle_down_event,
            )
            entry_data["unsub_callbacks"].append(unsub)


async def _handle_button_event_from_service(
    hass: HomeAssistant,
    cover_entity: str,
    direction: str,
    event_type: str
) -> None:
    """Handle a button event submitted through the integration service."""
    event_type = event_type.lower().strip()
    direction = direction.lower().strip()

    for entry_data in hass.data.get(DOMAIN, {}).values():
        entry: VillaCoverConfigEntry = entry_data["entry"]
        covers = _parse_covers(entry.options.get(CONF_COVERS_YAML, ""))

        for cover_config in covers:
            if cover_config.get("cover_entity") != cover_entity:
                continue

            await _handle_button_event(
                hass=hass,
                entry=entry,
                cover_config=cover_config,
                direction=direction,
                event_type=event_type,
            )
            return

    _LOGGER.warning(
        "No configured cover found for button event: cover_entity=%s direction=%s event_type=%s",
        cover_entity,
        direction,
        event_type,
    )


async def _handle_button_event_from_button(
    hass: HomeAssistant,
    entry: VillaCoverConfigEntry,
    cover_config: dict[str, Any],
    direction: str,
    event: Event,
) -> None:
    """Handle a Shelly button event entity state change."""
    old_state = event.data.get("old_state")
    new_state = event.data.get("new_state")

    if new_state is None:
        return

    cover_entity = cover_config.get("cover_entity")
    new_event_type = str(new_state.attributes.get("event_type", "")).lower().strip()

    # Ignore restored/initial state when HA or the integration starts.
    if old_state is None:
        _LOGGER.debug(
            "Ignoring initial/restored button state for %s direction=%s event_type=%s",
            cover_entity, direction, new_event_type,
        )
        return

    old_event_type = str(old_state.attributes.get("event_type", "")).lower().strip()

    _LOGGER.debug(
        "Button event for %s direction=%s old_event_type=%s, new_event_type=%s",
        cover_entity, direction, old_event_type, new_event_type
    )

    if old_event_type in ("unknown", "unavailable") or new_event_type in ("unknown", "unavailable"):
        return

    await _handle_button_event(
        hass=hass,
        entry=entry,
        cover_config=cover_config,
        direction=direction,
        event_type=new_event_type,
    )


async def _handle_button_event(
    hass: HomeAssistant,
    entry: VillaCoverConfigEntry,
    cover_config: dict[str, Any],
    direction: str,
    event_type: str
) -> None:
    """Handle a normalized button event for a cover."""
    cover_entity = cover_config.get("cover_entity")
    if not cover_entity:
        return

    _LOGGER.debug(
        "Button event for %s direction=%s event_type=%s",
        cover_entity,
        direction,
        event_type,
    )

    if event_type == BUTTON_EVENT_BTN_DOWN:
        # Start of every sequence. Ignore.
        return

    entry_data = hass.data[DOMAIN][entry.entry_id]
    hold_active: dict[str, bool] = entry_data["button_hold_active"]

    if event_type == BUTTON_EVENT_BTN_UP:
        if hold_active.get(cover_entity, False):
            _LOGGER.debug("Stopping %s after long push release", cover_entity)
            hold_active[cover_entity] = False
            await _cover_stop(hass, cover_entity)
        return

    if event_type == BUTTON_EVENT_SINGLE_PUSH:
        hold_active[cover_entity] = False
        await _handle_single_push(hass, entry, cover_config, direction)
        return

    if event_type == BUTTON_EVENT_DOUBLE_PUSH:
        hold_active[cover_entity] = False
        await _handle_double_push(hass, cover_config, direction)
        return

    if event_type == BUTTON_EVENT_TRIPLE_PUSH:
        hold_active[cover_entity] = False
        await _handle_triple_push(hass, cover_entity, direction)
        return

    if event_type == BUTTON_EVENT_LONG_PUSH:
        hold_active[cover_entity] = True
        await _handle_long_push(hass, cover_entity, direction)
        return

    _LOGGER.debug("Ignoring unsupported button event type: %s", event_type)


async def _handle_single_push(
    hass: HomeAssistant,
    entry: VillaCoverConfigEntry,
    cover_config: dict[str, Any],
    direction: str,
) -> None:
    """Handle single push: stop if moving same direction, otherwise next position."""
    cover_entity = cover_config["cover_entity"]
    cover_state = hass.states.get(cover_entity)

    if cover_state is None:
        _LOGGER.warning("Cover entity %s not found", cover_entity)
        return

    if direction == DIRECTION_UP and cover_state.state == "opening":
        _LOGGER.debug("Single UP while opening: stopping %s", cover_entity)
        await _cover_stop(hass, cover_entity)
        return

    if direction == DIRECTION_DOWN and cover_state.state == "closing":
        _LOGGER.debug("Single DOWN while closing: stopping %s", cover_entity)
        await _cover_stop(hass, cover_entity)
        return

    current_position = _get_current_position(cover_state)
    target_positions = _get_button_target_positions(cover_config, _is_workday(hass, entry))

    target_position = _next_position(
        current_position=current_position,
        direction=direction,
        target_positions=target_positions,
    )

    _LOGGER.info(
        "Single %s for %s: current=%s targets=%s target=%s",
        direction,
        cover_entity,
        current_position,
        target_positions,
        target_position,
    )

    await _cover_set_position(hass, cover_entity, target_position)


async def _handle_double_push(
    hass: HomeAssistant,
    cover_config: dict[str, Any],
    _: str,
) -> None:
    """Handle double push: move to protect position."""
    cover_entity = cover_config["cover_entity"]
    cover_state = hass.states.get(cover_entity)

    if cover_state is None:
        _LOGGER.warning("Cover entity %s not found", cover_entity)
        return

    protect_position = _get_cover_protect_position(cover_config)
    if protect_position == -1:
        return

    _LOGGER.info("Double for %s: target=%s", cover_entity, protect_position)
    await _cover_set_position(hass, cover_entity, protect_position)


async def _handle_triple_push(
    hass: HomeAssistant,
    cover_entity: str,
    direction: str,
) -> None:
    """Handle triple push: move to end position."""
    if direction == DIRECTION_UP:
        _LOGGER.info("Triple UP for %s: opening fully", cover_entity)
        await _cover_open(hass, cover_entity)
    else:
        _LOGGER.info("Triple DOWN for %s: closing fully", cover_entity)
        await _cover_close(hass, cover_entity)


async def _handle_long_push(
    hass: HomeAssistant,
    cover_entity: str,
    direction: str,
) -> None:
    """Handle long push: move until btn_up."""
    if direction == DIRECTION_UP:
        _LOGGER.info("Long UP for %s: opening until release", cover_entity)
        await _cover_open(hass, cover_entity)
    else:
        _LOGGER.info("Long DOWN for %s: closing until release", cover_entity)
        await _cover_close(hass, cover_entity)


async def _cover_set_position(
    hass: HomeAssistant,
    cover_entity: str,
    position: int,
) -> None:
    """Set a cover position."""
    await hass.services.async_call(
        "cover",
        "set_cover_position",
        {
            "entity_id": cover_entity,
            "position": position,
        },
        blocking=False,
    )


async def _cover_open(hass: HomeAssistant, cover_entity: str) -> None:
    """Open a cover."""
    await hass.services.async_call(
        "cover",
        "open_cover",
        {"entity_id": cover_entity},
        blocking=False,
    )


async def _cover_close(hass: HomeAssistant, cover_entity: str) -> None:
    """Close a cover."""
    await hass.services.async_call(
        "cover",
        "close_cover",
        {"entity_id": cover_entity},
        blocking=False,
    )


async def _cover_stop(hass: HomeAssistant, cover_entity: str) -> None:
    """Stop a cover."""
    await hass.services.async_call(
        "cover",
        "stop_cover",
        {"entity_id": cover_entity},
        blocking=False,
    )


def _get_current_position(state) -> int:
    """Read current_position from a cover state."""
    try:
        return int(state.attributes.get("current_position", 0))
    except (TypeError, ValueError):
        return 0


def _get_button_target_positions(
    cover: dict[str, Any],
    is_workday: bool,
) -> list[int]:
    """Return all valid target positions for button stepping."""
    open_key = "open_position_workday" if is_workday else "open_position_weekend"
    close_key = "close_position_workday" if is_workday else "close_position_weekend"

    open_position = _int_position(cover.get(open_key, -1))
    close_position = _int_position(cover.get(close_key, -1))

    candidates = {100, open_position, close_position, 0}

    return sorted(list(filter(lambda p: p != -1, candidates)))


def _get_cover_protect_position(
    cover: dict[str, Any],
) -> int:
    """Return the protect position for this cover."""
    protect_position = _int_position(cover.get("protect_position", -1))
    return protect_position


def _next_position(
    current_position: int,
    direction: str,
    target_positions: list[int],
) -> int:
    """Return next target position in the given direction."""
    if not target_positions:
        return 100 if direction == DIRECTION_UP else 0

    tolerance = POSITION_TOLERANCE

    if direction == DIRECTION_UP:
        for position in target_positions:
            if position > current_position + tolerance:
                return position
        return target_positions[-1]

    for position in reversed(target_positions):
        if position < current_position - tolerance:
            return position
    return target_positions[0]


def _is_close_prevented(
    hass: HomeAssistant,
    cover_config: dict[str, Any]
) -> bool:
    prevent_sensor = str(cover_config.get("prevent_close_sensor", "")).strip()
    return prevent_sensor and hass.states.is_state(prevent_sensor, "on")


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


def _next_datetime_for_time(trigger_time: time) -> datetime:
    """Return the next local datetime for a time-of-day."""
    now = dt.now()
    candidate = now.replace(
        hour=trigger_time.hour,
        minute=trigger_time.minute,
        second=trigger_time.second,
        microsecond=0,
    )

    if candidate <= now:
        candidate += timedelta(days=1)

    return candidate
