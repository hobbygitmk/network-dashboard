"""Protokolle: Ereignisliste der FRITZ!-Geräte und Syslog der Switches (reine Logik).

Texte sind fremde Eingaben. Hier werden sie gekürzt und von Steuerzeichen befreit,
die Karte zeigt sie nur als Text.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, tzinfo
import hashlib
import logging
import re
import time
from typing import Any
from xml.etree import ElementTree

_LOGGER = logging.getLogger(__name__)
MAX_TEXT = 500
MAX_PENDING = 5000
PER_MINUTE = 300  # Meldungen je Switch, Rest wird verworfen
REPEAT = 600  # gleiche Syslog-Meldungen in diesem Abschnitt zusammenfassen
SILENT = 7 * 86400

# Zugang oder Schutzfunktion betroffen
SECURITY = re.compile(
    r"(anmeld|login|log-in|authenti|kennwort|passwor|schlüssel).*"
    r"(gescheitert|fehlgeschlagen|abgelehnt|falsch|ungültig|fail|invalid|reject|denied)"
    r"|(fail|invalid|reject)\w*.*(login|authenti|user|password|community)"
    r"|security violation|intrusion|port.security|unauthori[sz]ed|access denied|\bdenied\b"
    r"|arp.protect|dhcp.snoop|neues gerät im netz",
    re.I,
)
# Anmeldung der Box beim Anbieter ist eine Störung, kein Angriff
PROVIDER = re.compile(r"rufnummer|internetanbieter|internetzugang|pppoe|provider", re.I)
TROUBLE = re.compile(
    r"gescheitert|fehlgeschlagen|nicht erfolgreich|getrennt|unterbrochen|zeitüberschreitung"
    r"|antwortet nicht|fehler|neu gestartet|neustart|excessive|\berrors?\b|fail|fault|\bloop\b|overheat",
    re.I,
)


def clean(text: Any) -> str:
    """Steuerzeichen und überflüssige Leerzeichen entfernen, kürzen."""
    text = "".join(c if c.isprintable() else " " for c in str(text))
    return " ".join(text.split())[:MAX_TEXT]


def classify(text: str, severity: int = 6) -> tuple[str, bool]:
    """(Stufe bad | warn | info, sicherheitsrelevant?) severity wie bei Syslog, 0 = am schwersten."""
    security = bool(SECURITY.search(text)) and not PROVIDER.search(text)
    if severity <= 3:
        return "bad", security
    if severity == 4 or security or TROUBLE.search(text):
        return "warn", security
    return "info", security


# ----------------------------------------------------------------- FRITZ!

_LINE = re.compile(r"(\d\d\.\d\d\.\d\d(?:\d\d)?) (\d\d:\d\d:\d\d) (.+)")
_REPEATED = re.compile(r"\s*\[(\d+) Meldungen seit (\d\d\.\d\d\.\d\d(?:\d\d)?) (\d\d:\d\d:\d\d)\]\s*$")


def _stamp(day: str, clock: str, tz: tzinfo) -> int:
    form = "%d.%m.%Y" if len(day) == 10 else "%d.%m.%y"
    return int(datetime.strptime(f"{day} {clock}", f"{form} %H:%M:%S").replace(tzinfo=tz).timestamp())


def parse_fritz(raw: str, tz: tzinfo) -> list[dict[str, Any]]:
    """Ereignisliste als XML oder Text: ts, first (erste Meldung), group, text, count."""
    found: list[tuple[str, str, str, str]] = []
    if raw.lstrip().startswith("<"):
        try:
            root = ElementTree.fromstring(raw.strip())
        except ElementTree.ParseError:
            return []
        for item in root.iter():
            values = {c.tag.rsplit("}", 1)[-1].lower(): (c.text or "").strip() for c in item}
            text = values.get("msg") or values.get("message")
            if text and values.get("date") and values.get("time"):
                found.append((values["date"], values["time"], text, values.get("group", "")))
    else:
        found = [(m[1], m[2], m[3], "") for m in map(_LINE.match, raw.splitlines()) if m]
    result = []
    for day, clock, text, group in found:
        try:
            ts = first = _stamp(day, clock, tz)
            count = 1
            if more := _REPEATED.search(text):
                first, count = _stamp(more[2], more[3], tz), int(more[1])
                text = text[: more.start()]
        except (ValueError, OverflowError):
            continue
        result.append({"ts": ts, "first": first, "group": clean(group)[:20], "text": clean(text), "count": count})
    return result


# ----------------------------------------------------------------- Syslog

_PRI = re.compile(r"<(\d{1,3})>\s*")
_NEW = re.compile(r"1 (\S+) (\S+) (\S+) (\S+) (\S+) (?:-|(?:\[(?:[^\]\\]|\\.)*\])+)\s*(.*)", re.S)
_OLD = re.compile(r"[A-Z][a-z]{2}\s+\d{1,2} (?:\d{4} )?\d\d:\d\d:\d\d(?:\.\d+)?:?\s+(.*)", re.S)
_TAG = re.compile(r"(?:\d{5}\s+)?([A-Za-z][\w./-]{0,24})(?:\[[^\]]*\])?:\s+(.+)", re.S)
_CODE = re.compile(r"\S+\.c\(\d+\)\s+\d+\s+%%\s*")


def parse_syslog(data: bytes) -> tuple[int, str, str] | None:
    """(Schweregrad 0–7, Bereich, Text) aus RFC 3164, RFC 5424 und Abwandlungen.

    Die Uhrzeit im Paket bleibt außen vor: Switches ohne Zeitserver gehen falsch.
    """
    text = data[:4096].decode("utf-8", "replace").strip("\0\r\n\t \ufeff")
    severity = 6
    if pri := _PRI.match(text):
        severity, text = int(pri[1]) & 7, text[pri.end() :]
    group = ""
    if new := _NEW.match(text):
        group, text = new[3].strip("-"), new[6].lstrip("\ufeff")
    else:
        if old := _OLD.match(text):
            text = old[1]
            host, _, rest = text.partition(" ")
            if rest and not host.endswith(":") and not re.fullmatch(r"\d{5}", host):
                text = rest.lstrip()
        if tag := _TAG.fullmatch(text):
            group, text = tag[1], tag[2]
    text = clean(_CODE.sub("", text, count=1))
    return (severity, clean(group)[:24], text) if text else None


class SyslogReceiver(asyncio.DatagramProtocol):
    """Nimmt Meldungen der eingerichteten Geräte an."""

    def __init__(self, deliver: Callable[[str, int, str, str], None]) -> None:
        self._deliver = deliver  # (Gerät, Schweregrad, Bereich, Text)
        self.allowed: dict[str, str] = {}  # IP -> Gerät
        self.last = 0.0
        self.error: str | None = None
        self._transport: asyncio.DatagramTransport | None = None
        self._window: dict[str, tuple[int, int]] = {}

    async def start(self, port: int) -> None:
        """Port öffnen; ein belegter Port stört den Rest nicht."""
        try:
            self._transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: self, local_addr=("0.0.0.0", port)
            )
        except OSError as err:
            self.error = str(err)
            _LOGGER.error("Syslog-Port %s lässt sich nicht öffnen: %s", port, err)

    def stop(self) -> None:
        """Port schließen."""
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    @property
    def state(self) -> str:
        """error, ok oder waiting (noch nichts empfangen)."""
        if self.error:
            return "error"
        return "ok" if self.last and time.monotonic() - self.last < SILENT else "waiting"

    def datagram_received(self, data: bytes, addr: tuple[Any, ...]) -> None:
        """Nur eingerichtete Geräte, begrenzte Menge."""
        device = self.allowed.get(addr[0])
        if device is None or (found := parse_syslog(data)) is None:
            return
        self.last = time.monotonic()
        minute = int(self.last // 60)
        start, count = self._window.get(addr[0], (minute, 0))
        count = count + 1 if start == minute else 1
        self._window[addr[0]] = (minute, count)
        if count <= PER_MINUTE:
            self._deliver(device, *found)
        elif count == PER_MINUTE + 1:
            self._deliver(device, 4, "", "Zu viele Meldungen, der Rest dieser Minute wurde verworfen")


# ------------------------------------------------------------- Sammelstelle


class LogBook:
    """Hält neue Meldungen, bis sie in die Datenbank geschrieben werden."""

    def __init__(self, marks: dict[str, int]) -> None:
        self.marks = marks  # bis wann gelöscht wurde, je Gerät und "*" für alle
        self.rev = 0
        self._rows: dict[str, dict[str, Any]] = {}
        self._seen: dict[str, set[tuple[str, int, int]]] = {}

    def _put(self, device: str, ts: int, first: int, text: str, group: str, severity: int, count: int, add: bool) -> str:
        uid = hashlib.sha256(f"{device}|{first}|{text}".encode()).hexdigest()[:24]
        if (row := self._rows.get(uid)) is not None:
            row["ts"] = max(row["ts"], ts)
            row["count"] = row["count"] + count if add else max(row["count"], count)
        elif len(self._rows) < MAX_PENDING:
            level, security = classify(text, severity)
            self._rows[uid] = {
                "uid": uid, "ts": ts, "device": device, "level": level, "security": int(security),
                "grp": group, "text": text, "count": count, "add": int(add),
            }  # fmt: skip
        self.rev += 1
        return uid

    def message(self, device: str, ts: float, text: str, group: str = "", severity: int = 6) -> None:
        """Einzelne Meldung; gleiche Texte kurz hintereinander werden gezählt."""
        self._put(device, int(ts), int(ts // REPEAT), clean(text), group, severity, 1, True)

    def fritz(self, device: str, entries: list[dict[str, Any]], now: float) -> None:
        """Vollständige Ereignisliste übernehmen; Bekanntes und Gelöschtes auslassen."""
        mark = max(self.marks.get("*", 0), self.marks.get(device, 0))
        old, current = self._seen.get(device, set()), set()
        for e in entries:
            # Vor dem Zeitabgleich nach einem Neustart zählt die Box ab 1970.
            if e["ts"] < mark or e["ts"] < 1_000_000_000 or e["ts"] > now + 86400:
                continue
            key = (f"{e['first']}|{e['text']}", e["ts"], e["count"])
            current.add(key)
            if key not in old:
                self._put(device, e["ts"], e["first"], e["text"], e["group"], 6, e["count"], False)
        self._seen[device] = current

    def drain(self) -> list[dict[str, Any]]:
        """Neue Meldungen abholen."""
        rows = list(self._rows.values())
        self._rows = {}
        return rows

    def restore(self, rows: list[dict[str, Any]]) -> None:
        """Nicht gespeicherte Meldungen zurücklegen."""
        self._rows = {r["uid"]: r for r in rows} | self._rows
