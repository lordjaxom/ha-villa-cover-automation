"""Sun-position based protection for configured covers."""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, State
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store

from .const import (
    CONF_SUN_ELEVATION_THRESHOLD,
    CONF_SUN_ENTITY,
    CONF_SUN_PROTECTION_ENTITY,
    DEFAULT_SUN_ELEVATION_THRESHOLD,
    DEFAULT_SUN_ENTITY,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

_STORAGE_VERSION = 1


def inside_sun_perimeter(
    azimuth: float,
    orientation: float,
    perimeter_left: float,
    perimeter_right: float,
) -> bool:
    """Return whether azimuth is inside a window, including north wraparound."""
    offset = (azimuth - orientation + 180) % 360 - 180
    return -perimeter_left < offset < perimeter_right


class SunProtectionController:
    """Apply and restore sun protection for one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        covers: list[dict[str, Any]],
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._covers = covers
        self._lock = asyncio.Lock()
        self._original_positions: dict[str, int] = {}
        self._store = Store(
            hass,
            _STORAGE_VERSION,
            f"{DOMAIN}.{entry.entry_id}.sun_protection",
        )

    async def async_setup(self) -> list[Any]:
        """Restore saved controller state and register entity listeners."""
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            positions = stored.get("original_positions", {})
            if isinstance(positions, dict):
                self._original_positions = {
                    str(entity_id): position
                    for entity_id, raw_position in positions.items()
                    if (position := _position(raw_position)) >= 0
                }

        entities = [self._sun_entity]
        if self._protection_entity:
            entities.append(self._protection_entity)

        unsub = async_track_state_change_event(
            self._hass,
            entities,
            self._async_entity_changed,
        )

        # Reconcile immediately, just as the former rule did when it was loaded.
        await self.async_update()
        return [unsub]

    async def _async_entity_changed(self, event: Event) -> None:
        """Recalculate when the switch or sun attributes change."""
        new_state = event.data.get("new_state")
        if new_state is None:
            return

        await self.async_update()

    async def async_update(self) -> None:
        """Apply protection to hit covers and restore covers no longer hit."""
        async with self._lock:
            protection_state = self._protection_state
            if protection_state is None:
                _LOGGER.debug(
                    "Sun protection control %s is unavailable",
                    self._protection_entity,
                )
                return
            if not protection_state:
                await self._async_restore_all()
                return

            sun_state = self._hass.states.get(self._sun_entity)
            sun_position = _get_sun_position(sun_state)
            if sun_position is None:
                _LOGGER.warning(
                    "Cannot calculate sun protection: %s has no valid azimuth/elevation",
                    self._sun_entity,
                )
                return

            azimuth, elevation = sun_position
            elevation_threshold = _float_value(
                self._entry.options.get(
                    CONF_SUN_ELEVATION_THRESHOLD,
                    DEFAULT_SUN_ELEVATION_THRESHOLD,
                ),
                DEFAULT_SUN_ELEVATION_THRESHOLD,
            )
            _LOGGER.debug(
                "Calculating sun protection: azimuth=%.1f elevation=%.1f",
                azimuth, elevation,
            )

            configured_entities: set[str] = set()
            for cover in self._covers:
                config = _sun_config(cover)
                if config is None:
                    continue

                cover_entity, orientation, target, left, right = config
                configured_entities.add(cover_entity)
                is_hit = elevation > elevation_threshold and inside_sun_perimeter(
                    azimuth,
                    orientation,
                    left,
                    right,
                )

                _LOGGER.debug(
                    "Cover %s is %s",
                    cover_entity, "hit" if is_hit else "not hit"
                )

                if is_hit:
                    await self._async_protect_cover(cover_entity, target)
                else:
                    await self._async_restore_cover(cover_entity)

            # Restore state left behind if a protected cover was removed from YAML.
            for cover_entity in set(self._original_positions) - configured_entities:
                await self._async_restore_cover(cover_entity)

    async def _async_protect_cover(self, cover_entity: str, target: int) -> None:
        """Save the current position and lower a cover to its protect position."""
        cover_state = self._hass.states.get(cover_entity)
        current_position = _current_position(cover_state)
        if current_position is None:
            _LOGGER.warning(
                "Cannot protect %s: current_position is unavailable",
                cover_entity,
            )
            return

        # Home Assistant uses 100=open, the inverse of the former OpenHAB items.
        if current_position <= target:
            return

        _LOGGER.info(
            "Sun hits %s: saving position %s and moving to %s",
            cover_entity,
            current_position,
            target,
        )
        if cover_entity not in self._original_positions:
            self._original_positions[cover_entity] = current_position
            await self._async_save()
        await self._set_position(cover_entity, target)

    async def _async_restore_cover(self, cover_entity: str) -> None:
        """Restore one cover if protection previously moved it."""
        original_position = self._original_positions.get(cover_entity)
        if original_position is None:
            return

        cover_state = self._hass.states.get(cover_entity)
        if cover_state is None or cover_state.state in ("unknown", "unavailable"):
            _LOGGER.warning(
                "Cannot restore %s while it is unavailable; will retry",
                cover_entity,
            )
            return

        _LOGGER.info(
            "Sun no longer hits %s: restoring position %s",
            cover_entity,
            original_position,
        )
        self._original_positions.pop(cover_entity)
        await self._async_save()
        await self._set_position(cover_entity, original_position)

    async def _async_restore_all(self) -> None:
        """Restore all covers moved by sun protection."""
        for cover_entity in list(self._original_positions):
            await self._async_restore_cover(cover_entity)

    async def _async_save(self) -> None:
        """Persist original positions across integration and HA restarts."""
        await self._store.async_save(
            {"original_positions": self._original_positions.copy()}
        )

    async def _set_position(self, cover_entity: str, position: int) -> None:
        """Move a cover to a position."""
        await self._hass.services.async_call(
            "cover",
            "set_cover_position",
            {"entity_id": cover_entity, "position": position},
            blocking=False,
        )

    @property
    def _sun_entity(self) -> str:
        return str(
            self._entry.options.get(CONF_SUN_ENTITY, DEFAULT_SUN_ENTITY)
            or DEFAULT_SUN_ENTITY
        )

    @property
    def _protection_entity(self) -> str:
        return str(self._entry.options.get(CONF_SUN_PROTECTION_ENTITY, "")).strip()

    @property
    def _protection_state(self) -> bool | None:
        """Return the control state, preserving saved data while it is unavailable."""
        if not self._protection_entity:
            return False

        state = self._hass.states.get(self._protection_entity)
        if state is None or state.state in ("unknown", "unavailable"):
            return None
        return state.state == "on"


def _sun_config(
    cover: dict[str, Any],
) -> tuple[str, float, int, float, float] | None:
    """Return normalized sun config when protection is enabled for a cover."""
    if cover.get("sun_protect_enabled") is not True:
        return None

    cover_entity = str(cover.get("cover_entity", "")).strip()
    if not cover_entity:
        return None

    orientation = _optional_float(cover.get("orientation"))
    left = _optional_float(cover.get("sun_perimeter_left"))
    right = _optional_float(cover.get("sun_perimeter_right"))
    target = _position(cover.get("protect_position", -1))
    if (
        orientation is None
        or left is None
        or right is None
        or target < 0
        or not 0 <= orientation < 360
        or not 0 <= left <= 180
        or not 0 <= right <= 180
    ):
        _LOGGER.warning("Invalid sun protection config for %s", cover_entity)
        return None

    return cover_entity, orientation, target, left, right


def _get_sun_position(state: State | None) -> tuple[float, float] | None:
    """Read azimuth and elevation from a sun entity state."""
    if state is None or state.state in ("unknown", "unavailable"):
        return None

    azimuth = _optional_float(state.attributes.get("azimuth"))
    elevation = _optional_float(state.attributes.get("elevation"))
    if azimuth is None or elevation is None:
        return None
    return azimuth, elevation


def _current_position(state: State | None) -> int | None:
    """Read a valid current position from a cover state."""
    if state is None or state.state in ("unknown", "unavailable"):
        return None
    position = _position(state.attributes.get("current_position"))
    return position if position >= 0 else None


def _position(value: Any) -> int:
    """Normalize a cover position, returning -1 for invalid values."""
    try:
        position = int(value)
    except (TypeError, ValueError):
        return -1
    return position if 0 <= position <= 100 else -1


def _optional_float(value: Any) -> float | None:
    """Convert a value to float, returning None if it is invalid."""
    try:
        converted = float(value)
    except (TypeError, ValueError):
        return None
    return converted if math.isfinite(converted) else None


def _float_value(value: Any, default: float) -> float:
    """Convert a value to float with a fallback."""
    converted = _optional_float(value)
    return default if converted is None else converted
