"""Schnittstelle zwischen Karte und Integration."""

from __future__ import annotations

import time
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, METRICS
from .hub import Hub
from .store import PERIODS, TIERS


@callback
def get_hub(hass: HomeAssistant) -> Hub | None:
    """Laufende Zentrale oder None."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    return None


@callback
def async_register(hass: HomeAssistant) -> None:
    """Befehle anmelden."""
    for command in (ws_subscribe, ws_history, ws_events, ws_logs, ws_storage, ws_purge, ws_override):
        websocket_api.async_register_command(hass, command)


def _hub(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> Hub | None:
    if (hub := get_hub(hass)) is None:
        connection.send_error(msg["id"], "not_loaded", "Integration ist nicht geladen")
    return hub


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
@callback
def ws_subscribe(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Netzplan jetzt und bei jeder Änderung senden."""
    if (hub := _hub(hass, connection, msg)) is None:
        return

    @callback
    def send() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], hub.snapshot))

    connection.subscriptions[msg["id"]] = hub.listen(send)
    connection.send_result(msg["id"])
    send()


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/history",
        vol.Required("key"): str,
        vol.Optional("minus"): str,
        vol.Required("period"): vol.In(PERIODS),
        vol.Optional("offset", default=0): vol.All(int, vol.Range(max=0)),
    }
)
@websocket_api.async_response
async def ws_history(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Durchsatzverlauf einer Reihe."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    await hub.flush()
    result = await hass.async_add_executor_job(
        hub.store.history, msg["key"], msg["period"], msg["offset"], None, msg.get("minus")
    )
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/events",
        vol.Optional("hours", default=24): vol.All(int, vol.Range(min=1, max=24 * 366)),
        vol.Optional("mac"): str,
    }
)
@websocket_api.async_response
async def ws_events(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Anmeldungen, Abmeldungen und Roaming."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    await hub.flush()
    since = int(time.time()) - msg["hours"] * 3600
    events = await hass.async_add_executor_job(hub.store.events, since, msg.get("mac"))
    connection.send_result(msg["id"], {"since": since, "events": events})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/logs",
        vol.Optional("device"): vol.All(str, vol.Length(max=100)),
        vol.Optional("level", default="all"): vol.In(("all", "warn", "security")),
        vol.Optional("query", default=""): vol.All(str, vol.Length(max=100)),
        vol.Optional("before"): vol.All([int], vol.Length(min=2, max=2)),
        vol.Optional("limit", default=100): vol.All(int, vol.Range(min=1, max=500)),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_logs(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Protokolle der Geräte; sie enthalten Anmeldenamen und Rufnummern, daher nur für Admins."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    await hub.flush()
    before = msg.get("before")
    result = await hass.async_add_executor_job(
        lambda: hub.store.logs(
            device=msg.get("device"),
            level=msg["level"],
            query=msg["query"],
            before=(before[0], before[1]) if before else None,
            limit=msg["limit"],
        )
    )
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/storage"})
@websocket_api.async_response
async def ws_storage(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Speicherbelegung."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    info = await hass.async_add_executor_job(hub.store.info)
    connection.send_result(msg["id"], info | {"options": hub.options, "trimmed": hub.trimmed})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/purge",
        vol.Optional("older_than_days", default=0): vol.All(int, vol.Range(min=0)),
        vol.Optional("node"): str,
        vol.Optional("tiers"): [vol.In([*TIERS, "events", "logs"])],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_purge(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Verlauf löschen."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    days = msg["older_than_days"]
    info = await hub.purge(
        int(time.time()) - days * 86400 if days else None, msg.get("node"), msg.get("tiers")
    )
    connection.send_result(msg["id"], info | {"options": hub.options, "trimmed": hub.trimmed})


_LABEL = vol.All(str, vol.Strip, vol.Length(max=80))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/override",
        vol.Required("node"): vol.All(str, vol.Length(min=1, max=100)),
        vol.Required("changes"): vol.Schema(
            {
                vol.Optional("name"): _LABEL,
                vol.Optional("icon"): _LABEL,
                vol.Optional("parent"): vol.Any(None, str),
                vol.Optional("ports"): {str: _LABEL},
                vol.Optional("labels"): {str: _LABEL},
                vol.Optional("sensors"): {vol.In(METRICS): vol.Any("", cv.entity_id)},
            }
        ),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_override(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Eigene Bezeichnungen speichern."""
    if (hub := _hub(hass, connection, msg)) is None:
        return
    await hub.set_override(msg["node"], msg["changes"])
    connection.send_result(msg["id"])
