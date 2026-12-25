"""Homeplanarr: send Home Assistant's meters and sensors to your household, and
show the household's figures in Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_API_KEY, CONF_URL, Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import HomeplanarrApi, HomeplanarrError
from .const import CONF_MEMBERS, CONF_SHOPPING_LIST, DOMAIN, SERVICE_COMPLETE_CHORE
from .coordinator import HomeplanarrCoordinator, ShoppingCoordinator
from .pusher import Pusher
from .shopping_mirror import ShoppingMirror, store_for

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.TODO]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ATTR_CHORE = "chore"
ATTR_MEMBER = "member"
ATTR_COMMENT = "comment"
ATTR_CONFIG_ENTRY = "config_entry_id"

COMPLETE_CHORE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CHORE): cv.string,
        vol.Optional(ATTR_MEMBER): cv.string,
        vol.Optional(ATTR_COMMENT): cv.string,
        vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
    }
)


@dataclass
class HomeplanarrData:
    api: HomeplanarrApi
    coordinator: HomeplanarrCoordinator
    shopping: ShoppingCoordinator
    pusher: Pusher
    mirror: ShoppingMirror | None = None


type HomeplanarrConfigEntry = ConfigEntry[HomeplanarrData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def complete_chore(call: ServiceCall) -> ServiceResponse:
        entries = [
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.state is ConfigEntryState.LOADED
            and (ATTR_CONFIG_ENTRY not in call.data or e.entry_id == call.data[ATTR_CONFIG_ENTRY])
        ]
        if not entries:
            raise ServiceValidationError("Homeplanarr is not set up")
        entry: HomeplanarrConfigEntry = entries[0]
        member = call.data.get(ATTR_MEMBER) or await _caller(hass, entry, call)
        if not member:
            raise ServiceValidationError("Name the member who did the chore")
        try:
            result = await entry.runtime_data.api.chore_event(
                call.data[ATTR_CHORE],
                member,
                call.data.get(ATTR_COMMENT) or "via Home Assistant",
            )
        except HomeplanarrError as err:
            raise HomeAssistantError(f"Homeplanarr: {err}") from err
        await entry.runtime_data.coordinator.async_request_refresh()
        return result if isinstance(result, dict) else None

    hass.services.async_register(
        DOMAIN,
        SERVICE_COMPLETE_CHORE,
        complete_chore,
        schema=COMPLETE_CHORE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


async def _caller(
    hass: HomeAssistant, entry: HomeplanarrConfigEntry, call: ServiceCall
) -> str | None:
    """The member for the HA user who called the action: the one paired under
    Configure, else the HA user's own name."""
    if not (user_id := call.context.user_id):
        return None
    if member := (entry.options.get(CONF_MEMBERS) or {}).get(user_id):
        return str(member)
    user = await hass.auth.async_get_user(user_id)
    return user.name if user else None


async def async_setup_entry(hass: HomeAssistant, entry: HomeplanarrConfigEntry) -> bool:
    api = HomeplanarrApi(
        async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_API_KEY]
    )
    coordinator = HomeplanarrCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    shopping = ShoppingCoordinator(hass, entry, api)
    await shopping.async_config_entry_first_refresh()
    pusher = Pusher(hass, entry, api)
    await pusher.async_start()
    entry.runtime_data = HomeplanarrData(api, coordinator, shopping, pusher)
    entry.async_on_unload(pusher.async_stop)
    entry.async_on_unload(entry.add_update_listener(_reload_on_change))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if target := entry.options.get(CONF_SHOPPING_LIST):
        mirror = ShoppingMirror(hass, entry.entry_id, api, target)
        entry.runtime_data.mirror = mirror
        entry.async_on_unload(mirror.async_stop)
        await mirror.async_start()
    return True


async def _reload_on_change(hass: HomeAssistant, entry: HomeplanarrConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HomeplanarrConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: HomeplanarrConfigEntry) -> None:
    await store_for(hass, entry.entry_id).async_remove()
