"""Weboberfläche der FRITZ!-Geräte: Online-Monitor je Gerät und Auslastung.

TR-064 kennt diese Werte nicht. Sie kommen aus der Schnittstelle, die auch die
Weboberfläche nutzt. AVM dokumentiert sie nicht und kann sie ändern: Jeder Fehler
endet deshalb in einem Status, nie in einem Abbruch der übrigen Abfrage.
Alle Methoden blockieren, im Executor aufrufen.
"""

from __future__ import annotations

import hashlib
from html import unescape
import logging
import re
import time
from typing import Any

import requests

from .models import norm_mac

_LOGGER = logging.getLogger(__name__)
TIMEOUT = 8
STATS_EVERY = 60
NO_SID = "0" * 16
MAX_ROUNDS = 1_000_000
# Sekunden bis zum nächsten Versuch
PAUSE = {"auth": 3600, "rights": 3600, "unsupported": 6 * 3600, "unreachable": 300}


class MonitorError(Exception):
    """Online-Monitor nicht nutzbar; state nennt den Grund."""

    def __init__(self, state: str, text: str = "", pause: int = 0) -> None:
        super().__init__(text or state)
        self.state = state
        self.pause = pause or PAUSE[state]


def answer(challenge: str, password: str) -> str:
    """Antwort auf die Anmeldefrage (PBKDF2, FRITZ!OS ab 7.24)."""
    parts = challenge.split("$")
    if len(parts) != 5 or parts[0] != "2":
        raise MonitorError("unsupported", "unbekanntes Anmeldeverfahren")
    try:
        rounds = int(parts[1]), int(parts[3])
        salts = bytes.fromhex(parts[2]), bytes.fromhex(parts[4])
    except ValueError as err:
        raise MonitorError("unsupported", "unlesbare Anmeldefrage") from err
    if not all(0 < r <= MAX_ROUNDS for r in rounds):
        raise MonitorError("unsupported", "unplausible Anmeldefrage")
    first = hashlib.pbkdf2_hmac("sha256", password.encode(), salts[0], rounds[0])
    second = hashlib.pbkdf2_hmac("sha256", first, salts[1], rounds[1])
    return f"{parts[4]}${second.hex()}"


def _numbers(values: Any) -> list[float]:
    if not isinstance(values, list):
        return []
    return [max(0.0, float(v)) if isinstance(v, (int, float)) else 0.0 for v in values]


def parse_online(raw: Any, step: float, cursor: float | None) -> tuple[dict[str, Any], float]:
    """Neue Messpunkte seit cursor je MAC: [(Alter in s, down, up)] in Byte/s.

    Die Listen enden mit dem jüngsten Wert. Beim ersten Mal zählt nur dieser,
    damit nach einem Neustart nichts doppelt in den Verlauf läuft.
    """
    try:
        last = float(raw["lastSampleTime"])
        devices = list(raw["devices"])
    except (KeyError, TypeError, ValueError) as err:
        raise MonitorError("unsupported", "unbekanntes Antwortformat") from err
    if last > 1e11:  # Millisekunden
        last /= 1000
    if cursor is None or last < cursor - step:  # erster Abruf oder Uhr zurückgestellt
        cursor = last - step
    fresh = max(0, round((last - cursor) / step))
    clients: dict[str, Any] = {}
    for item in devices:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("UID") or "")
        mac = norm_mac(uid[3:]) if uid.startswith("mac") else None
        if mac is None:
            continue
        down, up = _numbers(item.get("downstream")), _numbers(item.get("upstream"))
        count = min(fresh, max(len(down), len(up)))
        clients[mac] = [
            (
                (age - 1) * step,
                down[-age] if age <= len(down) else 0.0,
                up[-age] if age <= len(up) else 0.0,
            )
            for age in range(count, 0, -1)
        ]
    return clients, last


def _latest(block: Any, index: int = 0) -> float | None:
    """Jüngster Wert einer Datenreihe der Systemseite."""
    try:
        value = float(block["series"][index][-1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return value if 0 <= value <= 150 else None


def parse_system(eco: Any, energy: Any) -> dict[str, float]:
    """CPU, Speicher, Temperatur und Energiebedarf (Prozent vom Höchstwert)."""
    eco = eco if isinstance(eco, dict) else {}
    stats = {"cpu": _latest(eco.get("cpuutil")), "temp": _latest(eco.get("cputemp"))}
    # Drei gestapelte Reihen: fest belegt, Zwischenspeicher, frei
    free = _latest(eco.get("ramusage"), 2)
    stats["ram"] = 100 - free if free is not None and free <= 100 else None
    try:
        stats["energy"] = float(energy["drain"][0]["actPerc"])
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    if not stats["temp"]:  # 0 °C heißt: kein Fühler
        stats["temp"] = None
    return {k: v for k, v in stats.items() if v is not None}


def _whole(value: Any) -> int | None:
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError, OverflowError):
        return None


def parse_dns(raw: Any) -> dict[str, Any]:
    """DNS-Filter: Zähler seit dem Neustart der Box und die Filterlisten."""
    try:
        counts = raw["statistics"]["dnsQueryCount"]
        total, blocked = _whole(counts["total"]), _whole(counts["blocked"])
    except (KeyError, TypeError) as err:
        raise MonitorError("unsupported", "unbekanntes Antwortformat") from err
    if total is None or blocked is None:
        raise MonitorError("unsupported", "unbekanntes Antwortformat")
    lists = []
    items = raw.get("filterlists")
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        status = item.get("status") if isinstance(item.get("status"), dict) else {}
        updated = _whole(status.get("lastSuccessfulUpdateTimestamp"))
        if updated and updated > 100_000_000_000:  # Millisekunden
            updated //= 1000
        lists.append(
            {
                "name": str(item.get("name") or "")[:120],
                "entries": _whole(status.get("entryCount")),
                "updated": updated or None,
                "ready": str(status.get("isReady", True)).lower() not in ("0", "false"),
                "enabled": str(item.get("enabled", True)).lower() not in ("0", "false"),
            }
        )
    enabled = str(raw.get("enabled", True)).lower() not in ("0", "false")
    return {"enabled": enabled, "total": total, "blocked": blocked, "lists": lists}


class OnlineMonitor:
    """Sitzung an der Weboberfläche, nur lesend."""

    def __init__(self, host: str, ports: list[int], tls: bool, user: str, password: str) -> None:
        name = f"[{host}]" if ":" in host else host
        self._bases = [f"{'https' if tls else 'http'}://{name}:{p}" for p in ports]
        self._base = ""
        self._user, self._password = user, password
        self._http: requests.Session | None = None
        self._sid = ""
        self._step = 0.0
        self._cursor: float | None = None
        self._state = "ok"
        self._until = 0.0
        self._stats: dict[str, float] = {}
        self._stats_at = 0.0
        self._dns: dict[str, Any] | None = None
        self._dns_at = 0.0

    def dns(self) -> dict[str, Any] | None:
        """DNS-Filter der Box; höchstens einmal je Minute abgefragt, None = nicht vorhanden."""
        now = time.monotonic()
        if now < self._dns_at or (self._state == "auth" and now < self._until):
            return self._dns
        self._dns_at = now + STATS_EVERY
        try:
            for path in ("beta/dnsfilter", "generic/dnsfilter"):
                try:
                    self._dns = parse_dns(self._get(path)) | {"ts": time.time()}
                    return self._dns
                except MonitorError as err:
                    if err.state != "unsupported":
                        raise
                    failure = err
            raise failure
        except (MonitorError, requests.RequestException, ValueError) as err:
            self._dns = None
            pause = err.pause if isinstance(err, MonitorError) else PAUSE["unreachable"]
            self._dns_at = now + pause
            if isinstance(err, MonitorError) and err.state == "auth":
                self._state, self._until = "auth", now + pause  # Kontosperre vermeiden
            _LOGGER.debug("DNS-Filter nicht lesbar: %s", err)
        return None

    def system(self) -> dict[str, float]:
        """Auslastung des Geräts selbst; höchstens einmal je Minute abgefragt."""
        now = time.monotonic()
        if now < self._stats_at:
            return self._stats
        self._stats_at = now + STATS_EVERY
        try:
            eco, energy = self._page("ecoStat"), self._page("energy")
            self._stats = parse_system(eco, energy)
            if "temp" not in self._stats and (temp := self._temperature()):
                self._stats["temp"] = temp
        except (MonitorError, requests.RequestException) as err:
            pause = err.pause if isinstance(err, MonitorError) else PAUSE["unreachable"]
            self._stats, self._stats_at = {}, now + pause
            if isinstance(err, MonitorError) and err.state == "auth":
                self._state, self._until = "auth", now + pause  # Kontosperre vermeiden
            return self._stats
        if not self._stats:
            self._stats_at = now + PAUSE["unsupported"]
        return self._stats

    def _page(self, page: str) -> Any:
        if not self._sid:
            self._login()
        reply = self._request(
            "POST", f"{self._base}/data.lua",
            data={"xhr": "1", "sid": self._sid, "lang": "de", "page": page, "xhrId": "all", "no_sidrenew": ""},
        )  # fmt: skip
        try:
            return reply.json()["data"] if reply.status_code == 200 else None
        except (KeyError, TypeError, ValueError):
            return None

    def _temperature(self) -> float | None:
        reply = self._request(
            "GET", f"{self._base}/query.lua",
            params={"sid": self._sid, "CPUTEMP": "cpu:status/StatTemperature"},
        )  # fmt: skip
        try:
            return float(reply.json()["CPUTEMP"].split(",")[0]) or None
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

    def poll(self) -> dict[str, Any]:
        """{"state", "step", "clients"}; wirft nie."""
        if time.monotonic() >= self._until:
            try:
                clients = self._read()
            except MonitorError as err:
                failure = err
            except requests.RequestException as err:
                failure = MonitorError("unreachable", type(err).__name__)
            except ValueError as err:
                failure = MonitorError("unsupported", type(err).__name__)
            else:
                self._state = "ok"
                return {"state": "ok", "step": self._step, "clients": clients}
            if failure.state != self._state:
                _LOGGER.info("Online-Monitor nicht verfügbar: %s (%s)", failure.state, failure)
            self._state = failure.state
            self._until = time.monotonic() + failure.pause
        return {"state": self._state, "step": 0, "clients": {}}

    def _request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        if self._http is None:
            self._http = requests.Session()
            # Das Zertifikat der Box ist selbst signiert, wie beim TR-064-Zugang.
            self._http.verify = False
            self._http.trust_env = False
        return self._http.request(method, url, timeout=TIMEOUT, allow_redirects=False, **kwargs)

    def _login(self) -> None:
        self._sid = ""
        info, failure = "", None
        for base in [self._base] if self._base else self._bases:
            try:
                reply = self._request("GET", f"{base}/login_sid.lua", params={"version": 2})
            except requests.RequestException as err:
                failure = err
                continue
            if reply.status_code == 200 and "<SessionInfo>" in reply.text:
                self._base, info = base, reply.text
                break
        if not info:
            raise MonitorError(
                "unreachable" if failure else "unsupported", type(failure).__name__ if failure else ""
            )

        def tag(name: str, text: str) -> str:
            found = re.search(rf"<{name}(?: [^>]*)?>([^<]*)</{name}>", text)
            return unescape(found[1]) if found else ""

        sid = tag("SID", info)
        if sid in ("", NO_SID):
            block = int(tag("BlockTime", info) or 0)
            if block > 0:
                raise MonitorError("auth", "Anmeldung vorübergehend gesperrt", block + 60)
            user = self._user
            if not user and (last := re.search(r'<User last="1">([^<]*)</User>', info)):
                user = unescape(last[1])  # Zugang nur mit Passwort
            reply = self._request(
                "POST",
                f"{self._base}/login_sid.lua",
                params={"version": 2},
                data={"username": user, "response": answer(tag("Challenge", info), self._password)},
            )
            sid = tag("SID", reply.text)
        if not re.fullmatch(r"[0-9a-fA-F]{16}", sid) or sid == NO_SID:
            raise MonitorError("auth", "Anmeldung abgelehnt")
        self._sid = sid

    def _get(self, path: str) -> Any:
        for attempt in (0, 1):
            fresh = not self._sid
            if fresh:
                self._login()
            reply = self._request(
                "GET",
                f"{self._base}/api/v0/{path}",
                headers={"Authorization": f"AVM-SID {self._sid}", "Accept": "application/json"},
            )
            # Manche Pfade melden eine abgelaufene Sitzung als 400 mit Code 3001.
            if reply.status_code in (401, 403) or (reply.status_code == 400 and "3001" in reply.text):
                self._sid = ""  # Sitzung abgelaufen: einmal neu anmelden
                if fresh or attempt:
                    raise MonitorError("rights", f"HTTP {reply.status_code}")
                continue
            if reply.status_code >= 500:
                raise MonitorError("unreachable", f"HTTP {reply.status_code}")
            if reply.status_code != 200:
                raise MonitorError("unsupported", f"HTTP {reply.status_code}")
            return reply.json()
        raise MonitorError("rights")

    def _read(self) -> dict[str, Any]:
        if not self._step:
            step = 5.0
            try:
                for item in self._get("monitor/online/subsets"):
                    if str(item.get("id")) == "0":
                        step = float(item["sampleInterval"]) / 1000
            except (AttributeError, KeyError, TypeError, ValueError):
                pass  # Beschreibung fehlt: üblicher Abstand
            except MonitorError as err:
                if err.state != "unsupported":
                    raise
            self._step = step if 1 <= step <= 3600 else 5.0
        clients, self._cursor = parse_online(self._get("monitor/online/0"), self._step, self._cursor)
        return clients

    def close(self) -> None:
        """Abmelden, damit keine Sitzung auf der Box offen bleibt."""
        if self._http is None:
            return
        if self._sid:
            try:
                self._request(
                    "POST", f"{self._base}/login_sid.lua", params={"version": 2},
                    data={"logout": "1", "sid": self._sid},
                )  # fmt: skip
            except requests.RequestException:
                pass
        self._sid = ""
        self._http.close()
        self._http = None
