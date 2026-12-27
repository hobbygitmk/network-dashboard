"""Zählerstände in Durchsatz und Teilnehmer-Sitzungen umrechnen (reine Logik)."""

from __future__ import annotations

from typing import Any

BUCKET = 300
OFFLINE_AFTER = 180  # Sekunden ohne Sichtung bis „offline“


class Meter:
    """Bildet Differenzen aus Byte-Zählern und sammelt 5-Minuten-Werte."""

    def __init__(self) -> None:
        self._last: dict[str, tuple[float, int, int, int | None]] = {}
        self._buckets: dict[tuple[str, int], list[int]] = {}
        self._delta: dict[str, tuple[float, int, int, float]] = {}
        self.rates: dict[str, tuple[int, int]] = {}  # bit/s (down, up)

    def feed(
        self,
        key: str,
        ts: float,
        down: int | None,
        up: int | None,
        *,
        bits: int = 64,
        speed: int = 0,
        uptime: int | None = None,
    ) -> tuple[int, int, float] | None:
        """Zählerstand melden; liefert (Bytes down, Bytes up, Sekunden)."""
        self._delta.pop(key, None)
        if down is None or up is None:
            self._last.pop(key, None)
            self.rates.pop(key, None)
            return None
        last = self._last.get(key)
        if last is not None and ts <= last[0]:
            return None
        self._last[key] = (ts, down, up, uptime)
        if last is None:
            return None
        elapsed = ts - last[0]
        restarted = uptime is not None and last[3] is not None and uptime < last[3]
        limit = (speed or 10_000_000_000) / 8 * elapsed * 1.25 + 1_000_000
        deltas = []
        for new, old in ((down, last[1]), (up, last[2])):
            delta = new - old
            if delta < 0 and bits == 32 and not restarted:
                delta += 1 << 32  # 32-Bit-Zähler ist übergelaufen
            # Neustart oder unmögliche Menge: Messung verwerfen statt Spitze zeigen
            if delta < 0 or delta > limit or restarted:
                self.rates.pop(key, None)
                return None
            deltas.append(delta)
        self.rates[key] = (int(deltas[0] * 8 / elapsed), int(deltas[1] * 8 / elapsed))
        self._delta[key] = (ts, deltas[0], deltas[1], elapsed)
        self.add(key, ts, deltas[0], deltas[1], elapsed)
        return deltas[0], deltas[1], elapsed

    def add(self, key: str, ts: float, down: int, up: int, elapsed: float) -> None:
        """Menge in den 5-Minuten-Topf legen."""
        bucket = self._buckets.setdefault((key, int(ts) - int(ts) % BUCKET), [0, 0, 0, 0])
        bucket[0] += down
        bucket[1] += up
        bucket[2] = max(bucket[2], int(down * 8 / elapsed))
        bucket[3] = max(bucket[3], int(up * 8 / elapsed))

    def add_peak(self, key: str, ts: float, down: int, up: int) -> None:
        """Nur den Höchstwert merken (Verbindungsraten sind keine Datenmenge)."""
        bucket = self._buckets.setdefault((key, int(ts) - int(ts) % BUCKET), [0, 0, 0, 0])
        bucket[2] = max(bucket[2], down)
        bucket[3] = max(bucket[3], up)

    def add_stat(self, key: str, ts: float, value: float, seconds: float) -> None:
        """Messwert zeitgewichtet sammeln: down = Wert × 100 × Sekunden, up = Sekunden."""
        bucket = self._buckets.setdefault((key, int(ts) - int(ts) % BUCKET), [0, 0, 0, 0])
        bucket[0] += round(value * 100 * seconds)
        bucket[1] += round(seconds)
        bucket[2] = max(bucket[2], round(value * 100))

    def copy(self, source: str, target: str) -> None:
        """Letzte Messung zusätzlich einer anderen Reihe gutschreiben."""
        if delta := self._delta.get(source):
            self.add(target, *delta)

    def drain(self) -> list[tuple[str, int, int, int, int, int]]:
        """Gesammelte Werte abholen."""
        rows = [(k, ts, *v) for (k, ts), v in self._buckets.items()]
        self._buckets.clear()
        return rows

    def restore(self, rows: list[tuple[str, int, int, int, int, int]]) -> None:
        """Nicht gespeicherte Werte zurücklegen."""
        for key, ts, down, up, peak_down, peak_up in rows:
            bucket = self._buckets.setdefault((key, ts), [0, 0, 0, 0])
            bucket[0] += down
            bucket[1] += up
            bucket[2] = max(bucket[2], peak_down)
            bucket[3] = max(bucket[3], peak_up)


class Tracker:
    """Merkt sich Anmeldungen, Abmeldungen und Roaming der Teilnehmer."""

    def __init__(self, known: dict[str, dict[str, Any]]) -> None:
        self.clients = known
        self._first_run = not known
        self._events: list[dict[str, Any]] = []
        self._dirty: set[str] = set()

    def _event(self, now: int, client: dict[str, Any], kind: str, **extra: Any) -> None:
        self._events.append(
            {
                "ts": now,
                "mac": client["mac"],
                "type": kind,
                "ap": client["ap"],
                "band": client["band"],
                "prev_ap": None,
                "prev_band": None,
            }
            | extra
        )

    def update(self, now: int, online: dict[str, dict[str, Any]]) -> None:
        """online: MAC -> {name, ip, kind: lan|wlan, ap, band}.

        ap = Schlüssel des Zugangspunkts (nur WLAN), None = unbekannt.
        """
        for mac, seen in online.items():
            client = self.clients.get(mac)
            joined = client is None or not client["online"]
            if client is None:
                client = self.clients[mac] = {
                    "mac": mac, "first_seen": now, "last_login": None, "ap": None, "band": None,
                }  # fmt: skip
            old_ap, old_band = client["ap"], client["band"]
            client |= {
                "name": seen["name"],
                "ip": seen["ip"] or client.get("ip"),
                "kind": seen["kind"],
                "last_seen": now,
                "online": 1,
            }
            if seen["kind"] == "lan":
                client["ap"] = client["band"] = None
            elif seen["ap"]:
                client["ap"], client["band"] = seen["ap"], seen["band"]
            if joined:
                # Beim allerersten Lauf ist unbekannt, seit wann ein Gerät da ist.
                if not self._first_run:
                    client["last_login"] = now
                    self._event(now, client, "join")
                else:
                    self._event(now, client, "seen")
            elif client["ap"] and old_ap and client["ap"] != old_ap:
                self._event(now, client, "roam", prev_ap=old_ap, prev_band=old_band)
            elif client["ap"] != old_ap:
                self._event(now, client, "seen", prev_ap=old_ap, prev_band=old_band)
            elif client["ap"] and client["band"] != old_band:
                self._event(now, client, "band", prev_ap=old_ap, prev_band=old_band)
            self._dirty.add(mac)
        for mac, client in self.clients.items():
            if client["online"] and mac not in online and now - client["last_seen"] > OFFLINE_AFTER:
                client["online"] = 0
                self._event(client["last_seen"], client, "leave")
                self._dirty.add(mac)
        if online:
            self._first_run = False

    def drain(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Geänderte Teilnehmer und neue Ereignisse abholen."""
        clients = [dict(self.clients[m]) for m in self._dirty if m in self.clients]
        events = self._events
        self._events, self._dirty = [], set()
        return clients, events

    def restore(self, clients: list[dict[str, Any]], events: list[dict[str, Any]]) -> None:
        """Nicht gespeicherte Änderungen zurücklegen."""
        self._dirty |= {c["mac"] for c in clients}
        self._events = events + self._events

    def recent(self, since: int, mac: str | None) -> list[dict[str, Any]]:
        """Noch nicht gespeicherte Ereignisse."""
        return [e for e in self._events if e["ts"] >= since and (not mac or e["mac"] == mac)]
