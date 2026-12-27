"""Einrichtung über die Oberfläche."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers import selector as sel

from .const import (
    AUTH_PROTOCOLS,
    CONF_AUTH_PROTO,
    CONF_COMMUNITY,
    CONF_DRIVER,
    CONF_FRITZ_ENTRY,
    CONF_INTERVAL,
    CONF_KEEP_1D,
    CONF_KEEP_1H,
    CONF_KEEP_5M,
    CONF_KEEP_EVENTS,
    CONF_KEEP_LOGS,
    CONF_MAX_MB,
    CONF_MONITOR,
    CONF_PRIV_PASSWORD,
    CONF_PRIV_PROTO,
    CONF_ROLE,
    CONF_SFLOW,
    CONF_SYSLOG,
    CONF_VERSION,
    CONF_WEB_PORT,
    DEFAULTS,
    DOMAIN,
    DRIVER_FRITZ,
    DRIVER_SNMP,
    PRIV_PROTOCOLS,
    ROLES,
    SUBENTRY_DEVICE,
)
from .hub import make_driver
from .models import DriverAuthError, DriverError

_LOGGER = logging.getLogger(__name__)
SECRETS = ("password", CONF_PRIV_PASSWORD, CONF_COMMUNITY)

PASSWORD = sel.TextSelector(sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD))
TEXT = sel.TextSelector()


def _select(options: list[str], key: str | None = None) -> sel.SelectSelector:
    config = sel.SelectSelectorConfig(options=options, mode=sel.SelectSelectorMode.DROPDOWN)
    if key:
        config["translation_key"] = key
    return sel.SelectSelector(config)


def _number(low: int, high: int, unit: str) -> vol.All:
    return vol.All(
        sel.NumberSelector(
            sel.NumberSelectorConfig(
                min=low, max=high, mode=sel.NumberSelectorMode.BOX, unit_of_measurement=unit
            )
        ),
        vol.Coerce(int),
    )


PORT = vol.All(
    sel.NumberSelector(
        sel.NumberSelectorConfig(min=0, max=65535, mode=sel.NumberSelectorMode.BOX)
    ),
    vol.Coerce(int),
)

MONITOR_FIELDS = {
    vol.Required(CONF_MONITOR, default=True): sel.BooleanSelector(),
    vol.Optional(CONF_WEB_PORT, default=0): PORT,
}


class NetworkConfigFlow(ConfigFlow, domain=DOMAIN):
    """Grundeinrichtung; Geräte folgen als Untereinträge."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Integration anlegen."""
        if user_input is not None:
            return self.async_create_entry(title="Netzwerk-Dashboard", data={})
        return self.async_show_form(step_id="user")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Optionen."""
        return NetworkOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Geräte werden als Untereinträge verwaltet."""
        return {SUBENTRY_DEVICE: DeviceFlow}


class NetworkOptionsFlow(OptionsFlow):
    """Abfrage und Aufbewahrung."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Optionen bearbeiten."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = DEFAULTS | dict(self.config_entry.options)
        fields = {
            CONF_INTERVAL: _number(10, 600, "s"),
            CONF_KEEP_5M: _number(1, 365, "d"),
            CONF_KEEP_1H: _number(7, 3650, "d"),
            CONF_KEEP_1D: _number(0, 36500, "d"),
            CONF_KEEP_EVENTS: _number(1, 3650, "d"),
            CONF_KEEP_LOGS: _number(0, 3650, "d"),
            CONF_MAX_MB: _number(0, 100000, "MB"),
            CONF_SFLOW: PORT,
            CONF_SYSLOG: PORT,
        }
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {vol.Required(k, default=current[k]): v for k, v in fields.items()}
            ),
        )


class DeviceFlow(ConfigSubentryFlow):
    """Gerät hinzufügen oder ändern."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Art des Zugangs wählen."""
        menu = ["fritz", "snmp", "snmpv3"]
        if self.hass.config_entries.async_entries("fritz"):
            menu.insert(0, "fritz_existing")
        return self.async_show_menu(step_id="user", menu_options=menu)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Bestehendes Gerät ändern."""
        data = self._get_reconfigure_subentry().data
        if data.get(CONF_FRITZ_ENTRY):
            return await self.async_step_fritz_existing()
        if data[CONF_DRIVER] == DRIVER_FRITZ:
            return await self.async_step_fritz()
        if data[CONF_VERSION] == "3":
            return await self.async_step_snmpv3()
        return await self.async_step_snmp()

    @property
    def _existing(self) -> dict[str, Any]:
        if self.source != "reconfigure":
            return {}
        subentry = self._get_reconfigure_subentry()
        return {"name": subentry.title, **subentry.data}

    async def _form(
        self,
        step: str,
        fields: dict[Any, Any],
        fixed: dict[str, Any],
        user_input: dict[str, Any] | None,
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        detail = ""
        existing = self._existing
        if user_input is not None:
            data = {**fixed, **user_input}
            for key in SECRETS:  # leer gelassen = unverändert
                if not data.get(key) and existing.get(key) and (
                    # Ein gespeichertes Passwort geht nie an eine neue Adresse.
                    data.get("host") == existing.get("host")
                ):
                    data[key] = existing[key]
            name = (data.pop("name", None) or "").strip()
            if "host" in data:
                data["host"] = data["host"].strip()
            errors, detail, found = await self._check(data)
            if not errors:
                title = name or found.get("name") or data.get("host") or "Gerät"
                entry = self._get_entry()
                if existing:
                    return self.async_update_and_abort(
                        entry, self._get_reconfigure_subentry(), title=title, data=data
                    )
                return self.async_create_entry(title=title, data=data)
        shown = {**existing, **(user_input or {})}
        schema = self.add_suggested_values_to_schema(
            vol.Schema(fields), {k: v for k, v in shown.items() if k not in SECRETS}
        )
        return self.async_show_form(
            step_id=step,
            data_schema=schema,
            errors=errors,
            description_placeholders={"error": detail},
        )

    async def _check(self, data: dict[str, Any]) -> tuple[dict[str, str], str, dict[str, str]]:
        """Doppelte Einträge ausschließen und Zugang testen."""
        own = self._get_reconfigure_subentry().subentry_id if self._existing else None
        for other in self._get_entry().subentries.values():
            if other.subentry_id == own:
                continue
            same_link = data.get(CONF_FRITZ_ENTRY) and (
                other.data.get(CONF_FRITZ_ENTRY) == data[CONF_FRITZ_ENTRY]
            )
            same_address = data.get("host") and all(
                other.data.get(k) == data.get(k) for k in ("host", "port", CONF_DRIVER)
            )
            if same_link or same_address:
                return {"base": "already_configured"}, "", {}
        driver = None
        try:
            driver = make_driver(self.hass, data)
            if data[CONF_DRIVER] == DRIVER_FRITZ:
                return {}, "", await self.hass.async_add_executor_job(driver.probe)
            return {}, "", await driver.probe()
        except DriverAuthError as err:
            return {"base": err.key}, str(err), {}
        except DriverError as err:
            return {"base": "cannot_connect"}, str(err), {}
        except Exception:
            _LOGGER.exception("Verbindungstest fehlgeschlagen")
            return {"base": "unknown"}, "", {}
        finally:
            if driver is not None:
                if data[CONF_DRIVER] == DRIVER_FRITZ:
                    await self.hass.async_add_executor_job(driver.close)
                else:
                    await driver.close()

    async def async_step_fritz_existing(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Zugang aus FRITZ!Box Tools mitbenutzen."""
        options = [
            sel.SelectOptionDict(value=e.entry_id, label=e.title)
            for e in self.hass.config_entries.async_entries("fritz")
        ]
        fields = {
            vol.Optional("name"): TEXT,
            vol.Required(CONF_FRITZ_ENTRY): sel.SelectSelector(
                sel.SelectSelectorConfig(options=options)
            ),
            vol.Required(CONF_ROLE, default="auto"): _select(ROLES, "role"),
            **MONITOR_FIELDS,
        }
        return await self._form(
            "fritz_existing", fields, {CONF_DRIVER: DRIVER_FRITZ}, user_input
        )

    async def async_step_fritz(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """FRITZ!Box oder FRITZ!Repeater mit eigenen Zugangsdaten."""
        fields = {
            vol.Optional("name"): TEXT,
            vol.Required("host"): TEXT,
            vol.Optional("username"): TEXT,
            vol.Optional("password"): PASSWORD,
            vol.Required("ssl", default=True): sel.BooleanSelector(),
            vol.Optional("port", default=0): PORT,
            vol.Required(CONF_ROLE, default="auto"): _select(ROLES, "role"),
            **MONITOR_FIELDS,
        }
        return await self._form("fritz", fields, {CONF_DRIVER: DRIVER_FRITZ}, user_input)

    async def async_step_snmp(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Switch mit SNMP v1/v2c."""
        fields = {
            vol.Optional("name"): TEXT,
            vol.Required("host"): TEXT,
            vol.Optional(CONF_COMMUNITY): PASSWORD,
            vol.Required(CONF_VERSION, default="2c"): _select(["2c", "1"]),
            vol.Required("port", default=161): PORT,
            vol.Required(CONF_ROLE, default="auto"): _select(ROLES, "role"),
        }
        if user_input is not None and not user_input.get(CONF_COMMUNITY) and not self._existing:
            user_input = {**user_input, CONF_COMMUNITY: "public"}
        return await self._form("snmp", fields, {CONF_DRIVER: DRIVER_SNMP}, user_input)

    async def async_step_snmpv3(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Switch mit SNMPv3 (Benutzername und Passwort)."""
        fields = {
            vol.Optional("name"): TEXT,
            vol.Required("host"): TEXT,
            vol.Required("username"): TEXT,
            vol.Optional("password"): PASSWORD,
            vol.Required(CONF_AUTH_PROTO, default="SHA"): _select(AUTH_PROTOCOLS),
            vol.Optional(CONF_PRIV_PASSWORD): PASSWORD,
            vol.Required(CONF_PRIV_PROTO, default="aes"): _select(PRIV_PROTOCOLS, "priv"),
            vol.Required("port", default=161): PORT,
            vol.Required(CONF_ROLE, default="auto"): _select(ROLES, "role"),
        }
        return await self._form(
            "snmpv3", fields, {CONF_DRIVER: DRIVER_SNMP, CONF_VERSION: "3"}, user_input
        )
