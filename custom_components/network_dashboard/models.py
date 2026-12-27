"""Gemeinsames Datenmodell aller Gerätetreiber."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


class DriverError(Exception):
    """Gerät nicht erreichbar oder Antwort unbrauchbar."""


class DriverAuthError(DriverError):
    """Anmeldung abgelehnt; key wählt die Meldung im Formular."""

    def __init__(self, text: str, key: str = "invalid_auth") -> None:
        super().__init__(text)
        self.key = key


def norm_mac(value: Any) -> str | None:
    """MAC als aa:bb:cc:dd:ee:ff; None für leere, Null- und Gruppenadressen."""
    if isinstance(value, (bytes, bytearray)):
        digits = bytes(value).hex()
    else:
        digits = re.sub(r"[^0-9a-fA-F]", "", str(value or "")).lower()
    if len(digits) != 12 or digits == "0" * 12 or int(digits[:2], 16) & 1:
        return None
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


@dataclass
class Port:
    """Ein physischer Anschluss. rx = ins Gerät hinein, tx = aus dem Gerät heraus."""

    id: str
    name: str
    alias: str = ""
    up: bool = False
    speed: int = 0  # bit/s
    rx: int | None = None  # Byte-Zähler
    tx: int | None = None
    bits: int = 64
    errors: int | None = None
    poe: str | None = None  # "on" | "off" | "fault"
    power: float | None = None  # W, gemessene PoE-Leistung


@dataclass
class DeviceData:
    """Ergebnis einer Abfrage."""

    ts: float
    name: str = ""
    model: str = ""
    manufacturer: str = ""
    firmware: str = ""
    serial: str = ""
    uptime: int | None = None
    macs: set[str] = field(default_factory=set)
    ports: dict[str, Port] = field(default_factory=dict)
    fdb: dict[str, str] = field(default_factory=dict)  # MAC -> Port
    lldp: list[dict[str, Any]] = field(default_factory=list)
    poe: dict[str, float] | None = None
    wan: dict[str, Any] | None = None
    mesh: dict[str, Any] | None = None  # siehe fritz.parse_mesh
    monitor: dict[str, Any] | None = None  # siehe monitor.OnlineMonitor.poll
    hosts: list[dict[str, Any]] | None = None
    log: str | None = None  # Ereignisliste im Rohformat, siehe logs.parse_fritz
    log_denied: bool = False
    dns: dict[str, Any] | None = None  # siehe monitor.parse_dns
    stats: dict[str, float] = field(default_factory=dict)  # siehe const.METRICS
    warnings: list[str] = field(default_factory=list)
