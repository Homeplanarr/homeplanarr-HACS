"""One "at home" sensor per child with an every-other-week schedule in Homeplanarr."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HomeplanarrConfigEntry
from .coordinator import HomeplanarrCoordinator
from .sensor import _device


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeplanarrConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    known: set[int] = set()

    # children appear when a schedule is added in Homeplanarr (Calendar -> Plan the week)
    def add_children() -> None:
        new = [
            c
            for c in (coordinator.data or {}).get("children_home") or []
            if isinstance(c, dict) and isinstance(c.get("user_id"), int) and c["user_id"] not in known
        ]
        known.update(c["user_id"] for c in new)
        if new:
            async_add_entities(
                ChildHomeSensor(coordinator, entry.entry_id, c["user_id"], str(c.get("name") or c["user_id"]))
                for c in new
            )

    add_children()
    entry.async_on_unload(coordinator.async_add_listener(add_children))


class ChildHomeSensor(CoordinatorEntity[HomeplanarrCoordinator], BinarySensorEntity):
    """On when the child is here by the schedule today. It only ever says here / not here."""

    _attr_has_entity_name = True
    _attr_translation_key = "child_home"
    _attr_device_class = BinarySensorDeviceClass.PRESENCE

    def __init__(
        self, coordinator: HomeplanarrCoordinator, entry_id: str, user_id: int, name: str
    ) -> None:
        super().__init__(coordinator)
        self._user_id = user_id
        self._attr_unique_id = f"{entry_id}_child_home_{user_id}"
        self._attr_translation_placeholders = {"person": name}
        self._attr_device_info = _device(coordinator, entry_id)

    def _child(self) -> dict[str, Any] | None:
        for c in (self.coordinator.data or {}).get("children_home") or []:
            if isinstance(c, dict) and c.get("user_id") == self._user_id:
                return c
        return None

    @property
    def available(self) -> bool:
        # a schedule that was removed (or a child who left) shows unavailable
        return super().available and self._child() is not None

    @property
    def is_on(self) -> bool | None:
        child = self._child()
        return bool(child.get("home")) if child else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        child = self._child()
        return {"next_handover": child.get("next_handover")} if child else None
