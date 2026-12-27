"""FRITZ!-Treiber über TR-064 (alle Methoden blockieren, im Executor aufrufen)."""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from fritzconnection import FritzConnection
from fritzconnection.core.exceptions import (
    FritzAuthorizationError,
    FritzConnectionException,
    FritzSecurityError,
)
from fritzconnection.lib.fritzhosts import FritzHosts
from requests.exceptions import RequestException

from .const import CONF_MONITOR, CONF_WEB_PORT
from .models import DeviceData, DriverAuthError, DriverError, Port, norm_mac
from .monitor import OnlineMonitor

_LOGGER = logging.getLogger(__name__)
TIMEOUT = 15
LOG_EVERY = 60
LOG_PAUSE = 3600
LOG_MAX = 2_000_000


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _band(interface: dict[str, Any]) -> str | None:
    """Funkband aus Frequenz, Schnittstellenname (z. B. AP:5G:0) oder Kanal."""
    freq = _int((interface.get("current_channel_info") or {}).get("primary_freq"))
    if freq:
        mhz = freq / 1000 if freq > 100_000 else freq
        return "2,4 GHz" if mhz < 3000 else "5 GHz" if mhz < 5925 else "6 GHz"
    name = str(interface.get("name") or "")
    if match := re.search(r"\b([256])G\b", name):
        return {"2": "2,4 GHz", "5": "5 GHz", "6": "6 GHz"}[match[1]]
    if channel := _int(interface.get("current_channel")):
        return "2,4 GHz" if channel <= 14 else "5 GHz"
    return None


def _dbm(value: Any) -> int | None:
    number = _int(value)
    if number is None or number in (0, 255):
        return None
    # Ältere FRITZ!OS-Versionen melden den RCPI-Rohwert (0–220) statt dBm.
    return number if number < 0 else round(number / 2 - 110)


def parse_mesh(raw: dict[str, Any]) -> dict[str, Any]:
    """Mesh-Topologie auf das Nötige reduzieren.

    Datenraten sind im Quellformat kbit/s; *_rx läuft von Knoten 2 zu Knoten 1.
    Hier wird daraus bit/s aus Sicht des Teilnehmers (down = zum Teilnehmer).
    """
    nodes = {n["uid"]: n for n in raw.get("nodes", []) if n.get("uid")}
    interfaces: dict[str, dict[str, Any]] = {}
    links: dict[str, dict[str, Any]] = {}
    for node in nodes.values():
        for interface in node.get("node_interfaces") or []:
            interfaces[interface.get("uid")] = interface
            for link in interface.get("node_links") or []:
                links[link.get("uid")] = link

    infra: dict[str, dict[str, Any]] = {}
    clients: dict[str, dict[str, Any]] = {}
    ids: dict[str, str] = {}
    for uid, node in nodes.items():
        node_ifs = node.get("node_interfaces") or []
        macs = {m for i in node_ifs if (m := norm_mac(i.get("mac_address")))}
        main = norm_mac(node.get("device_mac_address")) or next(iter(sorted(macs)), None)
        if main is None:
            continue
        macs.add(main)
        ids[uid] = main
        entry: dict[str, Any] = {
            "mac": main,
            "macs": macs,
            "name": node.get("device_friendly_name") or node.get("device_name") or "",
        }
        if node.get("is_meshed"):
            radios: dict[tuple[Any, ...], dict[str, Any]] = {}
            for item in node_ifs:
                mode = str(item.get("opmode") or item.get("op_mode") or "")
                if item.get("type") != "WLAN" or not item.get("ssid"):
                    continue
                if mode and "AP" not in mode and "REPEATER" not in mode:
                    continue
                radio = {
                    "ssid": item["ssid"],
                    "band": _band(item),
                    "channel": _int(item.get("current_channel")),
                    "guest": "GUEST" in mode,
                }
                radios[tuple(radio.values())] = radio
            entry |= {
                "model": node.get("device_model") or "",
                "firmware": node.get("device_firmware_version") or "",
                "manufacturer": node.get("device_manufacturer") or "",
                "role": node.get("mesh_role") or "unknown",
                "radios": list(radios.values()),
            }
            infra[main] = entry
        else:
            entry["links"] = []
            clients[main] = entry

    infra_links = []
    for link in links.values():
        if link.get("state") != "CONNECTED":
            continue
        one, two = ids.get(link.get("node_1_uid")), ids.get(link.get("node_2_uid"))
        if not one or not two or one == two:
            continue
        if_one = interfaces.get(link.get("node_interface_1_uid")) or {}
        if_two = interfaces.get(link.get("node_interface_2_uid")) or {}

        def rate(key: str) -> int | None:
            value = _int(link.get(key))
            return value * 1000 if value else None

        info: dict[str, Any] = {
            "type": "wlan" if link.get("type") == "WLAN" else "lan",
            "last_connected": _int(link.get("last_connected")),
        }

        def oriented(first_is_parent: bool, parent_if: dict[str, Any]) -> dict[str, Any]:
            down, up = ("tx", "rx") if first_is_parent else ("rx", "tx")
            return info | {
                "rate_down": rate(f"cur_data_rate_{down}"),
                "rate_up": rate(f"cur_data_rate_{up}"),
                "max_down": rate(f"max_data_rate_{down}"),
                "max_up": rate(f"max_data_rate_{up}"),
                # Empfangspegel am Zugangspunkt
                "signal": _dbm(link.get(f"{up}_rcpi")),
                "ssid": parent_if.get("ssid") or None,
                "band": _band(parent_if) if info["type"] == "wlan" else None,
                "channel": _int(parent_if.get("current_channel")),
            }

        if one in infra and two in infra:
            infra_links.append(
                {"a": one, "b": two, "a_parent": oriented(True, if_one), "b_parent": oriented(False, if_two)}
            )
        elif one in infra:
            clients[two]["links"].append({"ap": one} | oriented(True, if_one))
        elif two in infra:
            clients[one]["links"].append({"ap": two} | oriented(False, if_two))
    return {"infra": infra, "clients": clients, "links": infra_links}


class FritzDriver:
    """Eine FRITZ!Box oder ein FRITZ!Repeater mit eigenem Zugang."""

    def __init__(self, config: dict[str, Any]) -> None:
        self._cfg = config
        self._fc: FritzConnection | None = None
        self._unsupported: set[tuple[str, str]] = set()
        self._monitor: OnlineMonitor | None = None
        self._log_at = 0.0
        self._log_denied = False

    def _connect(self) -> FritzConnection:
        if self._fc is None:
            tls = bool(self._cfg.get("ssl"))
            port = int(self._cfg.get("port") or (49443 if tls else 49000))
            self._fc = FritzConnection(
                address=self._cfg["host"],
                port=port,
                user=self._cfg.get("username") or None,
                password=self._cfg.get("password") or None,
                timeout=TIMEOUT,
                use_tls=tls,
            )
        return self._fc

    def _call(self, service: str, action: str, **args: Any) -> dict[str, Any]:
        """Aktion aufrufen; fehlt sie auf dem Gerät, leeres Ergebnis."""
        fc = self._connect()
        if (service, action) in self._unsupported:
            return {}
        if service not in fc.services or action not in fc.services[service].actions:
            self._unsupported.add((service, action))
            return {}
        try:
            return fc.call_action(service, action, **args)
        except (FritzAuthorizationError, FritzSecurityError):
            raise
        except FritzConnectionException as err:
            if "401" in str(err):
                raise FritzAuthorizationError(str(err)) from err
            _LOGGER.debug("%s: %s/%s: %s", self._cfg["host"], service, action, err)
            return {}

    def _guard(self, func):
        try:
            return func()
        except (FritzAuthorizationError, FritzSecurityError) as err:
            self._fc = None
            raise DriverAuthError("Anmeldung abgelehnt oder Rechte fehlen") from err
        except (FritzConnectionException, RequestException, OSError, ValueError) as err:
            self._fc = None
            raise DriverError(str(err) or type(err).__name__) from err

    def probe(self) -> dict[str, str]:
        """Zugang prüfen."""

        def run() -> dict[str, str]:
            info = self._call("DeviceInfo1", "GetInfo")
            if not info:
                raise DriverError("Gerät liefert keine TR-064-Daten")
            return {
                "name": info.get("NewModelName", ""),
                "model": info.get("NewModelName", ""),
            }

        return self._guard(run)

    def poll(self) -> DeviceData:
        """Vollständige Abfrage."""
        return self._guard(self._poll)

    def _poll(self) -> DeviceData:
        info = self._call("DeviceInfo1", "GetInfo")
        if not info:
            raise DriverError("Gerät liefert keine TR-064-Daten")
        data = DeviceData(
            ts=time.time(),
            name=info.get("NewModelName", ""),
            model=info.get("NewModelName", ""),
            manufacturer=info.get("NewManufacturerName", ""),
            firmware=info.get("NewSoftwareVersion", ""),
            serial=info.get("NewSerialNumber", ""),
            uptime=_int(info.get("NewUpTime")),
        )
        if mac := norm_mac(data.serial):
            data.macs.add(mac)

        lan = self._call("LANEthernetInterfaceConfig1", "GetInfo")
        stats = self._call("LANEthernetInterfaceConfig1", "GetStatistics")
        if mac := norm_mac(lan.get("NewMACAddress")):
            data.macs.add(mac)
        if stats:
            data.ports["lan"] = Port(
                id="lan",
                name="LAN gesamt",
                up=lan.get("NewStatus") == "Up",
                rx=_int(stats.get("NewBytesReceived")),
                tx=_int(stats.get("NewBytesSent")),
                bits=32,
            )

        data.wan = self._wan()
        hosts = FritzHosts(self._fc)
        try:
            data.hosts = self._hosts(hosts)
        except (FritzAuthorizationError, FritzSecurityError):
            raise
        except (FritzConnectionException, RequestException, KeyError) as err:
            _LOGGER.debug("%s: Geräteliste fehlt: %s", self._cfg["host"], err)
            data.warnings.append("no_hosts")
        if "X_AVM-DE_GetMeshListPath" in getattr(
            self._fc.services.get("Hosts1"), "actions", {}
        ):
            try:
                data.mesh = parse_mesh(hosts.get_mesh_topology())
            except (FritzAuthorizationError, FritzSecurityError):
                raise
            except (FritzConnectionException, RequestException, ValueError, KeyError) as err:
                # Mesh-Repeater liefern die Topologie nicht selbst.
                _LOGGER.debug("%s: keine Mesh-Daten: %s", self._cfg["host"], err)
        if self._cfg.get("logs"):
            data.log = self._log()
            data.log_denied = self._log_denied
        # Als Letztes, sonst gingen Messpunkte bei einem Fehler davor verloren.
        if self._cfg.get(CONF_MONITOR, True):
            if self._monitor is None:
                self._monitor = self._make_monitor()
            if data.wan:  # nur der Router mit Internetzugang führt einen Online-Monitor
                data.monitor = self._monitor.poll()
                data.dns = self._monitor.dns()
            data.stats = self._monitor.system()
        return data

    def _log(self) -> str | None:
        """Ereignisliste; None = nichts Neues abgefragt. Fehler stören die Abfrage nicht."""
        now = time.monotonic()
        if now < self._log_at:
            return None
        self._log_at = now + LOG_EVERY
        try:
            path = self._call("DeviceInfo1", "X_AVM-DE_GetDeviceLogPath").get("NewDeviceLogPath")
            if path and str(path).startswith("/"):
                reply = self._fc.session.get(
                    f"{self._fc.address}:{self._fc.port}{path}", timeout=TIMEOUT, allow_redirects=False
                )
                raw = reply.content
                if reply.status_code == 200 and b"<" in raw[:200] and len(raw) < LOG_MAX:
                    self._log_denied = False
                    # Ohne Zeichensatz im Kopf rät requests falsch, Umlaute gingen verloren.
                    try:
                        return raw.decode("utf-8-sig")
                    except UnicodeDecodeError:
                        return raw.decode("cp1252", "replace")
            text = self._call("DeviceInfo1", "GetDeviceLog").get("NewDeviceLog")
            self._log_denied = False
            return str(text)[:LOG_MAX] if text else None
        except (FritzAuthorizationError, FritzSecurityError):
            self._log_denied = True
            self._log_at = now + LOG_PAUSE
        except (FritzConnectionException, RequestException) as err:
            _LOGGER.debug("%s: Ereignisse nicht lesbar: %s", self._cfg["host"], err)
        return None

    def _make_monitor(self) -> OnlineMonitor:
        tls = bool(self._cfg.get("ssl"))
        ports = [443 if tls else 80]
        if port := int(self._cfg.get(CONF_WEB_PORT) or 0):
            ports = [port]
        elif tls:  # Der HTTPS-Port der Oberfläche lässt sich in der Box verstellen.
            port = _int(self._call("X_AVM-DE_RemoteAccess1", "GetInfo").get("NewPort"))
            if port and port not in ports:
                ports.insert(0, port)
        return OnlineMonitor(
            self._cfg["host"],
            ports,
            tls,
            self._cfg.get("username") or "",
            self._cfg.get("password") or "",
        )

    def _wan(self) -> dict[str, Any] | None:
        common = self._call("WANCommonInterfaceConfig1", "GetCommonLinkProperties") or (
            self._call("WANCommonIFC1", "GetCommonLinkProperties")
        )
        if not common:
            return None
        addon = self._call("WANCommonIFC1", "GetAddonInfos")
        status = self._call("WANIPConn1", "GetStatusInfo")
        address = self._call("WANIPConn1", "GetExternalIPAddress")
        if not status:  # „Statusinformationen über UPnP“ ist ausgeschaltet
            for service in ("WANPPPConnection1", "WANIPConnection1"):
                details = self._call(service, "GetInfo")
                if details.get("NewConnectionStatus") == "Connected":
                    status = address = details
                    break
        rx = _int(addon.get("NewX_AVM_DE_TotalBytesReceived64"))
        tx = _int(addon.get("NewX_AVM_DE_TotalBytesSent64"))
        bits = 64
        if rx is None or tx is None:
            bits = 32
            rx = _int(
                self._call("WANCommonInterfaceConfig1", "GetTotalBytesReceived").get(
                    "NewTotalBytesReceived"
                )
            )
            tx = _int(
                self._call("WANCommonInterfaceConfig1", "GetTotalBytesSent").get(
                    "NewTotalBytesSent"
                )
            )
        now = time.time()
        sent = _int(addon.get("NewByteSendRate"))
        received = _int(addon.get("NewByteReceiveRate"))
        access = str(common.get("NewWANAccessType") or "")
        wan: dict[str, Any] = {
            "ts": now,
            "rx": rx,
            "tx": tx,
            "bits": bits,
            "rate_down": received * 8 if received is not None else None,
            "rate_up": sent * 8 if sent is not None else None,
            "max_down": _int(common.get("NewLayer1DownstreamMaxBitRate")),
            "max_up": _int(common.get("NewLayer1UpstreamMaxBitRate")),
            "access": access.replace("X_AVM-DE_", ""),
            "linked": common.get("NewPhysicalLinkStatus") == "Up",
            "connected": status.get("NewConnectionStatus") == "Connected"
            if status
            else common.get("NewPhysicalLinkStatus") == "Up",
            "uptime": _int(status.get("NewUptime")),
            "ip": address.get("NewExternalIPAddress") or None,
        }
        if access == "DSL" and (
            dsl := self._call("WANDSLInterfaceConfig1", "GetInfo")
        ):
            for key, field in (
                ("noise_down", "NewDownstreamNoiseMargin"),
                ("noise_up", "NewUpstreamNoiseMargin"),
                ("attenuation_down", "NewDownstreamAttenuation"),
                ("attenuation_up", "NewUpstreamAttenuation"),
            ):
                if (value := _int(dsl.get(field))) is not None:
                    wan[key] = value / 10  # Zehntel-dB
        return wan

    def _hosts(self, hosts: FritzHosts) -> list[dict[str, Any]]:
        result = []
        try:
            for item in hosts.get_hosts_attributes():
                if mac := norm_mac(item.get("NewMACAddress") or item.get("MACAddress")):
                    result.append(
                        {
                            "mac": mac,
                            "ip": item.get("NewIPAddress") or item.get("IPAddress") or None,
                            "name": item.get("X_AVM-DE_FriendlyName")
                            or item.get("NewHostName")
                            or item.get("HostName")
                            or "",
                            "active": str(item.get("NewActive", item.get("Active")))
                            in ("1", "True"),
                            "type": item.get("NewInterfaceType")
                            or item.get("InterfaceType")
                            or "",
                            "speed": (_int(item.get("X_AVM-DE_Speed")) or 0) * 1_000_000,
                            "guest": str(item.get("X_AVM-DE_Guest")) in ("1", "True"),
                        }
                    )
            return result
        except (FritzAuthorizationError, FritzSecurityError):
            raise
        except (FritzConnectionException, RequestException, KeyError, TypeError, ValueError):
            result.clear()  # ältere Geräte: Liste einzeln lesen
        for item in hosts.get_hosts_info():
            if mac := norm_mac(item.get("mac")):
                result.append(
                    {
                        "mac": mac,
                        "ip": item.get("ip") or None,
                        "name": item.get("name") or "",
                        "active": bool(item.get("status")),
                        "type": item.get("interface_type") or "",
                        "speed": 0,
                        "guest": False,
                    }
                )
        return result

    def close(self) -> None:
        """Sitzungen schließen."""
        if self._monitor is not None:
            self._monitor.close()
            self._monitor = None
        if self._fc is not None:
            self._fc.session.close()
            self._fc = None
