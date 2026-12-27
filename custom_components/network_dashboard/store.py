"""Verlaufsspeicher (SQLite). Alle Methoden blockieren, im Executor aufrufen.

Drei Auflösungen: 5 Minuten, Stunde, Tag. Jede Messung geht sofort in alle drei
ein, damit sich jede Stufe unabhängig löschen lässt. down = zum Teilnehmer hin.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta, tzinfo
import os
import shutil
import sqlite3
import threading
import time
from typing import Any

TIERS = {"t5m": 300, "t1h": 3600, "t1d": 86400}
PERIODS = ("day", "week", "month", "year", "total")
MAX_LOGS = 100_000

SCHEMA = "".join(
    f"""
CREATE TABLE IF NOT EXISTS {tier} (
  series INTEGER NOT NULL, ts INTEGER NOT NULL,
  down INTEGER NOT NULL, up INTEGER NOT NULL,
  peak_down INTEGER NOT NULL, peak_up INTEGER NOT NULL,
  PRIMARY KEY (series, ts)) WITHOUT ROWID;
"""
    for tier in TIERS
) + """
CREATE TABLE IF NOT EXISTS series (id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS clients (
  mac TEXT PRIMARY KEY, name TEXT, ip TEXT, first_seen INTEGER, last_seen INTEGER,
  last_login INTEGER, online INTEGER, ap TEXT, band TEXT, kind TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, mac TEXT NOT NULL, type TEXT NOT NULL,
  ap TEXT, band TEXT, prev_ap TEXT, prev_band TEXT);
CREATE INDEX IF NOT EXISTS events_mac ON events (mac, ts);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts);
CREATE TABLE IF NOT EXISTS logs (
  id INTEGER PRIMARY KEY, uid TEXT UNIQUE NOT NULL, ts INTEGER NOT NULL, device TEXT NOT NULL,
  level TEXT NOT NULL, security INTEGER NOT NULL, grp TEXT NOT NULL, text TEXT NOT NULL, count INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS logs_ts ON logs (ts);
CREATE INDEX IF NOT EXISTS logs_device ON logs (device, ts);
CREATE TABLE IF NOT EXISTS log_marks (device TEXT PRIMARY KEY, ts INTEGER NOT NULL);
"""

CLIENT_FIELDS = (
    "mac", "name", "ip", "first_seen", "last_seen", "last_login", "online", "ap", "band", "kind",
)  # fmt: skip


def add_months(day: date, count: int) -> date:
    """Monatserster, um count Monate verschoben."""
    month = day.year * 12 + day.month - 1 + count
    return date(month // 12, month % 12 + 1, 1)


class Store:
    """Zugriff auf die Verlaufsdatenbank."""

    def __init__(self, path: str, tz: tzinfo) -> None:
        self._path = path
        self._tz = tz
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None
        self._ids: dict[str, int] = {}

    def open(self) -> None:
        """Datenbank öffnen und Tabellen anlegen."""
        db = sqlite3.connect(self._path, check_same_thread=False, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.executescript(SCHEMA)
        db.commit()
        self._db = db
        self._ids = {r["key"]: r["id"] for r in db.execute("SELECT * FROM series")}

    def close(self) -> None:
        """Datenbank schließen."""
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    @property
    def db(self) -> sqlite3.Connection:
        """Offene Verbindung."""
        if self._db is None:
            raise RuntimeError("Datenbank ist geschlossen")
        return self._db

    def _midnight(self, day: date) -> int:
        return int(datetime(day.year, day.month, day.day, tzinfo=self._tz).timestamp())

    def _day_of(self, ts: float) -> date:
        return datetime.fromtimestamp(ts, self._tz).date()

    # ------------------------------------------------------------- Schreiben

    def write(
        self,
        samples: Iterable[tuple[str, int, int, int, int, int]],
        clients: Iterable[dict[str, Any]] = (),
        events: Iterable[dict[str, Any]] = (),
    ) -> None:
        """Messwerte (key, 5-min-Zeit, down, up, peak_down, peak_up) hinzufügen."""
        with self._lock, self.db as db:
            for key, ts, down, up, peak_down, peak_up in samples:
                series = self._ids.get(key)
                if series is None:
                    series = db.execute(
                        "INSERT INTO series (key) VALUES (?)", (key,)
                    ).lastrowid
                    self._ids[key] = series
                for tier in TIERS:
                    bucket = (
                        self._midnight(self._day_of(ts))
                        if tier == "t1d"
                        else ts - ts % TIERS[tier]
                    )
                    db.execute(
                        f"INSERT INTO {tier} VALUES (?,?,?,?,?,?) "
                        "ON CONFLICT (series, ts) DO UPDATE SET "
                        "down=down+excluded.down, up=up+excluded.up, "
                        "peak_down=max(peak_down, excluded.peak_down), "
                        "peak_up=max(peak_up, excluded.peak_up)",
                        (series, bucket, down, up, peak_down, peak_up),
                    )
            db.executemany(
                f"INSERT OR REPLACE INTO clients ({','.join(CLIENT_FIELDS)}) "
                f"VALUES ({','.join('?' * len(CLIENT_FIELDS))})",
                [tuple(c.get(f) for f in CLIENT_FIELDS) for c in clients],
            )
            db.executemany(
                "INSERT INTO events (ts, mac, type, ap, band, prev_ap, prev_band) "
                "VALUES (:ts, :mac, :type, :ap, :band, :prev_ap, :prev_band)",
                list(events),
            )

    def write_logs(self, rows: Iterable[dict[str, Any]]) -> None:
        """Meldungen speichern; Wiederholungen erhöhen nur den Zähler."""
        with self._lock, self.db as db:
            db.executemany(
                "INSERT INTO logs (uid, ts, device, level, security, grp, text, count) "
                "VALUES (:uid, :ts, :device, :level, :security, :grp, :text, :count) "
                "ON CONFLICT (uid) DO UPDATE SET ts=max(ts, excluded.ts), count=CASE "
                "WHEN :add THEN count+excluded.count ELSE max(count, excluded.count) END",
                list(rows),
            )

    # ----------------------------------------------------------------- Lesen

    def log_marks(self) -> dict[str, int]:
        """Bis wann Meldungen gelöscht wurden; Geräte liefern sie sonst erneut."""
        with self._lock:
            return {r["device"]: r["ts"] for r in self.db.execute("SELECT * FROM log_marks")}

    def logs(
        self,
        *,
        device: str | None = None,
        level: str = "all",
        query: str = "",
        before: tuple[int, int] | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Meldungen, neueste zuerst; before = (ts, id) der letzten gezeigten Zeile."""
        base, args = "1", []
        if device is not None:
            base, args = "device = ?", [device]
        where, values = base, list(args)
        kinds = {"warn": " AND level != 'info'", "security": " AND security = 1"}
        where += kinds.get(level, "")
        for word in query.split()[:8]:
            word = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where += " AND (text LIKE ? ESCAPE '\\' OR grp LIKE ? ESCAPE '\\')"
            values += [f"%{word}%"] * 2
        if before:
            where += " AND (ts < ? OR (ts = ? AND id < ?))"
            values += [before[0], before[0], before[1]]
        with self._lock:
            rows = self.db.execute(
                "SELECT id, ts, device, level, security, grp, text, count FROM logs "
                f"WHERE {where} ORDER BY ts DESC, id DESC LIMIT ?",
                [*values, limit + 1],
            ).fetchall()
            day = self.db.execute(
                "SELECT coalesce(sum(count), 0) AS n, coalesce(sum(CASE WHEN level != 'info' THEN count END), 0) "
                "AS warn, coalesce(sum(CASE WHEN security THEN count END), 0) AS security "
                f"FROM logs WHERE {base} AND ts >= ?",
                [*args, int(time.time()) - 86400],
            ).fetchone()
        return {
            "rows": [dict(r) for r in rows[:limit]],
            "more": len(rows) > limit,
            "day": {"all": day["n"], "warn": day["warn"], "security": day["security"]},
        }

    def clients(self) -> dict[str, dict[str, Any]]:
        """Alle bekannten Teilnehmer."""
        with self._lock:
            return {r["mac"]: dict(r) for r in self.db.execute("SELECT * FROM clients")}

    def events(
        self, since: int, mac: str | None = None, limit: int = 2000
    ) -> list[dict[str, Any]]:
        """Ereignisse ab since sowie je Gerät das letzte davor (für Zeitleisten)."""
        where, args = ("AND mac = ?", [mac]) if mac else ("", [])
        with self._lock:
            recent = self.db.execute(
                f"SELECT * FROM events WHERE ts >= ? {where} ORDER BY ts DESC, id DESC LIMIT ?",
                [since, *args, limit],
            ).fetchall()
            before = self.db.execute(
                "SELECT * FROM events WHERE id IN (SELECT max(id) FROM events "
                f"WHERE ts < ? {where} GROUP BY mac)",
                [since, *args],
            ).fetchall()
        return [dict(r) for r in [*recent, *before]]

    def history(
        self,
        key: str,
        period: str,
        offset: int = 0,
        now: float | None = None,
        minus: str | None = None,
    ) -> dict[str, Any]:
        """Verlauf eines Zeitraums; offset = 0 aktuell, -1 vorheriger usw.

        minus: diese Reihe abziehen, nur für Abschnitte mit beiden Werten.
        """
        if period not in PERIODS:
            raise ValueError(period)
        today = self._day_of(now if now is not None else datetime.now().timestamp())
        offset = max(-2000, min(0, offset))
        series = self._ids.get(key)
        less = self._ids.get(minus, -1) if minus else None
        months = False
        tier = "t1d"
        if period == "day":
            first = today + timedelta(days=offset)
            last, tier = first + timedelta(days=1), "t5m"
        elif period == "week":
            first = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
            last, tier = first + timedelta(weeks=1), "t1h"
        elif period == "month":
            first = add_months(today, offset)
            last = add_months(first, 1)
        elif period == "year":
            if today.year + offset < 1971:
                offset = 1971 - today.year
            first = date(today.year + offset, 1, 1)
            last, months = date(first.year + 1, 1, 1), True
        else:
            with self._lock:
                oldest = self.db.execute(
                    "SELECT min(ts) FROM t1d WHERE series = ?",
                    (series if less is None else less,),
                ).fetchone()[0]
            first = self._day_of(oldest) if oldest is not None else today
            last = today + timedelta(days=1)
            if months := (last - first).days > 92:
                first = first.replace(day=1)
        start, end = self._midnight(first), self._midnight(last)

        rows = self._rows(series, tier, start, end, less)
        if not rows and tier == "t5m":  # Feinwerte schon gelöscht
            tier = "t1h"
            rows = self._rows(series, tier, start, end, less)
        step = TIERS[tier]
        if months:
            merged: dict[int, dict[str, Any]] = {}
            for row in rows:
                bucket = self._midnight(self._day_of(row["ts"]).replace(day=1))
                item = merged.setdefault(
                    bucket, {"ts": bucket, "down": 0, "up": 0, "peak_down": 0, "peak_up": 0}
                )
                for name in ("down", "up"):
                    item[name] += row[name]
                    item[f"peak_{name}"] = max(item[f"peak_{name}"], row[f"peak_{name}"])
            rows, step = list(merged.values()), 0
        # Summe aus Tageswerten, sie bleiben am längsten erhalten.
        if tier == "t1d" or less is not None:
            totals = rows
        else:
            totals = self._rows(series, "t1d", start, end) or rows
        return {
            "period": period,
            "offset": offset,
            "start": start,
            "end": end,
            "step": step,  # Sekunden, 0 = Monat
            "rows": rows,
            "total_down": sum(r["down"] for r in totals),
            "total_up": sum(r["up"] for r in totals),
        }

    def _rows(
        self, series: int | None, tier: str, start: int, end: int, less: int | None = None
    ) -> list[dict]:
        if series is None:
            return []
        if less is not None:
            other = {r["ts"]: r for r in self._rows(less, tier, start, end)}
            return [
                {
                    "ts": r["ts"],
                    "down": max(0, r["down"] - other[r["ts"]]["down"]),
                    "up": max(0, r["up"] - other[r["ts"]]["up"]),
                    "peak_down": 0,
                    "peak_up": 0,
                }
                for r in self._rows(series, tier, start, end)
                if r["ts"] in other
            ]
        with self._lock:
            return [
                dict(r)
                for r in self.db.execute(
                    f"SELECT ts, down, up, peak_down, peak_up FROM {tier} "
                    "WHERE series = ? AND ts >= ? AND ts < ? ORDER BY ts",
                    (series, start, end),
                )
            ]

    # ------------------------------------------------------------- Verwalten

    def _size(self) -> int:
        page = self.db.execute("PRAGMA page_size").fetchone()[0]
        count = self.db.execute("PRAGMA page_count").fetchone()[0]
        free = self.db.execute("PRAGMA freelist_count").fetchone()[0]
        return page * (count - free)

    def info(self) -> dict[str, Any]:
        """Speicherbelegung."""
        with self._lock:
            result: dict[str, Any] = {
                "size": self._size(),
                "free": shutil.disk_usage(os.path.dirname(self._path) or ".").free,
                "tiers": {},
            }
            for table in (*TIERS, "events", "logs"):
                row = self.db.execute(
                    f"SELECT count(*) AS n, min(ts) AS oldest FROM {table}"
                ).fetchone()
                result["tiers"][table] = {"rows": row["n"], "oldest": row["oldest"]}
            return result

    def purge(
        self,
        *,
        before: int | None = None,
        prefixes: list[str] | None = None,
        tiers: list[str] | None = None,
        mac: str | None = None,
        device: str | None = None,
    ) -> None:
        """Verlauf löschen.

        before: nur Werte vor diesem Zeitpunkt; None = alles.
        prefixes: nur Reihen, deren Schlüssel so beginnt; None = alle Reihen.
        tiers: Teilmenge aus t5m, t1h, t1d, events, logs; None = alle.
        mac: Ereignisse nur dieses Geräts.
        device: Meldungen nur dieses Geräts.
        """
        chosen = set(tiers) if tiers is not None else {*TIERS, "events", "logs"}
        limit = before if before is not None else 1 << 62
        with self._lock:
            with self.db as db:
                for tier in TIERS:
                    if tier not in chosen:
                        continue
                    if prefixes is None:
                        db.execute(f"DELETE FROM {tier} WHERE ts < ?", (limit,))
                    else:
                        ids = [
                            i
                            for k, i in self._ids.items()
                            if any(k == p or k.startswith(f"{p}:") for p in prefixes)
                        ]
                        db.executemany(
                            f"DELETE FROM {tier} WHERE series = ? AND ts < ?",
                            [(i, limit) for i in ids],
                        )
                if "events" in chosen and (prefixes is None or mac):
                    if mac:
                        db.execute("DELETE FROM events WHERE ts < ? AND mac = ?", (limit, mac))
                    else:
                        db.execute("DELETE FROM events WHERE ts < ?", (limit,))
                        db.execute(
                            "DELETE FROM clients WHERE online = 0 AND last_seen < ?", (limit,)
                        )
                if "logs" in chosen and (prefixes is None or device):
                    where, args = (" AND device = ?", [device]) if device else ("", [])
                    db.execute(f"DELETE FROM logs WHERE ts < ?{where}", [limit, *args])
                    db.execute(
                        "INSERT INTO log_marks VALUES (?, ?) ON CONFLICT (device) "
                        "DO UPDATE SET ts=max(ts, excluded.ts)",
                        (device or "*", min(limit, int(time.time()) + 1)),
                    )
            self._shrink()

    def _shrink(self) -> None:
        self.db.execute("PRAGMA incremental_vacuum").fetchall()
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

    def maintain(self, keep: dict[str, int], max_bytes: int, now: int) -> bool:
        """Aufbewahrung durchsetzen. True, wenn die Größengrenze gegriffen hat.

        Bei Platzmangel fallen zuerst 5-Minuten-, dann Stundenwerte weg.
        Tageswerte bleiben, sie sind klein und tragen den Gesamtverlauf.
        """
        for tier, days in keep.items():
            if days > 0:
                self.purge(before=now - days * 86400, tiers=[tier])
        with self._lock:
            extra = self.db.execute(
                "SELECT ts FROM logs ORDER BY ts DESC LIMIT 1 OFFSET ?", (MAX_LOGS,)
            ).fetchone()
        if extra:
            self.purge(before=extra["ts"] + 1, tiers=["logs"])
        trimmed = False
        if max_bytes <= 0:
            return trimmed
        for tier in ("t5m", "t1h"):
            for _ in range(20):
                with self._lock:
                    if self._size() <= max_bytes:
                        return trimmed
                    low, high = self.db.execute(
                        f"SELECT min(ts), max(ts) FROM {tier}"
                    ).fetchone()
                if low is None:
                    break
                trimmed = True
                self.purge(before=low + max(TIERS[tier], (high - low) // 5), tiers=[tier])
        return trimmed
