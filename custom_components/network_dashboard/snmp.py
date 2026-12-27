"""SNMP-Treiber für verwaltbare Switches (v1, v2c, v3).

Nutzt herstellerneutrale MIBs, für Auslastung und PoE-Leistung zusätzlich die
von HP/HPE/Aruba. Modell, Firmware und Portanzahl liefert das
Gerät selbst. Fehlt eine Tabelle, bleibt nur der zugehörige Teil leer.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from pysnmp.error import PySnmpError
from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData,
    ContextData,
    ObjectIdentity,
    ObjectType,
    SnmpEngine,
    UdpTransportTarget,
    UsmUserData,
    bulk_walk_cmd,
    get_cmd,
    usmAesCfb128Protocol,
    usmAesCfb256Protocol,
    usmDESPrivProtocol,
    usmHMAC192SHA256AuthProtocol,
    usmHMAC384SHA512AuthProtocol,
    usmHMACMD5AuthProtocol,
    usmHMACSHAAuthProtocol,
    walk_cmd,
)
from pysnmp.proto.rfc1905 import EndOfMibView, NoSuchInstance, NoSuchObject
from pysnmp.smi import view

from .models import DeviceData, DriverAuthError, DriverError, Port, norm_mac

_LOGGER = logging.getLogger(__name__)

AUTH = {
    "MD5": usmHMACMD5AuthProtocol,
    "SHA": usmHMACSHAAuthProtocol,
    "SHA256": usmHMAC192SHA256AuthProtocol,
    "SHA512": usmHMAC384SHA512AuthProtocol,
}
PRIV = {
    "aes": usmAesCfb128Protocol,
    "aes256": usmAesCfb256Protocol,
    "des": usmDESPrivProtocol,
}

# Meldungen von pysnmp -> Schlüssel im Formular, Klartext fürs Protokoll
V3_ERRORS = (
    ("ciphertext is broken", "snmp_priv", "SNMPv3: Verschlüsselung passt nicht zum Switch"),
    ("wrong snmp pdu digest", "snmp_auth", "SNMPv3: Authentifizierung passt nicht zum Switch"),
    ("unknown usm user", "snmp_user", "SNMPv3: Benutzer auf dem Switch unbekannt"),
    ("unsupported snmp security level", "snmp_level", "SNMPv3: Sicherheitsstufe passt nicht zum Switch"),
)

SYS = "1.3.6.1.2.1.1"
IF = "1.3.6.1.2.1.2.2.1"
IFX = "1.3.6.1.2.1.31.1.1.1"
BRIDGE = "1.3.6.1.2.1.17"
ENTITY = "1.3.6.1.2.1.47.1.1.1.1"
LLDP = "1.0.8802.1.1.2.1"
POE = "1.3.6.1.2.1.105.1"
HOST = "1.3.6.1.2.1.25"
SENSOR = "1.3.6.1.2.1.99.1.1.1"
HP = "1.3.6.1.4.1.11.2.14.11"

ETHERNET_TYPES = {6, 62, 69, 117}
SLOW_EVERY = 2  # MAC-Tabelle und LLDP nur bei jeder zweiten Abfrage
MAX_ROWS = 20000


def _build_engine() -> SnmpEngine:
    """Engine samt MIBs laden (blockiert, daher im Executor aufrufen)."""
    engine = SnmpEngine()
    controller = view.MibViewController(
        engine.message_dispatcher.mib_instrum_controller.get_mib_builder()
    )
    engine.cache["mibViewController"] = controller
    controller.mibBuilder.load_modules()
    return engine


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        raw = bytes(value)
    except (TypeError, ValueError):
        return str(value)
    return raw.decode("utf-8", "replace").replace("\x00", "").strip()


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class SnmpDriver:
    """Fragt einen Switch ab."""

    def __init__(self, hass_executor, config: dict[str, Any]) -> None:
        self._executor = hass_executor
        self._cfg = config
        self._version = config.get("version", "2c")
        self._engine: SnmpEngine | None = None
        self._target: UdpTransportTarget | None = None
        self._round = 0
        self._static: dict[str, Any] = {}
        self._slow: dict[str, Any] = {"fdb": {}, "lldp": []}
        self._missing: set[str] = set()
        self._stat_readers: dict[str, Any] = {}
        self._boot: int | None = None

        if self._version == "3":
            auth_key = config.get("password") or None
            priv = config.get("priv_protocol", "none")
            priv_key = config.get("priv_password") or None
            kwargs: dict[str, Any] = {}
            if auth_key:
                kwargs["authKey"] = auth_key
                kwargs["authProtocol"] = AUTH[config.get("auth_protocol", "SHA")]
                if priv_key and priv in PRIV:
                    kwargs["privKey"] = priv_key
                    kwargs["privProtocol"] = PRIV[priv]
            self._auth: Any = UsmUserData(config.get("username", ""), **kwargs)
        else:
            self._auth = CommunityData(
                config.get("community", "public"),
                mpModel=0 if self._version == "1" else 1,
            )

    async def _connect(self) -> None:
        if self._engine is None:
            # Eigene Engine je Gerät: gleiche v3-Nutzernamen mit verschiedenen
            # Passwörtern kämen sich sonst in die Quere.
            self._engine = await self._executor(_build_engine)
        if self._target is None:
            try:
                self._target = await UdpTransportTarget.create(
                    (self._cfg["host"], int(self._cfg.get("port") or 161)),
                    timeout=3,
                    retries=1,
                )
            except (PySnmpError, OSError) as err:
                raise DriverError(f"Adresse nicht erreichbar: {err}") from err

    def _raise(self, indication: Any) -> None:
        text = str(indication)
        low = text.lower()
        for words, key, message in V3_ERRORS:
            if words in low:
                raise DriverAuthError(message, key)
        if any(w in low for w in ("digest", "user", "security", "authoriz", "decrypt")):
            raise DriverAuthError(text)
        raise DriverError(text)

    async def _get(self, *oids: str) -> list[Any]:
        """Einzelwerte lesen; fehlende werden None."""
        result = []
        # Einzeln abfragen: v1 verwirft sonst die ganze Antwort, wenn eine OID fehlt.
        groups = [[o] for o in oids] if self._version == "1" else [list(oids)]
        for group in groups:
            try:
                indication, status, _, binds = await get_cmd(
                    self._engine,
                    self._auth,
                    self._target,
                    ContextData(),
                    *[ObjectType(ObjectIdentity(o)) for o in group],
                    lookupMib=False,
                )
            except PySnmpError as err:
                raise DriverError(str(err)) from err
            if indication:
                self._raise(indication)
            if status:
                if int(status) == 16:
                    raise DriverAuthError("Zugriff verweigert")
                result += [None] * len(group)
                continue
            result += [
                None if isinstance(v, (NoSuchObject, NoSuchInstance, EndOfMibView)) else v
                for _, v in binds
            ]
        return result

    async def _walk(self, base: str) -> dict[tuple[int, ...], Any]:
        """Spalte lesen: Index (ohne Basis) -> Wert."""
        prefix = tuple(int(p) for p in base.split("."))
        rows: dict[tuple[int, ...], Any] = {}
        args = (self._engine, self._auth, self._target, ContextData())
        obj = ObjectType(ObjectIdentity(base))
        if self._version == "1":
            walker = walk_cmd(*args, obj, lookupMib=False)
        else:
            # Kleine Blöcke: einfache Switches brechen bei großen Antworten ab.
            walker = bulk_walk_cmd(*args, 0, 12, obj, lookupMib=False)
        try:
            async for indication, status, _, binds in walker:
                if indication:
                    self._raise(indication)
                if status:
                    break
                done = False
                for oid, value in binds:
                    key = tuple(oid)
                    if key[: len(prefix)] != prefix or isinstance(
                        value, (NoSuchObject, NoSuchInstance, EndOfMibView)
                    ):
                        done = True
                        break
                    index = key[len(prefix) :]
                    if index in rows or len(rows) >= MAX_ROWS:
                        done = True  # Gerät liefert eine Endlosschleife
                        break
                    rows[index] = value
                if done:
                    break
        except PySnmpError as err:
            raise DriverError(str(err)) from err
        finally:
            await walker.aclose()
        return rows

    async def _optional(self, base: str) -> dict[tuple[int, ...], Any]:
        """Wie _walk, aber ein Zeitlimit bei dieser Tabelle ist kein Ausfall."""
        try:
            return await self._walk(base)
        except DriverAuthError:
            raise
        except DriverError as err:
            _LOGGER.debug("%s: Tabelle %s fehlt: %s", self._cfg["host"], base, err)
            self._missing.add(base)
            return {}

    async def probe(self) -> dict[str, str]:
        """Zugang prüfen."""
        await self._connect()
        descr, _, name = await self._get(f"{SYS}.1.0", f"{SYS}.3.0", f"{SYS}.5.0")
        if descr is None and name is None:
            raise DriverError("Keine Systemdaten")
        return {"name": _text(name), "model": _text(descr)}

    async def _load_static(self) -> None:
        """Gerätedaten, die sich nur bei Neustart oder Umbau ändern."""
        static: dict[str, Any] = {"macs": set()}
        base_mac, chassis = await self._get(f"{BRIDGE}.1.1.0", f"{LLDP}.3.2.0")
        for raw in (base_mac, chassis):
            if raw is not None and (mac := norm_mac(_raw(raw))):
                static["macs"].add(mac)
        for raw in (await self._optional(f"{IF}.6")).values():
            if mac := norm_mac(_raw(raw)):
                static["macs"].add(mac)

        classes = await self._optional(f"{ENTITY}.5")
        chassis_idx = next((i for i, c in classes.items() if _int(c) == 3), None)
        for field, column in (("model", 13), ("serial", 11), ("firmware", 10)):
            value = ""
            if classes:
                column_rows = await self._optional(f"{ENTITY}.{column}")
                value = _text(column_rows.get(chassis_idx)) or next(
                    (t for v in column_rows.values() if (t := _text(v))), ""
                )
            static[field] = value

        names = await self._optional(f"{IFX}.1")
        descr = await self._optional(f"{IF}.2")
        types = await self._optional(f"{IF}.3")
        bridge = {
            i[0]: v
            for i, raw in (await self._optional(f"{BRIDGE}.1.4.1.2")).items()
            if i and (v := _int(raw)) is not None
        }
        physical = [i[0] for i, t in types.items() if _int(t) in ETHERNET_TYPES]
        if bridge and (both := [i for i in physical if i in set(bridge.values())]):
            physical = both
        static["bridge"] = bridge
        static["names"] = {
            i: _text(names.get((i,))) or _text(descr.get((i,))) or str(i)
            for i in physical
        }
        static["descr"] = {i: _text(descr.get((i,))) for i in physical}
        static["lldp_ports"] = {
            i[0]: (_text(v), _raw(v))
            for i, v in (await self._optional(f"{LLDP}.3.7.1.3")).items()
            if i
        }
        # Ein Zeitlimit darf keine leere Portliste festschreiben.
        if not physical:
            raise DriverError("Das Gerät meldet keine Netzwerkanschlüsse über SNMP")
        self._static = static

    def _if_index(self, bridge_port: int) -> int | None:
        index = self._static["bridge"].get(bridge_port, bridge_port)
        return index if index in self._static["names"] else None

    def _lldp_if(self, number: int) -> int | None:
        label = self._static["lldp_ports"].get(number, ("", b""))[0]
        if label:
            for source in (self._static["names"], self._static["descr"]):
                for index, name in source.items():
                    if name and name.lower() == label.lower():
                        return index
        return self._if_index(number)

    async def _load_fdb(self) -> dict[str, str]:
        fdb: dict[str, str] = {}
        rows = await self._optional(f"{BRIDGE}.7.1.2.2.1.2")  # je VLAN
        if not rows:
            rows = await self._optional(f"{BRIDGE}.4.3.1.2")  # ohne VLAN
        for index, raw in rows.items():
            if len(index) < 6 or not all(0 <= b < 256 for b in index[-6:]):
                continue
            mac, port = norm_mac(bytes(index[-6:])), _int(raw)
            if not mac or not port or mac in self._static["macs"]:
                continue
            if (if_index := self._if_index(port)) is not None:
                fdb[mac] = str(if_index)
        return fdb

    async def _load_lldp(self) -> list[dict[str, Any]]:
        subtype = await self._optional(f"{LLDP}.4.1.1.4")
        if not subtype:
            return []
        chassis = await self._optional(f"{LLDP}.4.1.1.5")
        names = await self._optional(f"{LLDP}.4.1.1.9")
        result = []
        for index, kind in subtype.items():
            if len(index) != 3 or (local := self._lldp_if(index[1])) is None:
                continue
            raw = chassis.get(index)
            result.append(
                {
                    "port": str(local),
                    "mac": norm_mac(_raw(raw)) if _int(kind) == 4 else None,
                    "name": _text(names.get(index)),
                }
            )
        return result

    async def poll(self) -> DeviceData:
        """Vollständige Abfrage."""
        try:
            return await self._poll()
        except DriverError:
            # Nach einem Neustart des Switches passt die v3-Sitzung (Boot-Zähler
            # und Uhrzeit) nicht mehr. Eine neue Engine handelt sie frisch aus.
            await self.close()
            raise

    async def _poll(self) -> DeviceData:
        await self._connect()
        descr, uptime, name = await self._get(f"{SYS}.1.0", f"{SYS}.3.0", f"{SYS}.5.0")
        ticks = _int(uptime)
        if not self._static or (
            ticks is not None and self._boot is not None and ticks < self._boot
        ):
            self._missing.clear()
            self._stat_readers = {}
            await self._load_static()
            self._round = 0
        self._boot = ticks
        static = self._static

        data = DeviceData(
            ts=time.time(),
            name=_text(name),
            model=static["model"] or _text(descr).split(",")[0][:80],
            firmware=static["firmware"],
            serial=static["serial"],
            uptime=ticks // 100 if ticks is not None else None,
            macs=set(static["macs"]),
        )

        oper = await self._walk(f"{IF}.8")
        speed = await self._optional(f"{IF}.5")
        high_rx = high_tx = high_speed = {}
        if self._version != "1" and f"{IFX}.6" not in self._missing:
            high_rx = await self._optional(f"{IFX}.6")
            if high_rx:
                high_tx = await self._optional(f"{IFX}.10")
                high_speed = await self._optional(f"{IFX}.15")
            else:
                self._missing.add(f"{IFX}.6")
        low_rx = low_tx = {}
        if not high_rx or not high_tx:
            high_rx = high_tx = {}
            low_rx = await self._optional(f"{IF}.10")
            low_tx = await self._optional(f"{IF}.16")
        # Zeitstempel der Zähler, nicht des Abfragebeginns
        data.ts = time.time()
        errors = await self._optional(f"{IF}.14")
        alias = await self._optional(f"{IFX}.18")

        for index, label in static["names"].items():
            key = (index,)
            wide = key in high_rx and key in high_tx
            data.ports[str(index)] = Port(
                id=str(index),
                name=label,
                alias=_text(alias.get(key)),
                up=_int(oper.get(key)) == 1,
                speed=(_int(high_speed.get(key)) or 0) * 1_000_000
                or (_int(speed.get(key)) or 0),
                rx=_int(high_rx.get(key) if wide else low_rx.get(key)),
                tx=_int(high_tx.get(key) if wide else low_tx.get(key)),
                bits=64 if wide else 32,
                errors=_int(errors.get(key)),
            )

        if self._round % SLOW_EVERY == 0:
            self._slow = {
                "fdb": await self._load_fdb(),
                "lldp": await self._load_lldp(),
                "poe": await self._load_poe(),
            }
        self._round += 1
        data.fdb, data.lldp = self._slow["fdb"], self._slow["lldp"]
        states, watts, data.poe = self._slow["poe"]
        data.stats = await self._load_stats()
        for port, state in states.items():
            if port in data.ports:
                data.ports[port].poe = state
                data.ports[port].power = watts.get(port)
        if not data.fdb:
            data.warnings.append("no_fdb")
        return data

    async def _load_stats(self) -> dict[str, float]:
        """CPU, Speicher, Temperatur. Je Wert zählt die erste Quelle, die antwortet."""
        sources = {
            "cpu": (self._cpu_hp, self._cpu_host),
            "ram": (self._ram_hp, self._ram_host),
            "temp": (self._temp_hp, self._temp_entity),
        }
        stats: dict[str, float] = {}
        for metric, readers in sources.items():
            known = self._stat_readers.get(metric)
            for reader in readers if known is None else known:
                if (value := await reader()) is not None:
                    self._stat_readers[metric] = (reader,)
                    stats[metric] = round(value, 1)
                    break
            else:
                self._stat_readers.setdefault(metric, ())  # bis zum Neustart nicht mehr fragen
        return stats

    async def _cpu_hp(self) -> float | None:
        rows = await self._optional(f"{HP}.5.1.9.6.1")
        return next((float(n) for v in rows.values() if (n := _int(v)) is not None), None)

    async def _cpu_host(self) -> float | None:
        loads = [n for v in (await self._optional(f"{HOST}.3.3.1.2")).values() if (n := _int(v)) is not None]
        return sum(loads) / len(loads) if loads else None

    async def _ram_hp(self) -> float | None:
        total = await self._optional(f"{HP}.5.1.1.2.1.1.1.5")
        free = await self._optional(f"{HP}.5.1.1.2.1.1.1.6") if total else {}
        return _share(total, {i: (_int(total[i]) or 0) - (_int(v) or 0) for i, v in free.items() if i in total})

    async def _ram_host(self) -> float | None:
        kinds = await self._optional(f"{HOST}.2.3.1.2")
        ram = {i for i, v in kinds.items() if str(v) == f"{HOST}.2.1.2"}
        if not ram:
            return None
        size = await self._optional(f"{HOST}.2.3.1.5")
        used = await self._optional(f"{HOST}.2.3.1.6")
        return _share({i: v for i, v in size.items() if i in ram}, used)

    async def _temp_hp(self) -> float | None:
        values = []
        for raw in (await self._optional(f"{HP}.1.2.8.1.1.3")).values():
            if match := re.match(r"\s*(-?\d+(?:\.\d+)?)\s*°?\s*([CF]?)", _text(raw)):
                value = float(match[1])
                values.append((value - 32) / 1.8 if match[2] == "F" else value)
        return max(values, default=None)

    async def _temp_entity(self) -> float | None:
        kinds = await self._optional(f"{SENSOR}.1")
        celsius = [i for i, v in kinds.items() if _int(v) == 8]
        if not celsius:
            return None
        scale = await self._optional(f"{SENSOR}.2")
        digits = await self._optional(f"{SENSOR}.3")
        rows = await self._optional(f"{SENSOR}.4")
        values = [
            _int(rows[i]) * 10 ** (3 * ((_int(scale.get(i)) or 9) - 9) - (_int(digits.get(i)) or 0))
            for i in celsius
            if _int(rows.get(i)) is not None
        ]
        return max((v for v in values if -50 < v < 200), default=None)

    async def _load_poe(
        self,
    ) -> tuple[dict[str, str], dict[str, float], dict[str, float] | None]:
        states: dict[str, str] = {}
        watts: dict[str, float] = {}
        detect = await self._optional(f"{POE}.1.1.6")
        if not detect:
            return states, watts, None
        for index, raw in detect.items():
            if (if_index := self._if_index(index[-1])) is None:
                continue
            value = _int(raw)
            states[str(if_index)] = (
                "on" if value == 3 else "fault" if value in (4, 6) else "off"
            )
        for index, raw in (await self._optional(f"{HP}.1.9.1.1.1.8")).items():
            port, value = self._if_index(index[-1]), _int(raw)
            if port is not None and value is not None and 0 <= value < 200_000:
                watts[str(port)] = value / 1000
        power = [_int(v) or 0 for v in (await self._optional(f"{POE}.3.1.1.2")).values()]
        used = [_int(v) or 0 for v in (await self._optional(f"{POE}.3.1.1.4")).values()]
        return states, watts, {"max": sum(power), "used": sum(used)} if power else None

    async def close(self) -> None:
        """Verbindung schließen."""
        if self._engine is not None:
            self._engine.close_dispatcher()
            self._engine = None
            self._target = None


def _share(total: dict[Any, Any], used: dict[Any, Any]) -> float | None:
    """Belegter Anteil in Prozent."""
    size = sum(_int(total[i]) or 0 for i in used if i in total)
    value = sum(_int(v) or 0 for i, v in used.items() if i in total)
    return min(100.0, max(0.0, value / size * 100)) if size > 0 else None


def _raw(value: Any) -> bytes:
    try:
        return bytes(value)
    except (TypeError, ValueError):
        return b""
