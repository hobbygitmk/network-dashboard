"""Netzwerk-Dashboard: Router, Repeater und Switches in einer Karte."""

from __future__ import annotations

from pathlib import Path

import voluptuous as vol

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from . import websocket
from .const import CARD_URL, DOMAIN, VERSION
from .hub import Hub

type NetworkConfigEntry = ConfigEntry[Hub]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PURGE_SCHEMA = vol.Schema(
    {vol.Optional("older_than_days", default=0): vol.All(vol.Coerce(int), vol.Range(min=0))}
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Karte ausliefern, Schnittstelle und Dienst anmelden."""
    path = Path(__file__).parent / "frontend" / "network-dashboard-card.js"
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(path), False)])
    add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")
    websocket.async_register(hass)

    async def purge(call: ServiceCall) -> None:
        hub = websocket.get_hub(hass)
        if hub is None:
            raise ServiceValidationError("Netzwerk-Dashboard ist nicht eingerichtet")
        days = call.data["older_than_days"]
        before = int(dt_util.utcnow().timestamp()) - days * 86400 if days else None
        await hub.purge(before, None, None)

    async_register_admin_service(hass, DOMAIN, "purge_history", purge, PURGE_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NetworkConfigEntry) -> bool:
    """Integration starten."""
    hub = Hub(hass, entry)
    await hub.start()
    entry.runtime_data = hub
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: NetworkConfigEntry) -> None:
    """Nach geänderten Geräten oder Optionen neu laden."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: NetworkConfigEntry) -> bool:
    """Integration anhalten."""
    await entry.runtime_data.stop()
    return True
