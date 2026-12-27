"""Fragt alle Geräte ab und hält den aktuellen Netzplan bereit."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
import logging
import socket
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store as JsonStore
from homeassistant.util import dt as dt_util

from . import stats, topology
from .const import (
    CONF_DRIVER,
    CONF_FRITZ_ENTRY,
    CONF_INTERVAL,
    CONF_KEEP_1D,
    CONF_KEEP_1H,
    CONF_KEEP_5M,
    CONF_KEEP_EVENTS,
    CONF_KEEP_LOGS,
    CONF_MAX_MB,
    CONF_ROLE,
    CONF_SFLOW,
    CONF_SYSLOG,
    DB_FILE,
    DEFAULTS,
    DOMAIN,
    DRIVER_FRITZ,
    SUBENTRY_DEVICE,
)
from .fritz import FritzDriver
from .logs import LogBook, SyslogReceiver, parse_fritz
from .models import DeviceData, DriverAuthError, DriverError, norm_mac
from .sflow import Collector
from .snmp import SnmpDriver
from .store import Store
from .traffic import Meter, Tracker

_LOGGER = logging.getLogger(__name__)

FLUSH = 300
MAINTAIN = 3600
FAILURES_OFFLINE = 3
AUTH_PAUSE = 900  # nach abgelehnter Anmeldung, sonst sperrt das Gerät den Zugang


def resolve_config(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Zugangsdaten; bei Bedarf aus der FRITZ!Box-Tools-Integration."""
    if not (entry_id := data.get(CONF_FRITZ_ENTRY)):
        return data
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        raise DriverError("Der verknüpfte Eintrag in FRITZ!Box Tools fehlt")
    return data | {
        k: entry.data[k] for k in ("host", "port", "username", "password", "ssl") if k in entry.data
    }


def _resolve(hosts: list[tuple[str, str]]) -> dict[str, str]:
    """IPv4-Adresse -> Gerät aus (Adresse, Gerät); blockiert. Bei Gleichstand gilt der erste."""
    result: dict[str, str] = {}
    for host, device in hosts:
        try:
            for item in socket.getaddrinfo(host, None, socket.AF_INET):
                result.setdefault(str(item[4][0]), device)
        except OSError:
            _LOGGER.warning(
                "Adresse von %s ist nicht auflösbar, sFlow und Syslog von dort werden ignoriert", host
            )
    return result


def make_driver(hass: HomeAssistant, data: dict[str, Any]) -> FritzDriver | SnmpDriver:
    """Passenden Treiber erzeugen."""
    if data[CONF_DRIVER] == DRIVER_FRITZ:
        return FritzDriver(resolve_config(hass, data))
    return SnmpDriver(hass.async_add_executor_job, data)


class Device:
    """Ein eingerichtetes Gerät mit Treiber und letztem Ergebnis."""

    def __init__(self, hass: HomeAssistant, subentry: ConfigSubentry) -> None:
        self.hass = hass
        self.id = subentry.subentry_id
        self.name = subentry.title
        self.config = dict(subentry.data)
        self.driver: FritzDriver | SnmpDriver | None = None
        self.data: DeviceData | None = None
        self.error: str | None = None
        self.error_kind: str | None = None
        self.failures = 0
        self.last_ok: float | None = None
        self.paused_until = 0.0
        self.task: asyncio.Task[None] | None = None

    @property
    def host(self) -> str:
        """Adresse des Geräts."""
        try:
            return resolve_config(self.hass, self.config).get("host", "")
        except DriverError:
            return ""

    @property
    def online(self) -> bool:
        """Erreichbar?"""
        return self.data is not None and self.failures < FAILURES_OFFLINE

    async def poll(self) -> None:
        """Einmal abfragen; Fehler werden vermerkt, nicht geworfen."""
        if time.time() < self.paused_until:
            return
        try:
            if self.driver is None:
                self.driver = make_driver(self.hass, self.config)
            if isinstance(self.driver, FritzDriver):
                self.data = await self.hass.async_add_executor_job(self.driver.poll)
            else:
                self.data = await self.driver.poll()
        except DriverAuthError as err:
            self.failures = FAILURES_OFFLINE
            self.error, self.error_kind = str(err), "auth"
            self.paused_until = time.time() + AUTH_PAUSE
        except DriverError as err:
            self.failures += 1
            self.error, self.error_kind = str(err), "connect"
        except Exception as err:  # noqa: BLE001 - ein Gerät darf die anderen nicht stören
            _LOGGER.exception("Abfrage von %s fehlgeschlagen", self.name)
            self.failures += 1
            self.error, self.error_kind = type(err).__name__, "internal"
        else:
            self.failures = 0
            self.error = self.error_kind = None
            self.last_ok = time.time()

    async def close(self) -> None:
        """Abfrage beenden und Verbindung schließen."""
        if self.task and not self.task.done():
            if isinstance(self.driver, SnmpDriver):
                self.task.cancel()
            await asyncio.wait([self.task], timeout=20)
        if isinstance(self.driver, FritzDriver):
            await self.hass.async_add_executor_job(self.driver.close)
        elif self.driver is not None:
            await self.driver.close()


class Hub:
    """Zentrale der Integration."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.options = DEFAULTS | dict(entry.options)
        self.devices = {
            s.subentry_id: Device(hass, s)
            for s in entry.subentries.values()
            if s.subentry_type == SUBENTRY_DEVICE
        }
        self.store = Store(hass.config.path(DB_FILE), dt_util.get_default_time_zone())
        self.meter = Meter()
        self.tracker = Tracker({})
        self.snapshot: dict[str, Any] = {"ts": 0, "nodes": [], "root": None}
        self.trimmed = False
        self._used: dict[str, float] = {}
        self._stat_at: dict[str, float] = {}
        self.sflow: Collector | None = Collector() if self.options[CONF_SFLOW] else None
        self.book: LogBook | None = LogBook({}) if self.options[CONF_KEEP_LOGS] else None
        self.syslog: SyslogReceiver | None = (
            SyslogReceiver(self._syslog) if self.book and self.options[CONF_SYSLOG] else None
        )
        for device in self.devices.values():
            device.config["logs"] = self.book is not None
        self._json: JsonStore[dict[str, Any]] = JsonStore(hass, 1, f"{DOMAIN}.overrides")
        self.overrides: dict[str, dict[str, Any]] = {}
        self._listeners: set[Callable[[], None]] = set()
        self._unsub: list[Callable[[], None]] = []
        self._cycle: asyncio.Lock = asyncio.Lock()
        self._flush_lock = asyncio.Lock()
        self._last_flush = time.time()
        self._last_maintain = 0.0

    # ------------------------------------------------------------ Lebenslauf

    async def start(self) -> None:
        """Speicher öffnen und Abfragen starten."""
        await self.hass.async_add_executor_job(self.store.open)
        self.tracker = Tracker(await self.hass.async_add_executor_job(self.store.clients))
        self.overrides = await self._json.async_load() or {}
        if self.book:
            self.book.marks = await self.hass.async_add_executor_job(self.store.log_marks)
        if self.sflow or self.syslog:
            # Beides senden nur Switches, deshalb gehen sie bei gleicher Adresse vor.
            devices = sorted(self.devices.values(), key=lambda d: d.config[CONF_DRIVER] == DRIVER_FRITZ)
            known = await self.hass.async_add_executor_job(
                _resolve, [(d.host, d.id) for d in devices if d.host]
            )
            if self.sflow:
                self.sflow.allowed = set(known)
                await self.sflow.start(int(self.options[CONF_SFLOW]))
            if self.syslog:
                self.syslog.allowed = known
                await self.syslog.start(int(self.options[CONF_SYSLOG]))
        self._unsub.append(
            async_track_time_interval(
                self.hass, self._tick, timedelta(seconds=self.options[CONF_INTERVAL])
            )
        )
        self.entry.async_create_background_task(self.hass, self._tick(None), f"{DOMAIN} first poll")

    async def stop(self) -> None:
        """Alles speichern und schließen."""
        while self._unsub:
            self._unsub.pop()()
        if self.sflow:
            self.sflow.stop()
        if self.syslog:
            self.syslog.stop()
        await asyncio.gather(*(d.close() for d in self.devices.values()))
        async with self._cycle:
            pass
        try:
            await self.flush()
        finally:
            await self.hass.async_add_executor_job(self.store.close)

    @callback
    def _syslog(self, device: str, severity: int, group: str, text: str) -> None:
        if self.book:
            self.book.message(device, time.time(), text, group, severity)

    async def _tick(self, _now: Any) -> None:
        if self._cycle.locked():
            return
        async with self._cycle:
            for device in self.devices.values():
                # Läuft die vorige Abfrage noch, wird sie nicht doppelt gestartet.
                if device.task is None or device.task.done():
                    device.task = self.hass.async_create_background_task(
                        device.poll(), f"{DOMAIN} poll {device.name}"
                    )
            tasks = [d.task for d in self.devices.values() if d.task]
            if tasks:
                await asyncio.wait(tasks, timeout=max(5, self.options[CONF_INTERVAL] - 3))
            self.compose()
            now = time.time()
            try:
                if now - self._last_flush >= FLUSH:
                    await self.flush()
                if now - self._last_maintain >= MAINTAIN:
                    self._last_maintain = now
                    await self.maintain()
            except Exception:  # Platte voll o. Ä.: Anzeige läuft weiter
                _LOGGER.exception("Verlauf konnte nicht gespeichert werden")

    async def flush(self) -> None:
        """Gesammelte Werte in die Datenbank schreiben."""
        async with self._flush_lock:
            samples = self.meter.drain()
            clients, events = self.tracker.drain()
            try:
                await self.hass.async_add_executor_job(self.store.write, samples, clients, events)
            except Exception:
                self.meter.restore(samples)
                self.tracker.restore(clients, events)
                raise
            if self.book and (rows := self.book.drain()):
                try:
                    await self.hass.async_add_executor_job(self.store.write_logs, rows)
                except Exception:
                    self.book.restore(rows)
                    raise
            self._last_flush = time.time()

    async def maintain(self) -> None:
        """Alte Werte entfernen."""
        keep = {
            "t5m": self.options[CONF_KEEP_5M],
            "t1h": self.options[CONF_KEEP_1H],
            "t1d": self.options[CONF_KEEP_1D],
            "events": self.options[CONF_KEEP_EVENTS],
            "logs": self.options[CONF_KEEP_LOGS],
        }
        self.trimmed = await self.hass.async_add_executor_job(
            self.store.maintain,
            {k: int(v) for k, v in keep.items()},
            int(self.options[CONF_MAX_MB]) * 1024 * 1024,
            int(time.time()),
        )
        if self.book:
            self.book.marks = await self.hass.async_add_executor_job(self.store.log_marks)
        if self.trimmed:
            _LOGGER.warning(
                "Der Verlauf hat die Grenze von %s MB erreicht, älteste Feinwerte wurden gelöscht",
                self.options[CONF_MAX_MB],
            )

    # ---------------------------------------------------------------- Netzplan

    @callback
    def listen(self, update: Callable[[], None]) -> Callable[[], None]:
        """Bei jedem neuen Netzplan benachrichtigen."""
        self._listeners.add(update)
        return lambda: self._listeners.discard(update)

    @callback
    def _feed(self) -> dict[str, bool]:
        """Zählerstände neuer Abfragen verarbeiten."""
        fresh = {}
        for device in self.devices.values():
            data = device.data
            fresh[device.id] = is_new = data is not None and self._used.get(device.id) != data.ts
            if not is_new or data is None:
                continue
            self._used[device.id] = data.ts
            for port in data.ports.values():
                self.meter.feed(
                    f"port:{device.id}:{port.id}",
                    data.ts,
                    port.tx,
                    port.rx,
                    bits=port.bits,
                    speed=port.speed,
                    uptime=data.uptime,
                )
            if data.wan:
                self.meter.feed(
                    f"wan:{device.id}",
                    data.wan["ts"],
                    data.wan["rx"],
                    data.wan["tx"],
                    bits=data.wan["bits"],
                    uptime=data.uptime,
                )
            if self.book and data.log:
                zone = dt_util.get_default_time_zone()
                self.book.fritz(device.id, parse_fritz(data.log, zone), time.time())
            if data.dns and data.dns["enabled"]:
                # Keine Datenmenge, sondern Anfragen: down = alle, up = geblockte
                self.meter.feed(
                    f"dns:{device.id}", data.dns["ts"], data.dns["total"], data.dns["blocked"], uptime=data.uptime
                )
            if data.monitor:
                step = data.monitor["step"]
                for mac, samples in data.monitor["clients"].items():
                    if not samples:
                        continue
                    key = f"net:{mac}"
                    for age, down, up in samples:
                        self.meter.add(key, data.ts - age, int(down * step), int(up * step), step)
                    self.meter.rates[key] = tuple(
                        int(sum(s[i] for s in samples) * 8 / len(samples)) for i in (1, 2)
                    )
        return fresh

    @callback
    def _feed_local(self, nodes: dict[str, Any], gateway: str | None, now: float) -> None:
        """sFlow-Stichproben übernehmen; Verkehr mit dem Router zählt nicht als lokal."""
        if not self.sflow:
            return
        data = self.devices[gateway].data if gateway in self.devices else None
        if data:
            self.sflow.router = set(data.macs)
            if data.mesh:
                for entry in data.mesh["infra"].values():
                    if entry["role"] == "master" or entry["macs"] & data.macs:
                        self.sflow.router |= entry["macs"]
        sums, elapsed = self.sflow.drain()
        for node in nodes.values():
            if amount := sums.get(node["mac"]):
                self.meter.add(f"lan:{node['mac']}", now, *amount, elapsed)

    @callback
    def _rate(self, key: str, swap: bool = False, kind: str = "port") -> dict[str, Any]:
        """Eine Messreihe. kind: wan, port (Bytezähler), net (Internet), link (Funkrate)."""
        down, up = self.meter.rates.get(key, (None, None))
        if swap:
            down, up = up, down
        return {"kind": kind, "key": key, "swap": swap, "down": down, "up": up}

    def _registry(self) -> dict[str, dict[str, Any]]:
        """Namen und Bereiche, die Home Assistant zu MAC-Adressen kennt."""
        result: dict[str, dict[str, Any]] = {}
        registry = dr.async_get(self.hass)
        for item in registry.devices:
            # Ältere HA-Versionen liefern hier IDs, neuere die Einträge selbst.
            device = registry.async_get(item) if isinstance(item, str) else item
            if device is None:
                continue
            for kind, value in device.connections:
                if kind == dr.CONNECTION_NETWORK_MAC and (mac := norm_mac(value)):
                    known = result.setdefault(mac, {"name": None, "id": device.id, "model": None, "ids": set()})
                    known["ids"].add(device.id)
                    known["name"] = device.name_by_user or known["name"]
                    if device.model and not known["model"]:
                        known["model"] = device.model
                        known["manufacturer"] = device.manufacturer
                        known["id"] = device.id
        return result

    @callback
    def compose(self) -> None:
        """Netzplan aus den letzten Ergebnissen bilden und verteilen."""
        fresh = self._feed()
        now = int(time.time())
        for device in self.devices.values():
            if not device.online:
                for key in [k for k in self.meter.rates if k.split(":")[1] == device.id]:
                    del self.meter.rates[key]
        monitors = [d.data.monitor for d in self.devices.values() if d.online and d.data.monitor]
        monitor = next((m["state"] for m in monitors if m["state"] == "ok"), None) or (
            monitors[0]["state"] if monitors else None
        )
        recorded = {mac for m in monitors for mac in m["clients"]}
        for key in [k for k in self.meter.rates if k.startswith(("net:", "link:", "lan:"))]:
            if not key.startswith("net:") or key[4:] not in recorded:
                del self.meter.rates[key]
        fresh_mesh = any(fresh[d.id] and d.data and d.data.mesh for d in self.devices.values())

        plan = topology.build(
            {
                d.id: {
                    "name": d.name,
                    "host": d.host,
                    "driver": d.config[CONF_DRIVER],
                    "role": d.config.get(CONF_ROLE, "auto"),
                    # Ein länger ausgefallenes Gerät liefert keine Teilnehmer mehr.
                    "data": d.data if d.online else None,
                    "macs": d.data.macs if d.data else set(),
                }
                for d in self.devices.values()
            },
            {k: v["parent"] for k, v in self.overrides.items() if v.get("parent")},
        )
        nodes, clients = plan["nodes"], plan["clients"]
        registry = self._registry()
        macs = {i: n["mac"] for i, n in nodes.items() if n["mac"]}

        # Sitzungen nur fortschreiben, wenn die Teilnehmerliste frisch ist
        fritz = [d for d in self.devices.values() if d.config[CONF_DRIVER] == DRIVER_FRITZ]
        sources = [d for d in fritz if d.data and d.data.hosts is not None and d.online]
        gateway = self.devices.get(plan["gateway"] or "")
        if gateway in fritz:
            reliable = gateway in sources and fresh[gateway.id] and not gateway.failures
        elif fritz:
            reliable = bool(sources) and all(fresh[d.id] for d in sources)
        else:
            reliable = any(fresh.values()) and all(d.online for d in self.devices.values())
        if reliable:
            known_macs = set(self.tracker.clients)
            self.tracker.update(
                now,
                {
                    c["mac"]: {
                        "name": c["auto_name"],
                        "ip": c["ip"],
                        "kind": c["link"]["type"],
                        "ap": macs.get(c["parent"])
                        if c["link"]["type"] == "wlan" and c["link"].get("rate_down")
                        else None,
                        "band": c["link"].get("band"),
                    }
                    for c in clients.values()
                },
            )

            if known_macs and self.book:
                for mac in self.tracker.clients.keys() - known_macs:
                    new = self.tracker.clients[mac]
                    parts = [new["name"], new["ip"], mac.upper()]
                    self.book.message("", now, f"Neues Gerät im Netz: {', '.join(p for p in parts if p)}")

        self._feed_local(clients, plan["gateway"], now)
        for node_id, node in nodes.items():
            self._finish_infra(node_id, node, plan, now)
            if link := self._link_rate(node, now, fresh_mesh):
                node["sources"].append(link)
        for node in clients.values():
            node["recorded"] = node["mac"] in recorded
            self._finish_client(node, fresh, monitor)
            if link := self._link_rate(node, now, fresh_mesh):
                node["sources"].append(link)
        for mac, known in self.tracker.clients.items():
            node_id = f"mac:{mac}"
            if node_id not in clients and mac not in macs.values():
                kinds = {"net": "net", "link": "link"} if known["kind"] == "wlan" else {"port": "client", "net": "net"}
                if monitor is None:
                    kinds.pop("net")
                sources = [
                    {"kind": k, "key": f"{p}:{mac}", "swap": False, "down": None, "up": None}
                    for k, p in kinds.items()
                ]
                clients[node_id] = {
                    "id": node_id, "kind": "client", "configured": False, "online": False,
                    "auto_name": known["name"] or mac.upper(), "ip": known["ip"], "mac": mac,
                    "parent": None, "link": {"type": known["kind"]}, "traffic": None, "sources": sources, "stats": {},
                    "recorded": mac in recorded,
                }  # fmt: skip

        result = []
        for node in [*nodes.values(), *clients.values()]:
            own = self.overrides.get(node["id"], {})
            in_ha = registry.get(node["mac"] or "", {})
            self._finish_stats(node, in_ha.get("ids", set()), now)
            session = self.tracker.clients.get(node["mac"] or "", {})
            node |= {
                "name": own.get("name") or in_ha.get("name") or node["auto_name"],
                "auto_name": in_ha.get("name") or node["auto_name"],
                "custom": own,
                "ha_device": in_ha.get("id"),
                "model": node.get("model") or in_ha.get("model") or "",
                "manufacturer": node.get("manufacturer") or in_ha.get("manufacturer") or "",
                "first_seen": session.get("first_seen"),
                "last_seen": session.get("last_seen"),
                "last_login": session.get("last_login"),
            }
            result.append(node)
        self.snapshot = {
            "ts": now,
            "interval": self.options[CONF_INTERVAL],
            "root": plan["root"],
            "gateway": plan["gateway"],
            "monitor": monitor,
            "sflow": None if not self.sflow else "error" if self.sflow.error
            else "ok" if self.sflow.active else "waiting",
            "logs": {
                "rev": self.book.rev,
                "syslog": self.syslog.state if self.syslog else None,
                "denied": [d.id for d in self.devices.values() if d.data and d.data.log_denied],
            } if self.book else None,
            "nodes": result,
        }
        for update in list(self._listeners):
            update()

    def _finish_infra(self, node_id: str, node: dict[str, Any], plan: dict[str, Any], now: int) -> None:
        device = self.devices.get(node_id)
        link = node["link"] or {}
        node["online"] = device.online if device else True
        traffic = None
        if device and device.data and device.online:
            data = device.data
            node["ports"] = [
                {
                    "id": p.id, "name": p.name, "alias": p.alias, "up": p.up, "speed": p.speed,
                    "errors": p.errors, "poe": p.poe, "power": p.power, "traffic": self._rate(f"port:{node_id}:{p.id}"),
                }
                for p in data.ports.values()
            ]  # fmt: skip
            node["poe"] = data.poe
            node["warnings"] = data.warnings
            if data.wan and node_id == plan["gateway"]:
                wan = {k: v for k, v in data.wan.items() if k not in ("ts", "rx", "tx", "bits")}
                traffic = self._rate(f"wan:{node_id}", kind="wan")
                if traffic["down"] is None:
                    traffic |= {"down": wan["rate_down"], "up": wan["rate_up"]}
                node["wan"] = wan
            node["poll_age"] = max(0, now - int(data.ts))
        if device and device.error:
            node["error"] = {"kind": device.error_kind, "text": device.error}
        if traffic is None:
            if link.get("port") and node["parent"] in self.devices:
                traffic = self._rate(f"port:{node['parent']}:{link['port']}")
            elif link.get("uplink_port"):
                traffic = self._rate(f"port:{node_id}:{link['uplink_port']}", swap=True)
        node["traffic"] = traffic
        node["sources"] = [traffic] if traffic else []
        if device and device.data and device.online and (dns := device.data.dns):
            node["dns"] = dns
            if dns["enabled"]:
                node["sources"].append(
                    {"kind": "dns", "key": f"dns:{node_id}", "swap": False, "down": dns["total"], "up": dns["blocked"]}
                )

    def _link_rate(self, node: dict[str, Any], now: int, fresh: bool) -> dict[str, Any] | None:
        """Ausgehandelte Funkrate als eigene Reihe, getrennt vom Durchsatz."""
        link = node["link"] or {}
        if link.get("type") != "wlan" or not node["mac"]:
            return None
        key = f"link:{node['mac']}"
        if link.get("rate_down") or link.get("rate_up"):
            rates = (link.get("rate_down") or 0, link.get("rate_up") or 0)
            self.meter.rates[key] = rates
            if fresh:
                self.meter.add_peak(key, now, *rates)
        return self._rate(key, kind="link")

    def _finish_client(
        self, node: dict[str, Any], fresh: dict[str, bool], monitor: str | None
    ) -> None:
        self._port_traffic(node, fresh)
        node["sources"] = []
        if node["link"]["type"] == "lan":
            node["sources"].append(self._rate(f"client:{node['mac']}"))
        if monitor is not None:
            node["sources"].append(self._rate(f"net:{node['mac']}", kind="net"))
        rates = {s["kind"]: s for s in node["sources"]}
        if self.sflow and self.sflow.active:
            self.meter.rates[f"lan:{node['mac']}"] = self.sflow.rate(node["mac"])
            node["sources"].append(self._rate(f"lan:{node['mac']}", kind="lan"))
        elif "port" in rates and "net" in rates and node["recorded"]:
            port, net = rates["port"], rates["net"]
            local: dict[str, Any] = {"kind": "lan", "key": port["key"], "minus": net["key"], "swap": False}
            for name in ("down", "up"):
                known = port[name] is not None and net[name] is not None
                local[name] = max(0, port[name] - net[name]) if known else None
            node["sources"].append(local)
        # Der Portzähler enthält auch den Verkehr im Heimnetz und geht deshalb vor.
        node["traffic"] = next((s for s in node["sources"] if s["down"] is not None), None)

    def _finish_stats(self, node: dict[str, Any], ha_devices: set[str], now: int) -> None:
        """Auslastung und Leistung: eigene Zuordnung vor Gerät vor passendem Sensor."""
        chosen = self.overrides.get(node["id"], {}).get("sensors", {})
        found: dict[str, dict[str, Any]] = {}
        for metric, entity in stats.suggest(self.hass, ha_devices).items() if ha_devices else ():
            found[metric] = {"value": stats.read(self.hass, metric, entity), "entity": entity}
        device = self.devices.get(node["id"])
        if device and device.data and device.online:
            found |= {k: {"value": v, "source": "device"} for k, v in device.data.stats.items()}
        link, parent = node["link"] or {}, self.devices.get(node["parent"] or "")
        if link.get("sole") and parent and parent.data and parent.online:
            port = parent.data.ports.get(link.get("port"))
            if port and port.poe == "on" and port.power is not None:
                found["power"] = {"value": port.power, "source": "poe"}
        for metric, entity in chosen.items():
            found[metric] = {"value": stats.read(self.hass, metric, entity), "entity": entity}
        node["stats"] = {k: v for k, v in found.items() if v["value"] is not None or k in chosen}
        for metric, item in node["stats"].items():
            key = item["key"] = f"stat:{node['id']}:{metric}"
            if item["value"] is None:
                continue
            interval = self.options[CONF_INTERVAL]
            seconds = min(now - self._stat_at.get(key, now - interval), 3 * interval)
            if seconds >= 1:
                self._stat_at[key] = now
                self.meter.add_stat(key, now, item["value"], seconds)

    def _port_traffic(self, node: dict[str, Any], fresh: dict[str, bool]) -> None:
        link, key = node["link"], f"client:{node['mac']}"
        self.meter.rates.pop(key, None)
        if not (link.get("port") and link.get("sole")):
            return
        parent = node["parent"]
        rates = self.meter.rates.get(f"port:{parent}:{link['port']}")
        if rates is None:
            return
        self.meter.rates[key] = rates
        if fresh.get(parent):
            self.meter.copy(f"port:{parent}:{link['port']}", key)

    # ---------------------------------------------------------------- Bearbeiten

    async def set_override(self, node: str, changes: dict[str, Any]) -> None:
        """Eigene Namen und Zuordnungen speichern; leere Werte setzen zurück."""
        current = dict(self.overrides.get(node, {}))
        for key, value in changes.items():
            if isinstance(value, dict):
                merged = {**current.get(key, {}), **value}
                value = {k: v for k, v in merged.items() if v}
            if value:
                current[key] = value
            else:
                current.pop(key, None)
        if current:
            self.overrides[node] = current
        else:
            self.overrides.pop(node, None)
        await self._json.async_save(self.overrides)
        self.compose()

    async def purge(
        self, before: int | None, node: str | None, tiers: list[str] | None
    ) -> dict[str, Any]:
        """Verlauf löschen und neue Speicherbelegung liefern."""
        await self.flush()
        prefixes = mac = None
        if node:
            mac = node.removeprefix("mac:") if node.startswith("mac:") else None
            if mac:
                prefixes = [f"client:{mac}", f"net:{mac}", f"link:{mac}", f"lan:{mac}"]
            else:
                prefixes = [f"port:{node}", f"wan:{node}", f"dns:{node}"]
                known = next((n for n in self.snapshot["nodes"] if n["id"] == node), {})
                if known.get("mac"):
                    prefixes.append(f"link:{known['mac']}")
        if prefixes is not None:
            prefixes.append(f"stat:{node}")
        await self.hass.async_add_executor_job(
            lambda: self.store.purge(
                before=before, prefixes=prefixes, tiers=tiers, mac=mac, device=node if node and not mac else None
            )
        )
        if self.book:
            self.book.marks = await self.hass.async_add_executor_job(self.store.log_marks)
            self.book.rev += 1
        if not node and (tiers is None or "events" in tiers):
            limit = before if before is not None else 1 << 62
            for key in [
                m for m, c in self.tracker.clients.items()
                if not c["online"] and c["last_seen"] < limit
            ]:
                del self.tracker.clients[key]
            self.compose()
        return await self.hass.async_add_executor_job(self.store.info)
